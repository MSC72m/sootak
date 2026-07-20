"""Regression tests for domain-event publishing and low-balance notifications.

Covers:
* BUG-09 — CreditAdded/CreditDeducted/LowBalanceDetected are constructed and discarded.
* BUG-10 — low-balance notification is never delivered (TODO only).

See docs/billing/bug-inventory-v1.md.
"""

from __future__ import annotations

import inspect
import uuid

import pytest

from sootak.modules.billing.application.services import BillingService
from sootak.platform.container.billing_adapters import (
    build_billing_service,
)
from tests.billing.regressions.conftest import read_source, seed_user


pytestmark = [pytest.mark.billing]


def test_bug09_billing_service_has_an_event_publisher() -> None:
    """BUG-09: BillingService must be able to publish domain events (injected publisher port)."""
    sig = inspect.signature(BillingService.__init__)
    params = set(sig.parameters)
    has_publisher_param = any("publish" in p or "event" in p for p in params)
    source = read_source("modules/billing/application/services.py")
    # A real publish call — not just constructing the event object and dropping it.
    publishes = any(tok in source for tok in ("publish(", ".publish_event", "_event_publisher.publish"))
    assert has_publisher_param or publishes, (
        "CreditAdded/CreditDeducted/LowBalanceDetected are built then discarded; "
        "inject an EventPublisherPort and publish them"
    )


def test_bug10_low_balance_deduction_enqueues_a_notification() -> None:
    """BUG-10: the low-balance path must enqueue/deliver a notification, not just log a TODO."""
    source = read_source("modules/billing/application/services.py")
    assert "TODO: Publish event to notification queue" not in source, (
        "_check_low_balance_internal still only logs; it must enqueue a low-balance notification"
    )
    worker_source = read_source("modules/billing/workers/usage_worker.py")
    assert "TODO: Publish to notification queue" not in worker_source, (
        "usage_worker detects low balance but never enqueues a notification"
    )


async def test_bug09_deduction_publishes_credit_deducted_event(harness_db_session) -> None:
    """BUG-09 (behavior): a deduction must publish a CreditDeducted event via the injected publisher.

    Uses a fake publisher; if BillingService cannot accept one, the test fails (documenting the gap).
    """
    session = harness_db_session
    user_id = f"bale:evt-{uuid.uuid4().hex[:12]}"
    await seed_user(session, user_id)
    from sootak.modules.billing.domain.enums import CreditSource, DeductionReason

    published: list = []

    class FakePublisher:
        async def publish(self, event) -> None:
            published.append(event)

    try:
        service = build_billing_service(session, event_publisher=FakePublisher())  # type: ignore[call-arg]
    except TypeError:
        pytest.fail("BillingService does not accept an event_publisher port (BUG-09)")

    await service.add_credits(user_id, 100, CreditSource.TOP_UP)
    await service.deduct_credits(
        user_id=user_id,
        amount=10,
        reason=DeductionReason.TRANSCRIPTION,
        idempotency_key=f"evt-deduct-{user_id}",
    )
    assert any(type(e).__name__ == "CreditDeducted" for e in published), (
        "no CreditDeducted event was published on deduction"
    )
