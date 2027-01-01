"""Unit tests for billing domain value objects and entity helpers."""

from __future__ import annotations

from datetime import timedelta

import pytest

from sootak.modules.billing.domain.entities import Plan
from sootak.modules.billing.domain.value_objects import (
    CreditAmount,
    ExpirationPolicy,
    Price,
)


pytestmark = pytest.mark.billing


def test_credit_amount_validation_and_arithmetic() -> None:
    with pytest.raises(ValueError, match="negative"):
        CreditAmount(-1)
    with pytest.raises(ValueError, match="exceeds maximum"):
        CreditAmount(1_000_001)
    assert (CreditAmount(5) + CreditAmount(3)).value == 8
    assert (CreditAmount(5) - CreditAmount(3)).value == 2
    assert CreditAmount(1) < CreditAmount(2)
    assert CreditAmount(2) <= CreditAmount(2)
    assert CreditAmount(3) > CreditAmount(2)
    assert CreditAmount(2) >= CreditAmount(2)


def test_price_validation() -> None:
    with pytest.raises(ValueError, match="negative"):
        Price(amount=-1)
    with pytest.raises(ValueError, match="required"):
        Price(amount=0, currency_code="")
    with pytest.raises(ValueError, match="Invalid currency"):
        Price(amount=0, currency_code="IRRT")
    assert Price(amount=100).currency_code == "IRT"


def test_expiration_policy_validation() -> None:
    with pytest.raises(ValueError, match="both"):
        ExpirationPolicy(duration=timedelta(days=1), never_expire=True)
    with pytest.raises(ValueError, match="either"):
        ExpirationPolicy(duration=None)
    with pytest.raises(ValueError, match="positive"):
        ExpirationPolicy(duration=timedelta(seconds=0))
    assert ExpirationPolicy(duration=None, never_expire=True).never_expire is True
    assert ExpirationPolicy(duration=timedelta(days=30)).duration == timedelta(days=30)


def test_plan_feature_helpers() -> None:
    plan = Plan(
        id="p1",
        name="pro",
        name_fa="حرفه‌ای",
        tier=None,  # type: ignore[arg-type]
        credits=1000,
        price=Price(amount=50000),
        validity_period_days=30,
        features={
            "ai_features_enabled": True,
            "requests_per_hour": 60,
            "concurrent_jobs": 3,
            "priority_processing": True,
        },
    )
    assert plan.has_ai_features() is True
    assert plan.get_requests_per_hour() == 60
    assert plan.get_concurrent_jobs() == 3
    assert plan.has_priority_processing() is True

    bare = Plan(
        id="p2",
        name="free",
        name_fa="رایگان",
        tier=None,  # type: ignore[arg-type]
        credits=0,
        price=Price(amount=0),
        validity_period_days=None,
        features={},
    )
    assert bare.has_ai_features() is False
    assert bare.get_requests_per_hour() == 0
    assert bare.get_concurrent_jobs() == 0
    assert bare.has_priority_processing() is False


def test_subscription_reads_honor_injected_now() -> None:
    """Subscription time-reads use the caller's clock reading when supplied."""
    from datetime import UTC, datetime

    from sootak.modules.billing.domain.entities import Subscription
    from sootak.modules.billing.domain.enums import SubscriptionStatus

    start = datetime(2027, 1, 1, tzinfo=UTC)
    sub = Subscription(
        id="sub-1",
        user_id="u1",
        plan_id="p1",
        status=SubscriptionStatus.ACTIVE,
        started_at=start,
        expires_at=start + timedelta(days=10),
        grace_period_until=start + timedelta(days=12),
    )

    inside = start + timedelta(days=5)
    after_expiry = start + timedelta(days=11)
    after_grace = start + timedelta(days=13)

    assert sub.is_active(now=inside) is True
    assert sub.is_active(now=after_expiry) is False
    assert sub.is_in_grace_period(now=after_expiry) is True
    assert sub.is_in_grace_period(now=after_grace) is False
    assert sub.is_active_or_in_grace(now=inside) is True
    assert sub.is_active_or_in_grace(now=after_expiry) is True
    assert sub.is_active_or_in_grace(now=after_grace) is False
    assert sub.should_expire(now=inside) is False
    assert sub.should_expire(now=after_expiry) is True

    # Default (no injected now) still uses the wall clock.
    wall_now = datetime.now(UTC)
    assert sub.is_active() is (wall_now < start + timedelta(days=10))
    far_future = Subscription(
        id="sub-2", user_id="u1", plan_id="p1", status=SubscriptionStatus.ACTIVE,
        started_at=wall_now, expires_at=wall_now + timedelta(days=3650),
    )
    assert far_future.is_active() is True
    long_past = Subscription(
        id="sub-3", user_id="u1", plan_id="p1", status=SubscriptionStatus.ACTIVE,
        started_at=wall_now - timedelta(days=3650), expires_at=wall_now - timedelta(days=3640),
    )
    assert long_past.is_active() is False
