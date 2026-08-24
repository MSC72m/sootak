"""Real-Postgres subscription/credit state-machine behavior coverage (A-G)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select

from sootak.common.clock import SystemClock
from sootak.modules.billing.application.entitlement_service import EntitlementService
from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.domain.entities import (
    DowngradeNotAllowedError,
    SubscriptionRequiredError,
    Transaction,
)
from sootak.modules.billing.domain.enums import (
    AIFeatureType,
    PaymentMethod,
    TransactionStatus,
    TransactionType,
)
from sootak.modules.billing.domain.ports import (
    BillingConfig,
    PaymentCallbackResult,
    PaymentInitiationResult,
    PaymentVerificationResult,
)
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    SubscriptionModel,
    TransactionModel,
)
from sootak.modules.transcription.infrastructure.models import UserModel
from tests.factories.billing_factories import create_test_plan


pytestmark = [pytest.mark.integration, pytest.mark.billing, pytest.mark.payment]


class Ids:
    n = 0

    def new_id(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}_transition_{self.n}"


class Gateway:
    def __init__(self, name: str = "zarinpal") -> None:
        self.name, self.n = name, 0

    def get_gateway_name(self) -> str:
        return self.name

    def supports_pre_checkout(self) -> bool:
        return self.name == "bale_wallet"

    async def initiate_payment(self, request: Any) -> PaymentInitiationResult:
        self.n += 1
        return PaymentInitiationResult(
            True, request.transaction_id, f"AUTH-{self.name}-{self.n}", "https://pay"
        )

    async def handle_callback(self, request: Any) -> PaymentCallbackResult:
        return PaymentCallbackResult(True, True)

    async def verify_payment(self, request: Any) -> PaymentVerificationResult:
        return PaymentVerificationResult(
            True, "REF-1", gateway_response={"amount": request.amount * 10}
        )


def cfg() -> BillingConfig:
    return BillingConfig(
        billing_enabled=True,
        zarinpal_callback_url="https://callback",
        billing_top_up_options={100: 1000},
    )


def service(session: Any, z: Gateway | None = None, b: Gateway | None = None) -> PaymentService:
    z, b = z or Gateway(), b or Gateway("bale_wallet")
    return PaymentService(
        session,
        {"zarinpal": z, "bale_wallet": b},
        config=cfg(),
        clock=SystemClock(),
        id_generator=Ids(),
    )


async def seed(
    session: Any,
    user: str,
    *,
    subscription: tuple[Any, str, datetime | None, datetime | None] | None = None,
) -> tuple[Any, Any]:
    basic = create_test_plan(
        plan_id=f"basic-{user}",
        tier="basic",
        credits=100,
        price_toman=1000,
        features={"ai_features_enabled": False},
    )
    pro = create_test_plan(
        plan_id=f"pro-{user}",
        tier="pro",
        credits=300,
        price_toman=3000,
        features={"ai_features_enabled": True},
    )
    session.add_all([UserModel(id=user, preferred_language="fa", is_active=True), basic, pro])
    await session.flush()
    if subscription:
        p, status, expires, grace = subscription
        session.add(
            SubscriptionModel(
                id=f"sub-{user}",
                user_id=user,
                plan_id=p.id,
                status=status,
                started_at=datetime.now(UTC) - timedelta(days=1),
                expires_at=expires,
                grace_period_until=grace,
            )
        )
    await session.commit()
    return basic, pro


async def complete_zarinpal(s: PaymentService, result: dict[str, Any]) -> dict[str, Any]:
    return await s.verify_zarinpal_callback(result["authority"], "OK")


async def test_a_active_renewal_extends_from_existing_expiry_and_credits_once(
    harness_db_session: Any,
) -> None:
    now = datetime.now(UTC)
    basic, _ = await seed(
        harness_db_session,
        "a",
        subscription=(
            create_test_plan(plan_id="basic-a"),
            "active",
            now + timedelta(days=10),
            None,
        ),
    )
    s = service(harness_db_session)
    result = await s.initiate_zarinpal_payment("a", basic.id)
    await complete_zarinpal(s, result)
    await complete_zarinpal(s, result)
    sub = (
        await harness_db_session.execute(
            select(SubscriptionModel).where(SubscriptionModel.user_id == "a")
        )
    ).scalar_one()
    balance = await harness_db_session.get(CreditBalanceModel, "a")
    assert sub.expires_at >= now + timedelta(days=39)
    assert balance.total_credits == basic.credits


async def test_b_upgrade_switches_now_and_adds_pro_credits_once(harness_db_session: Any) -> None:
    _basic, pro = await seed(
        harness_db_session,
        "b",
        subscription=(
            create_test_plan(plan_id="basic-b"),
            "active",
            datetime.now(UTC) + timedelta(days=20),
            None,
        ),
    )
    s = service(harness_db_session)
    r = await s.initiate_zarinpal_payment("b", pro.id)
    await complete_zarinpal(s, r)
    sub = (
        await harness_db_session.execute(
            select(SubscriptionModel).where(SubscriptionModel.user_id == "b")
        )
    ).scalar_one()
    bal = await harness_db_session.get(CreditBalanceModel, "b")
    assert sub.plan_id == pro.id
    assert sub.expires_at >= datetime.now(UTC) + timedelta(days=29)
    assert bal.total_credits == pro.credits


async def test_c_downgrade_rejected_without_transaction(harness_db_session: Any) -> None:
    basic, _pro = await seed(
        harness_db_session,
        "c",
        subscription=(
            create_test_plan(plan_id="pro-c", tier="pro"),
            "active",
            datetime.now(UTC) + timedelta(days=2),
            None,
        ),
    )
    s = service(harness_db_session)
    with pytest.raises(DowngradeNotAllowedError):
        await s.initiate_zarinpal_payment("c", basic.id)
    assert (
        await harness_db_session.execute(
            select(func.count())
            .select_from(TransactionModel)
            .where(TransactionModel.user_id == "c")
        )
    ).scalar_one() == 0


async def test_d_only_pending_same_plan_is_reused(harness_db_session: Any) -> None:
    basic, _ = await seed(harness_db_session, "d")
    s = service(harness_db_session)
    first = await s.initiate_zarinpal_payment("d", basic.id)
    assert (await s.initiate_zarinpal_payment("d", basic.id))["transaction_id"] == first[
        "transaction_id"
    ]
    await complete_zarinpal(s, first)
    second = await s.initiate_zarinpal_payment("d", basic.id)
    assert second["transaction_id"] != first["transaction_id"]
    await s.verify_zarinpal_callback(second["authority"], "NOK")
    third = await s.initiate_zarinpal_payment("d", basic.id)
    assert third["transaction_id"] != second["transaction_id"]


async def test_e_topup_requires_active_or_grace(harness_db_session: Any) -> None:
    s = service(harness_db_session)
    for user, status, expiry, grace, allowed in [
        ("e0", None, None, None, False),
        ("e1", "expired", datetime.now(UTC) - timedelta(days=1), None, False),
        ("e2", "canceled", datetime.now(UTC) + timedelta(days=1), None, False),
        (
            "e3",
            "grace_period",
            datetime.now(UTC) - timedelta(days=1),
            datetime.now(UTC) + timedelta(days=1),
            True,
        ),
    ]:
        _basic, _ = await seed(
            harness_db_session,
            user,
            subscription=(create_test_plan(plan_id=f"basic-{user}"), status, expiry, grace)
            if status
            else None,
        )
        if allowed:
            assert (await s.initiate_zarinpal_top_up(user, 100))["transaction_id"]
        else:
            with pytest.raises(SubscriptionRequiredError):
                await s.initiate_zarinpal_top_up(user, 100)


async def test_f_zarinpal_and_bale_completion_contract_and_idempotency(
    harness_db_session: Any,
) -> None:
    basic, _ = await seed(harness_db_session, "f")
    s = service(harness_db_session)
    z = await s.initiate_zarinpal_payment("f", basic.id)
    zr = await complete_zarinpal(s, z)
    assert set(zr["completion"]) == {
        "kind",
        "tier",
        "credits_added",
        "new_total_balance",
        "new_available_balance",
        "expires_at",
        "action",
    }
    b = await s.initiate_bale_wallet_payment("f", 1, basic.id)
    br = await s.handle_successful_payment(
        {
            "invoice_payload": b["transaction_id"],
            "telegram_payment_charge_id": "x",
            "provider_payment_charge_id": "y",
        }
    )
    dup = await s.handle_successful_payment(
        {
            "invoice_payload": b["transaction_id"],
            "telegram_payment_charge_id": "x",
            "provider_payment_charge_id": "y",
        }
    )
    bal = await harness_db_session.get(CreditBalanceModel, "f")
    assert "completion" in br
    assert dup["status"] == "already_completed"
    assert bal.total_credits == basic.credits * 2


async def test_g_ai_entitlement_freezes_then_reactivation_allows(harness_db_session: Any) -> None:
    _, pro = await seed(harness_db_session, "g")
    harness_db_session.add(CreditBalanceModel(user_id="g", total_credits=100))
    await harness_db_session.commit()
    e = EntitlementService(
        harness_db_session, config=cfg(), clock=SystemClock(), id_generator=Ids()
    )
    with pytest.raises(SubscriptionRequiredError):
        await e.check_ai_feature_entitlement("g", AIFeatureType.SUMMARY)
    assert (await harness_db_session.get(CreditBalanceModel, "g")).total_credits == 100
    harness_db_session.add(
        SubscriptionModel(
            id="sub-g",
            user_id="g",
            plan_id=pro.id,
            status="active",
            started_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )
    )
    await harness_db_session.commit()
    assert (await e.check_ai_feature_entitlement("g", AIFeatureType.SUMMARY))[
        "required_credits"
    ] == cfg().billing_ai_summary_cost


async def test_legacy_pending_downgrade_completion_honors_paid_invoice(
    harness_db_session: Any,
) -> None:
    """A verified charge must always be honored, even for a legacy downgrade.

    Policy: by completion time the user's money is already taken — denying the
    purchase then would strand paid money with no automated refund path. The
    downgrade guard lives at initiation time (DowngradeNotAllowedError); a
    transaction that slipped past it (pre-hardening row) completes normally.
    """
    now = datetime.now(UTC)
    basic, _pro = await seed(
        harness_db_session,
        "legacy-downgrade",
        subscription=(
            create_test_plan(plan_id="pro-legacy-downgrade", tier="pro"),
            "active",
            now + timedelta(days=10),
            None,
        ),
    )
    # Seed a transaction as it existed before initiation downgrade hardening.
    transaction = Transaction(
        id="txn-legacy-downgrade", user_id="legacy-downgrade",
        type=TransactionType.SUBSCRIPTION, plan_id=basic.id,
        amount_toman=basic.price_toman, credits_added=basic.credits,
        payment_method=PaymentMethod.ZARINPAL, status=TransactionStatus.PENDING,
    )
    await service(harness_db_session)._transaction_repo.create_transaction(transaction)
    await harness_db_session.commit()

    outcome = await service(harness_db_session)._complete_transaction(transaction, {"amount": 10000})
    assert outcome is not None
    persisted = await harness_db_session.get(TransactionModel, transaction.id)
    subscription = (await harness_db_session.execute(
        select(SubscriptionModel).where(SubscriptionModel.user_id == "legacy-downgrade")
    )).scalar_one()
    balance = await harness_db_session.get(CreditBalanceModel, "legacy-downgrade")
    assert persisted.status == TransactionStatus.COMPLETED.value
    # The user got exactly what they paid for.
    assert balance is not None
    assert balance.total_credits >= basic.credits
    assert subscription.plan_id == basic.id
