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
