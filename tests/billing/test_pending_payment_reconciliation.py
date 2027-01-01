"""Behavior tests for hanging-payment reconciliation (no money left in limbo).

A transaction can be stranded in INITIATED/PENDING when the user abandons the
checkout or the gateway callback that would complete/fail it is missed. The
periodic reconciliation sweep (``PaymentService.reconcile_pending_payments``,
fired by the ``billing.reconcile_pending_payments`` cron) must resolve every
stale transaction:

* a stale PENDING Zarinpal txn that verify says was paid  -> COMPLETED, credited
  exactly once (idempotent on re-run — never double-credited);
* a stale PENDING txn that was NOT paid                   -> FAILED, no credit;
* a fresh (within-timeout) PENDING txn                    -> left untouched.

These are behavior tests against the real Docker-backed Postgres harness
(``tests/fixtures/docker_harness.py``). The ONLY mocked boundary is the Zarinpal
*network* (a fake gateway), which we do not own — everything else (persistence,
crediting, locking, status transitions) runs for real (spec Req 10).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.clock import SystemClock
from sootak.modules.billing.domain.enums import (
    PaymentMethod,
    TransactionStatus,
    TransactionType,
)
from sootak.modules.billing.domain.ports import (
    BillingConfig,
    PaymentVerificationResult,
)
from sootak.modules.billing.infrastructure.models import TransactionModel
from sootak.modules.billing.infrastructure.payment_adapters import TOMAN_TO_RIAL
from sootak.modules.billing.infrastructure.repositories import (
    BillingRepository,
    TransactionRepository,
)


pytestmark = [pytest.mark.billing, pytest.mark.payment]


# --------------------------------------------------------------------------- #
# Fake Zarinpal gateway — the ONLY mocked boundary (a system we do not own).
# --------------------------------------------------------------------------- #
class FakeZarinpalGateway:
    """A controllable stand-in for the Zarinpal gateway's ``verify_payment``.

    Records every authority it was asked to verify so tests can assert that a
    fresh (within-timeout) transaction is never touched.
    """

    def __init__(
        self,
        *,
        verified: bool,
        reported_amount_rial: int | None = None,
        error_code: str | None = None,
    ) -> None:
        self._verified = verified
        self._reported_amount_rial = reported_amount_rial
        self._error_code = error_code
        self.verified_authorities: list[str] = []

    def get_gateway_name(self) -> str:
        return "zarinpal"

    def supports_pre_checkout(self) -> bool:
        return False

    async def initiate_payment(self, request: Any) -> Any:  # pragma: no cover
        raise NotImplementedError

    async def verify_payment(self, request: Any) -> PaymentVerificationResult:
        self.verified_authorities.append(request.gateway_payment_id)
        if self._verified:
            gateway_response: dict[str, Any] = {
                "ref_id": "REF-RECON",
                "authority": request.gateway_payment_id,
                "verified": True,
            }
            if self._reported_amount_rial is not None:
                gateway_response["amount"] = self._reported_amount_rial
            return PaymentVerificationResult(
                verified=True,
                ref_id="REF-RECON",
                error_code=None,
                gateway_response=gateway_response,
            )
        return PaymentVerificationResult(
            verified=False,
            ref_id=None,
            error_code=self._error_code or "authority_invalid_or_expired",
            gateway_response={},
        )

    async def handle_callback(self, request: Any) -> Any:  # pragma: no cover
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
_TIMEOUT_MIN = 30


def _billing_config(**overrides: Any) -> BillingConfig:
    cfg = BillingConfig(
        billing_enabled=True,
        billing_topup_credits_expire_days=365,
        payment_pending_timeout_min=_TIMEOUT_MIN,
    )
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def _build_service(session: Any, gateway: FakeZarinpalGateway) -> Any:
    from sootak.modules.billing.application.payment_service import PaymentService

    return PaymentService(
        session,
        {"zarinpal": gateway},
        config=_billing_config(),
        clock=SystemClock(),
        id_generator=_IdGen(),
    )


class _IdGen:
    _counter = 0

    def new_id(self, prefix: str) -> str:
        _IdGen._counter += 1
        return f"{prefix}_{_IdGen._counter}"


async def _seed_user(session: Any, user_id: str) -> None:
    from sootak.modules.transcription.infrastructure.models import UserModel

    session.add(
        UserModel(
            id=user_id,
            preferred_language="fa",
            is_active=True,
            welcome_credits_granted=False,
        )
    )
    await session.commit()


async def _insert_transaction(
    session: Any,
    *,
    txn_id: str,
    user_id: str,
    status: TransactionStatus,
    age_minutes: int,
    payment_method: PaymentMethod = PaymentMethod.ZARINPAL,
    authority: str | None = "AUTH-1",
    amount_toman: int = 1000,
    credits_added: int = 100,
) -> None:
    """Insert a transaction with an explicit (possibly aged) created_at."""
    created_at = datetime.now(UTC) - timedelta(minutes=age_minutes)
    session.add(
        TransactionModel(
            id=txn_id,
            user_id=user_id,
            type=TransactionType.TOP_UP.value,
            plan_id=None,
            amount_toman=amount_toman,
            credits_added=credits_added,
            payment_method=payment_method.value,
            status=status.value,
            payment_gateway_id=authority,
            created_at=created_at,
        )
    )
    await session.commit()


async def _get_balance(session: Any, user_id: str) -> int:
    repo = BillingRepository(session, clock=SystemClock(), id_generator=_IdGen())
    balance = await repo.get_credit_balance(user_id)
    return balance.total_credits if balance is not None else 0


async def _get_status(session: Any, txn_id: str) -> str:
    repo = TransactionRepository(session, clock=SystemClock())
    txn = await repo.get_transaction(txn_id)
    assert txn is not None
    return txn.status.value


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #
async def test_stale_paid_zarinpal_txn_is_completed_and_credited_exactly_once(
    harness_db_session: Any,
) -> None:
    """A stale PENDING Zarinpal txn that verify says was paid -> COMPLETED, +credits once."""
    session = harness_db_session
    user_id = "u_recon_paid"
    await _seed_user(session, user_id)
    await _insert_transaction(
        session,
        txn_id="txn_paid",
        user_id=user_id,
        status=TransactionStatus.PENDING,
        age_minutes=_TIMEOUT_MIN + 30,
        amount_toman=1000,
        credits_added=100,
    )

    gateway = FakeZarinpalGateway(
        verified=True, reported_amount_rial=1000 * TOMAN_TO_RIAL
    )
    service = _build_service(session, gateway)

    summary = await service.reconcile_pending_payments()

    assert summary["completed"] == 1
    assert await _get_status(session, "txn_paid") == TransactionStatus.COMPLETED.value
    assert await _get_balance(session, user_id) == 100

    # Idempotent on re-run: the transaction is no longer stale, so it is not
    # re-examined and the balance is NOT credited a second time.
    summary2 = await service.reconcile_pending_payments()
    assert summary2["examined"] == 0
    assert await _get_status(session, "txn_paid") == TransactionStatus.COMPLETED.value
    assert await _get_balance(session, user_id) == 100


async def test_stale_unpaid_zarinpal_txn_is_failed_without_credit(
    harness_db_session: Any,
) -> None:
    """A stale PENDING txn that verify says was NOT paid -> FAILED, no credit."""
    session = harness_db_session
    user_id = "u_recon_unpaid"
    await _seed_user(session, user_id)
    await _insert_transaction(
        session,
        txn_id="txn_unpaid",
        user_id=user_id,
        status=TransactionStatus.PENDING,
        age_minutes=_TIMEOUT_MIN + 30,
    )

    gateway = FakeZarinpalGateway(verified=False, error_code="authority_invalid_or_expired")
    service = _build_service(session, gateway)

    summary = await service.reconcile_pending_payments()

    assert summary["failed"] == 1
    assert await _get_status(session, "txn_unpaid") == TransactionStatus.FAILED.value
    assert await _get_balance(session, user_id) == 0


async def test_fresh_within_timeout_pending_txn_is_left_untouched(
    harness_db_session: Any,
) -> None:
    """A fresh (within-timeout) PENDING txn is not verified, not completed, not failed."""
    session = harness_db_session
    user_id = "u_recon_fresh"
    await _seed_user(session, user_id)
    await _insert_transaction(
        session,
        txn_id="txn_fresh",
        user_id=user_id,
        status=TransactionStatus.PENDING,
        age_minutes=1,  # well within the 30-minute timeout
    )

    gateway = FakeZarinpalGateway(verified=True, reported_amount_rial=1000 * TOMAN_TO_RIAL)
    service = _build_service(session, gateway)

    summary = await service.reconcile_pending_payments()

    assert summary["examined"] == 0
    assert gateway.verified_authorities == [], "fresh txn must not be verified"
    assert await _get_status(session, "txn_fresh") == TransactionStatus.PENDING.value
    assert await _get_balance(session, user_id) == 0


async def test_stale_bale_wallet_pending_txn_is_left_pending_without_credit(
    harness_db_session: Any,
) -> None:
    """A stale Bale-wallet PENDING txn is left PENDING (skipped), no credit.

    Policy: Bale-wallet charges cannot be verified server-side. If the ingress
    was down when the user approved the invoice, the charge DID happen but the
    callback was lost — marking the row FAILED would strand that money with no
    recovery path, so the sweep skips it instead.
    """
    session = harness_db_session
    user_id = "u_recon_bale"
    await _seed_user(session, user_id)
    await _insert_transaction(
        session,
        txn_id="txn_bale",
        user_id=user_id,
        status=TransactionStatus.PENDING,
        age_minutes=_TIMEOUT_MIN + 30,
        payment_method=PaymentMethod.BALE_WALLET,
        authority=None,
    )

    # No zarinpal verify should be consulted for a Bale-wallet transaction.
    gateway = FakeZarinpalGateway(verified=True, reported_amount_rial=1000 * TOMAN_TO_RIAL)
    service = _build_service(session, gateway)

    summary = await service.reconcile_pending_payments()

    assert summary["skipped"] == 1
    assert summary["failed"] == 0
    assert gateway.verified_authorities == []
    assert await _get_status(session, "txn_bale") == TransactionStatus.PENDING.value
    assert await _get_balance(session, user_id) == 0


async def test_amount_mismatch_on_verify_fails_closed_without_credit(
    harness_db_session: Any,
) -> None:
    """Verify says paid but the reported amount mismatches -> FAILED, no credit (fail closed)."""
    session = harness_db_session
    user_id = "u_recon_mismatch"
    await _seed_user(session, user_id)
    await _insert_transaction(
        session,
        txn_id="txn_mismatch",
        user_id=user_id,
        status=TransactionStatus.PENDING,
        age_minutes=_TIMEOUT_MIN + 30,
        amount_toman=1000,
    )

    # Reports a paid amount that does not match 1000 Toman (=10000 Rial).
    gateway = FakeZarinpalGateway(verified=True, reported_amount_rial=999)
    service = _build_service(session, gateway)

    summary = await service.reconcile_pending_payments()

    assert summary["failed"] == 1
    assert await _get_status(session, "txn_mismatch") == TransactionStatus.FAILED.value
    assert await _get_balance(session, user_id) == 0


async def test_transient_verify_error_leaves_txn_pending_for_retry(
    harness_db_session: Any,
) -> None:
    """A transient verify error (timeout/gateway) leaves the txn PENDING for a later run."""
    session = harness_db_session
    user_id = "u_recon_transient"
    await _seed_user(session, user_id)
    await _insert_transaction(
        session,
        txn_id="txn_transient",
        user_id=user_id,
        status=TransactionStatus.PENDING,
        age_minutes=_TIMEOUT_MIN + 30,
    )

    gateway = FakeZarinpalGateway(verified=False, error_code="timeout")
    service = _build_service(session, gateway)

    summary = await service.reconcile_pending_payments()

    assert summary["skipped"] == 1
    assert summary["failed"] == 0
    assert await _get_status(session, "txn_transient") == TransactionStatus.PENDING.value
    assert await _get_balance(session, user_id) == 0


# --------------------------------------------------------------------------- #
# Job wrapper gating + scheduler registration (no DB / no broker required).
# --------------------------------------------------------------------------- #
async def test_reconcile_job_is_gated_by_billing_enabled() -> None:
    """The scheduled job wrapper is a no-op when billing is disabled."""
    from sootak.modules.billing.workers.scheduled_jobs import (
        reconcile_pending_payments_job,
    )

    class _Settings:
        billing_enabled = False

    result = await reconcile_pending_payments_job(session=cast(AsyncSession, None), settings=_Settings())
    assert result == {"status": "skipped", "reason": "billing_disabled"}


def test_reconcile_cron_task_is_registered() -> None:
    """The reconciliation job is registered on the broker with its cron schedule.

    Guarded via source (the test suite mocks the broker, so importing the worker
    module to introspect registered tasks is not viable). The worker module is
    where the worker process discovers cron tasks, and the scheduler imports it.
    """
    worker_src = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "sootak"
        / "platform"
        / "queue"
        / "worker.py"
    ).read_text(encoding="utf-8")
    assert "billing.reconcile_pending_payments" in worker_src
    assert "billing_reconcile_pending_cron" in worker_src
    assert "run_reconcile_pending_payments_job" in worker_src
