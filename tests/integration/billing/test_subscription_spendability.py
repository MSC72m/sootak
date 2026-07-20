"""Docker-backed subscription spendability behavior tests.

Only payment transport is faked; persistence and entitlement state use the
migrated Postgres harness supplied by ``db_session``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from sootak.common.clock import SystemClock
from sootak.modules.billing.application.entitlement_service import EntitlementService
from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.domain.entities import SubscriptionRequiredError
from sootak.modules.billing.domain.enums import PlanTier, SubscriptionStatus
from sootak.modules.billing.domain.ports import BillingConfig
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    PlanModel,
    SubscriptionModel,
)
from sootak.modules.billing.infrastructure.repositories import SubscriptionRepository
from sootak.modules.transcription.infrastructure.models import UserModel


class _Ids:
    counter = 0

    def new_id(self, prefix: str) -> str:
        self.counter += 1
        return f"{prefix}-spend-{self.counter}"


async def _seed(session, user_id: str, status: SubscriptionStatus | None) -> None:
    session.add(UserModel(id=user_id, preferred_language="fa", is_active=True))
    await session.flush()
    plan_id = f"basic-{user_id}"
    session.add(
        PlanModel(
            id=plan_id, name="basic", name_fa="پایه", tier=PlanTier.BASIC.value,
            credits=100, price_toman=1000, validity_period_days=30, features={"ai_features_enabled": False},
            is_active=True,
        )
    )
    await session.flush()
    session.add(CreditBalanceModel(user_id=user_id, total_credits=77, reserved_credits=0))
    if status is not None:
        session.add(
            SubscriptionModel(
                id=f"sub-{user_id}", user_id=user_id, plan_id=plan_id, status=status.value,
                started_at=datetime.now(UTC) - timedelta(days=31),
                expires_at=datetime.now(UTC) - timedelta(days=1),
                grace_period_until=(datetime.now(UTC) + timedelta(days=1)
                                    if status == SubscriptionStatus.GRACE_PERIOD else None),
            )
        )
    await session.commit()


def _entitlements(session):
    return EntitlementService(session, config=BillingConfig(), clock=SystemClock(), id_generator=_Ids())


@pytest.mark.billing
async def test_no_subscription_and_expired_credits_are_frozen_without_mutation(db_session) -> None:
    """No-subscription and expired states reject spend/top-up and retain balance."""
    for user_id, status in (("spend-none", None), ("spend-expired", SubscriptionStatus.EXPIRED)):
        await _seed(db_session, user_id, status)
        entitlements = _entitlements(db_session)
        with pytest.raises(SubscriptionRequiredError) as error:
            await entitlements.check_transcription_entitlement(user_id, 60)
        assert error.value.error_code == "subscription_required"
        assert error.value.details["required_statuses"] == ["active", "grace_period"]
        payment = PaymentService(db_session, {}, config=BillingConfig(), clock=SystemClock(), id_generator=_Ids())
        with pytest.raises(SubscriptionRequiredError):
            await payment.initiate_zarinpal_top_up(user_id, 1)
        balance = await db_session.get(CreditBalanceModel, user_id)
        assert balance.total_credits == 77


@pytest.mark.billing
async def test_grace_is_spendable_and_terminal_subscription_is_reactivated_in_place(db_session) -> None:
    """Grace permits spend checks; an expired row is reused on renewal, preserving credits."""
    await _seed(db_session, "spend-grace", SubscriptionStatus.GRACE_PERIOD)
    allowed = await _entitlements(db_session).check_transcription_entitlement("spend-grace", 60)
    assert allowed["allowed"] is True

    await _seed(db_session, "spend-renew", SubscriptionStatus.EXPIRED)
    payment = PaymentService(db_session, {}, config=BillingConfig(), clock=SystemClock(), id_generator=_Ids())
    plan = await payment._plan_repo.get_plan("basic-spend-renew")
    action, expiry = await payment._create_or_update_subscription("spend-renew", plan, "txn-renew")
    assert action == "activated"
    assert expiry is not None
    assert expiry > datetime.now(UTC)
    rows = (await db_session.execute(select(SubscriptionModel).where(SubscriptionModel.user_id == "spend-renew"))).scalars().all()
    assert len(rows) == 1
    assert rows[0].status == SubscriptionStatus.ACTIVE.value
    assert rows[0].plan_id == "basic-spend-renew"
    assert (await db_session.get(CreditBalanceModel, "spend-renew")).total_credits == 77
    current = await SubscriptionRepository(db_session, clock=SystemClock()).get_user_subscription("spend-renew")
    assert current is not None
    assert current.is_active()


@pytest.mark.billing
async def test_overdue_active_subscription_cannot_spend_when_expiry_scheduler_is_delayed(
    db_session,
) -> None:
    """Expiry is enforced at the entitlement boundary, not only by the scheduler."""
    await _seed(db_session, "spend-overdue-active", SubscriptionStatus.ACTIVE)

    with pytest.raises(SubscriptionRequiredError):
        await _entitlements(db_session).check_transcription_entitlement(
            "spend-overdue-active", 60
        )

    # Rejection is a pure entitlement decision: it does not consume frozen credit.
    balance = await db_session.get(CreditBalanceModel, "spend-overdue-active")
    assert balance is not None
    assert balance.total_credits == 77
