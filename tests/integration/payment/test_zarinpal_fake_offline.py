"""Offline, fixture-backed fake Zarinpal v4 suite (Task 11 / Req 6, Req 10.5).

The everyday payment suite must not depend on outbound network. This module
replays the **real captured** Zarinpal sandbox responses from
``tests/fixtures/zarinpal/`` through the real :class:`ZarinpalAdapter` (only the
HTTP transport — an un-owned system — is faked) and, where Docker is available,
drives the full :class:`PaymentService` credit flow against a real Postgres via
the Docker harness.

Coverage:
* request code 100 (Toman -> Rial x10 conversion at the boundary, BUG-11)
* verify code 100 (first verify, integer ref_id)
* verify code 101 (already verified -> idempotent SUCCESS, BUG-12)
* verify code -51 (session invalid) and -9 (validation) -> structured failure
* verify code -50 (amount mismatch) -> fail-closed structured error
* gateway-reported amount mismatch before crediting (BUG-13)
* ref_id persisted to the dedicated transaction column (BUG-14)
* request / verify timeout -> structured retryable PaymentGatewayError

The live-sandbox proof lives in ``test_zarinpal_sandbox_live.py`` (network,
auto-skips offline).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
import uuid

import httpx
import pytest

from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.domain.enums import (
    PaymentMethod,
    TransactionStatus,
    TransactionType,
)
from sootak.modules.billing.infrastructure.payment_adapters import ZarinpalAdapter
from sootak.modules.billing.infrastructure.payment_gateway import PaymentGatewayError
from sootak.platform.container.billing_adapters import (
    build_billing_service,
    build_payment_service,
    build_transaction_repository,
)


pytestmark = [pytest.mark.billing, pytest.mark.payment]

_FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "zarinpal"


def _load(name: str) -> dict[str, Any]:
    """Load a captured Zarinpal fixture by file name."""
    return json.loads((_FIXTURES_DIR / name).read_text(encoding="utf-8"))


class _FakeResponse:
    """Minimal httpx.Response stand-in exposing status_code + json()."""

    def __init__(self, payload: dict[str, Any], status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> dict[str, Any]:
        return self._payload


class FakeZarinpalTransport:
    """Fixture-backed fake HTTP transport replaying real Zarinpal v4 responses.

    Routes by endpoint (``/request.json`` vs ``/verify.json``). ``verify_queue``
    is consumed in order so a second verify of the same authority can return the
    real code-101 (already-verified) fixture. Set ``raise_timeout`` to simulate a
    network timeout at the boundary.
    """

    def __init__(
        self,
        *,
        request_payload: dict[str, Any] | None = None,
        request_status: int = 200,
        verify_queue: list[tuple[dict[str, Any], int]] | None = None,
        raise_timeout: bool = False,
    ) -> None:
        self._request_payload = request_payload
        self._request_status = request_status
        self._verify_queue = list(verify_queue or [])
        self._raise_timeout = raise_timeout
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def post(self, url: str, json: dict[str, Any]) -> _FakeResponse:
        self.calls.append((url, json))
        if self._raise_timeout:
            raise httpx.TimeoutException("simulated Zarinpal timeout")
        if url.endswith("/request.json"):
            assert self._request_payload is not None, "no request fixture configured"
            return _FakeResponse(self._request_payload, self._request_status)
        if url.endswith("/verify.json"):
            assert self._verify_queue, "verify called more times than configured"
            # Keep the last configured response for repeated verifies.
            payload, status = (
                self._verify_queue.pop(0)
                if len(self._verify_queue) > 1
                else self._verify_queue[0]
            )
            return _FakeResponse(payload, status)
        raise AssertionError(f"unexpected Zarinpal endpoint: {url}")


def _adapter(transport: FakeZarinpalTransport) -> ZarinpalAdapter:
    return ZarinpalAdapter(http_client=transport)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# Adapter-level behavior (offline, no DB)
# --------------------------------------------------------------------------- #
class TestZarinpalAdapterOffline:
    """Adapter behavior driven by the captured fixtures — no network, no DB."""

    async def test_request_success_converts_toman_to_rial(self) -> None:
        transport = FakeZarinpalTransport(request_payload=_load("request_success.json"))
        adapter = _adapter(transport)

        result = await adapter.request_payment(
            amount=1000, description="top-up", callback_url="https://cb"
        )

        assert result["authority"] == "S00000000000000000000000000000e3vqwl"
        assert "StartPay" in result["payment_url"]
        # BUG-11: 1000 Toman must reach Zarinpal as 10000 Rial.
        assert transport.calls[0][1]["amount"] == 10000

    async def test_request_validation_error_raises_structured(self) -> None:
        transport = FakeZarinpalTransport(
            request_payload=_load("request_error_merchant_invalid_code_-9.json"),
            request_status=422,
        )
        adapter = _adapter(transport)

        with pytest.raises(PaymentGatewayError) as excinfo:
            await adapter.request_payment(
                amount=1000, description="x", callback_url="https://cb"
            )
        assert excinfo.value.error_code == "validation_error"

    async def test_verify_success_code_100(self) -> None:
        transport = FakeZarinpalTransport(
            verify_queue=[(_load("verify_success_code_100.json"), 200)]
        )
        adapter = _adapter(transport)

        result = await adapter.verify_payment_legacy(authority="A" * 36, amount=1500)

        assert result["verified"] is True
        assert result["code"] == 100
        assert result["ref_id"] == 275350001  # integer ref_id per contract
        assert result["amount"] == 15000  # 1500 Toman x10
        assert result["already_verified"] is False

    async def test_verify_code_101_is_idempotent_success(self) -> None:
        transport = FakeZarinpalTransport(
            verify_queue=[(_load("verify_already_verified_code_101.json"), 200)]
        )
        adapter = _adapter(transport)

        result = await adapter.verify_payment_legacy(authority="A" * 36, amount=1500)

        # BUG-12: 101 is a genuine (idempotent) success, not a failure.
        assert result["verified"] is True
        assert result["code"] == 101
        assert result["already_verified"] is True
        assert result["ref_id"] == 275350001

    async def test_verify_session_invalid_code_minus_51(self) -> None:
        transport = FakeZarinpalTransport(
            verify_queue=[(_load("verify_session_invalid_code_-51.json"), 401)]
        )
        adapter = _adapter(transport)

        result = await adapter.verify_payment_legacy(authority="A" * 36, amount=1500)

        assert result["verified"] is False
        assert result["code"] == -51
        assert result["error_code"] == "session_invalid"

    async def test_verify_validation_error_code_minus_9(self) -> None:
        transport = FakeZarinpalTransport(
            verify_queue=[(_load("verify_error_authority_length_code_-9.json"), 422)]
        )
        adapter = _adapter(transport)

        result = await adapter.verify_payment_legacy(authority="short", amount=1500)

        assert result["verified"] is False
        assert result["code"] == -9
        assert result["error_code"] == "validation_error"

    async def test_verify_amount_mismatch_code_minus_50(self) -> None:
        # -50 (verify amount != paid amount) is not reliably reproducible in the
        # live sandbox; use the documented envelope shape (contract §7).
        minus_50 = {
            "data": {},
            "errors": {"message": "Verify amount does not match.", "code": -50, "validations": []},
        }
        transport = FakeZarinpalTransport(verify_queue=[(minus_50, 422)])
        adapter = _adapter(transport)

        result = await adapter.verify_payment_legacy(authority="A" * 36, amount=1500)

        assert result["verified"] is False
        assert result["error_code"] == "amount_mismatch"

    async def test_request_timeout_raises_retryable(self) -> None:
        transport = FakeZarinpalTransport(raise_timeout=True)
        adapter = _adapter(transport)

        with pytest.raises(PaymentGatewayError) as excinfo:
            await adapter.request_payment(
                amount=1000, description="x", callback_url="https://cb"
            )
        assert excinfo.value.error_code == "timeout"
        assert excinfo.value.is_retryable is True

    async def test_verify_timeout_raises_retryable(self) -> None:
        transport = FakeZarinpalTransport(raise_timeout=True)
        adapter = _adapter(transport)

        with pytest.raises(PaymentGatewayError) as excinfo:
            await adapter.verify_payment_legacy(authority="A" * 36, amount=1500)
        assert excinfo.value.error_code == "timeout"
        assert excinfo.value.is_retryable is True


# --------------------------------------------------------------------------- #
# Service-level behavior against a REAL Postgres (Docker harness). Only the
# Zarinpal HTTP transport is faked; credits/transaction rows are real.
# Skips cleanly when Docker is unavailable.
# --------------------------------------------------------------------------- #
async def _seed_pending_top_up(session, *, amount_toman: int, credits: int, authority: str) -> str:
    """Insert a user + PENDING Zarinpal top-up transaction; return (user_id)."""
    from sootak.modules.billing.domain.entities import Transaction
    from sootak.modules.billing.infrastructure.repositories import TransactionRepository
    from sootak.modules.transcription.infrastructure.models import UserModel

    user_id = f"bale:{uuid.uuid4().hex[:12]}"
    session.add(
        UserModel(
            id=user_id,
            preferred_language="fa",
            is_active=True,
            welcome_credits_granted=False,
        )
    )
    await session.commit()

    repo = build_transaction_repository(session)
    txn = Transaction(
        id=f"txn_{uuid.uuid4().hex[:12]}",
        user_id=user_id,
        type=TransactionType.TOP_UP,
        amount_toman=amount_toman,
        credits_added=credits,
        payment_method=PaymentMethod.ZARINPAL,
        status=TransactionStatus.PENDING,
    )
    await repo.create_transaction(txn)
    await repo.update_transaction(
        transaction_id=txn.id, updates={"payment_gateway_id": authority}
    )
    await session.commit()
    return user_id


class TestZarinpalServiceFlowRealDB:
    """Full verify->credit flow through PaymentService on a real DB."""

    async def test_verify_100_credits_once_and_persists_ref_id(
        self, harness_db_session
    ) -> None:
        from sootak.modules.billing.application.services import BillingService
        from sootak.modules.billing.infrastructure.repositories import TransactionRepository

        authority = "S" + "0" * 35
        user_id = await _seed_pending_top_up(
            harness_db_session, amount_toman=1000, credits=100, authority=authority
        )

        transport = FakeZarinpalTransport(
            verify_queue=[
                (_load("verify_success_code_100.json"), 200),
                (_load("verify_already_verified_code_101.json"), 200),
            ]
        )
        service = build_payment_service(
            session=harness_db_session,
            zarinpal_adapter=_adapter(transport),
        )

        result = await service.verify_zarinpal_callback(authority=authority, status="OK")
        assert result["status"] == "completed"
        assert result["verified"] is True

        repo = build_transaction_repository(harness_db_session)
        txn = await repo.get_transaction_by_gateway_id(authority)
        assert txn is not None
        assert txn.status == TransactionStatus.COMPLETED
        # BUG-14: ref_id persisted in its own column (integer -> stored as text).
        assert txn.ref_id == "275350001"

        billing = build_billing_service(harness_db_session)
        balance = await billing.get_credit_balance(user_id)
        assert balance["total_credits"] == 100

        # Duplicate/idempotent callback (would return 101 from gateway) must not
        # double-credit: the service short-circuits on the COMPLETED status.
        result2 = await service.verify_zarinpal_callback(authority=authority, status="OK")
        assert result2["status"] == "already_completed"
        balance2 = await billing.get_credit_balance(user_id)
        assert balance2["total_credits"] == 100

    async def test_amount_mismatch_fails_closed_no_credit(self, harness_db_session) -> None:
        from sootak.modules.billing.application.services import BillingService
        from sootak.modules.billing.infrastructure.repositories import TransactionRepository

        authority = "S" + "1" * 35
        user_id = await _seed_pending_top_up(
            harness_db_session, amount_toman=1000, credits=100, authority=authority
        )

        # Gateway reports a paid amount (5000 Rial) that does NOT match the
        # expected 1000 Toman x10 = 10000 Rial (BUG-13).
        tampered = _load("verify_success_code_100.json")
        tampered["data"]["amount"] = 5000
        transport = FakeZarinpalTransport(verify_queue=[(tampered, 200)])
        service = build_payment_service(
            session=harness_db_session,
            zarinpal_adapter=_adapter(transport),
        )

        result = await service.verify_zarinpal_callback(authority=authority, status="OK")
        assert result["status"] == "amount_mismatch"
        assert result["verified"] is False

        repo = build_transaction_repository(harness_db_session)
        txn = await repo.get_transaction_by_gateway_id(authority)
        assert txn is not None
        assert txn.status == TransactionStatus.FAILED

        billing = build_billing_service(harness_db_session)
        balance = await billing.get_credit_balance(user_id)
        assert balance["total_credits"] == 0
