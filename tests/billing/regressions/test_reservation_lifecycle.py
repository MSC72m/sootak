"""Regression tests for the pre-paid reservation lifecycle.

Covers:
* BUG-04 — reserve()/release() never wired; reserved_credits never persisted.
* BUG-05 — usage worker "accept billing loss" post-paid path.
* BUG-06 — AI-feature billing is post-paid deduct (no reserve/settle/release).

See docs/billing/bug-inventory-v1.md.
"""

from __future__ import annotations

import uuid

import pytest

from sootak.app.bootstrap.billing_adapters import (
    build_billing_service,
)
from sootak.modules.billing.application.credit_service import BillingService
from tests.billing.regressions.conftest import read_source, seed_user


pytestmark = [pytest.mark.billing]


def test_bug04_billing_service_exposes_reservation_api() -> None:
    """BUG-04: BillingService must expose reserve/settle/release for the pre-paid model."""
    missing = [m for m in ("reserve", "settle", "release") if not hasattr(BillingService, m)]
    assert not missing, f"BillingService is missing reservation methods: {missing}"


def test_bug04_reserved_credits_is_persisted_by_a_repository_write() -> None:
    """BUG-04: some repository write must actually set reserved_credits (not only default 0)."""
    source = read_source("modules/billing/infrastructure/repositories.py")
    # The only current occurrence is `reserved_credits=0` at creation. A real reservation path must
    # update reserved_credits to a non-zero, caller-supplied amount.
    assert "reserved_credits=amount" in source.replace(" ", "") or "credit_reservations" in source, (
        "no repository path persists reserved_credits or a credit_reservations table exists"
    )


def test_bug05_postpaid_usage_event_pipeline_is_removed() -> None:
    """BUG-05 (final state): the post-paid usage-event pipeline is fully removed.

    The pre-paid reserve()/settle() model replaced it; keeping the legacy
    post-paid consumer around risked double-charging users (post-paid deduct on
    top of an already-settled reservation).
    """
    from tests.billing.regressions.conftest import SRC_ROOT

    assert not (SRC_ROOT / "modules/billing/workers/usage_worker.py").exists(), (
        "legacy post-paid usage worker must not exist alongside the reserve/settle flow"
    )
    publisher_source = read_source("platform/queue/publisher.py")
    assert "publish_usage_event" not in publisher_source, (
        "QueuePublisher still exposes the dead post-paid publish_usage_event entry point"
    )
    assert "billing loss accepted" not in read_source(
        "modules/billing/application/credit_service.py"
    ).lower(), (
        "BillingService still swallows InsufficientCreditsError as an accepted billing loss"
    )


def test_bug06_ai_feature_billing_uses_reservation_not_postpaid_deduct() -> None:
    """BUG-06: AI-feature billing must reserve/settle, not deduct after the run completes."""
    source = read_source("modules/intelligence/application/worker_services.py")
    uses_reservation = any(tok in source for tok in ("reserve(", "settle(", "release("))
    assert uses_reservation, (
        "_bill_completed_run deducts post-hoc; AI features must reserve before running and settle after"
    )


async def test_bug04_reserve_holds_credits_and_reduces_available(harness_db_session) -> None:
    """BUG-04 (behavior): reserving 30 of 100 leaves total=100, reserved=30, available=70."""
    session = harness_db_session
    user_id = f"bale:resv-{uuid.uuid4().hex[:12]}"
    await seed_user(session, user_id)
    from sootak.modules.billing.domain.enums import CreditSource

    service = build_billing_service(session)
    await service.add_credits(user_id, 100, CreditSource.TOP_UP)

    reserve = getattr(service, "reserve", None)
    if reserve is None:
        pytest.fail("BillingService.reserve() is not implemented (BUG-04)")

    await reserve(user_id=user_id, reservation_id=f"resv-{user_id}", amount=30)  # type: ignore[misc]
    balance = await service.get_credit_balance(user_id)
    assert balance["total_credits"] == 100
    assert balance["reserved_credits"] == 30
    assert balance["available_credits"] == 70
