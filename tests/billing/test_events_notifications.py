"""Behavior tests for billing domain events + low-balance notifications.

Task 9 (Req 5) — makes domain events real and delivers low-balance
notifications. Fixes BUG-09 (CreditAdded/CreditDeducted/LowBalanceDetected were
built then discarded) and BUG-10 (low-balance notification was a TODO).

Two layers are exercised, and only the **un-owned boundaries** are faked
(the queue transport and the Bale NotifierPort). Everything else is real:

* Real, migrated Postgres from the Docker harness (``tests/fixtures/docker_harness``)
  drives the BillingService -> EventPublisherPort path.
* The composition-root ``QueueEventPublisher`` / ``notification_worker`` are the
  real production code; we assert their **observable side effects** (the queued
  notification dict, and the NotifierPort invocation with the right chat + text),
  never internal call counts or log lines.

The full chain asserted here (minus the real RabbitMQ transport, which the
harness smoke test covers separately):

    deduct/settle crosses threshold
      -> BillingService publishes LowBalanceDetected
        -> QueueEventPublisher enqueues a low_balance notification
          -> notification_worker consumes it
            -> NotifierPort delivers to the user's chat
"""

from __future__ import annotations

from typing import cast

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.bootstrap.billing_adapters import (
    BaleNotifierAdapter,
    QueueEventPublisher,
    billing_config,
    billing_identity,
    build_billing_service,
)
from sootak.common.ids import new_id
from sootak.modules.billing.domain.enums import CreditSource, DeductionReason
from sootak.modules.billing.domain.events import (
    CreditAdded,
    CreditDeducted,
    LowBalanceDetected,
)
from sootak.modules.billing.workers import notification_worker
from sootak.modules.billing.workers.notification_worker import handle_notification_message
from sootak.modules.clients.base.adapter import BasePlatformAdapterService
from sootak.platform.queue.publisher import QueuePublisher


pytestmark = [pytest.mark.billing, pytest.mark.integration]


# --------------------------------------------------------------------------- #
# Test doubles for the un-owned boundaries (queue transport + Bale notifier).
# --------------------------------------------------------------------------- #
class FakePublisher:
    """Captures billing domain events published through EventPublisherPort."""

    def __init__(self) -> None:
        self.events: list = []

    async def publish(self, event) -> None:
        self.events.append(event)

    def of_type(self, event_type) -> list:
        return [e for e in self.events if type(e) is event_type]


class FakeQueue:
    """Captures notifications enqueued via ``publish_billing_notification``."""

    def __init__(self) -> None:
        self.messages: list[dict] = []

    async def publish_billing_notification(self, notification: dict) -> None:
        self.messages.append(notification)


class FakeNotifier:
    """Records NotifierPort deliveries (chat_id + text)."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_message(self, *, chat_id: str, text: str) -> None:
        self.sent.append({"chat_id": chat_id, "text": text})


class FakeBaleDelivery:
    """Stands in for BaleAdapterService.delivery (records send_message calls)."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def send_message(self, *, chat_id: str, text: str, markup=None) -> str:
        self.calls.append({"chat_id": chat_id, "text": text, "markup": markup})
        return "msg-1"


class FakeBaleAdapter:
    """Minimal stand-in for BaleAdapterService exposing ``.delivery``."""

    def __init__(self) -> None:
        self.delivery = FakeBaleDelivery()


# --------------------------------------------------------------------------- #
# Real Docker-backed Postgres fixtures (mirrors the Task 7 pattern).
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    eng = create_async_engine(migrated_postgres_dsn, pool_size=10, max_overflow=10)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine):
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


async def _seed_user(session_maker: async_sessionmaker[AsyncSession]) -> str:
    user_id = f"bale:evt-{new_id('u')}"
    async with session_maker() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, preferred_language, is_active, "
                "welcome_credits_granted) VALUES (:id, 'fa', true, false)"
            ),
            {"id": user_id},
        )
        await session.commit()
    return user_id


@pytest.fixture(autouse=True)
def _reset_notification_cooldowns():
    """The worker keeps an in-process cooldown map fallback; isolate every test."""
    notification_worker._inprocess_cooldowns.clear()
    yield
    notification_worker._inprocess_cooldowns.clear()


# --------------------------------------------------------------------------- #
# BUG-09 — BillingService publishes credit events through the injected port.
# --------------------------------------------------------------------------- #
async def test_add_credits_publishes_credit_added(session_maker) -> None:
    user_id = await _seed_user(session_maker)
    publisher = FakePublisher()
    async with session_maker() as session:
        service = build_billing_service(session, event_publisher=publisher)
        await service.add_credits(user_id, 100, CreditSource.TOP_UP)

    added = publisher.of_type(CreditAdded)
    assert len(added) == 1, "add_credits must publish exactly one CreditAdded"
    assert added[0].user_id == user_id
    assert added[0].amount == 100
    assert added[0].balance_after == 100


async def test_deduction_publishes_credit_deducted(session_maker) -> None:
    """BUG-09: a deduction publishes a CreditDeducted event via the injected publisher."""
    user_id = await _seed_user(session_maker)
    publisher = FakePublisher()
    async with session_maker() as session:
        service = build_billing_service(session, event_publisher=publisher)
        await service.add_credits(user_id, 200, CreditSource.TOP_UP)
        await service.deduct_credits(
            user_id=user_id,
            amount=10,
            reason=DeductionReason.TRANSCRIPTION,
            idempotency_key=f"evt-deduct-{new_id('k')}",
        )

    deducted = publisher.of_type(CreditDeducted)
    assert len(deducted) == 1, "deduct_credits must publish exactly one CreditDeducted"
    assert deducted[0].user_id == user_id
    assert deducted[0].amount == 10
    assert deducted[0].reason == DeductionReason.TRANSCRIPTION
    assert deducted[0].balance_after == 190


async def test_deduction_above_threshold_does_not_emit_low_balance(session_maker) -> None:
    """Staying comfortably above the threshold must NOT emit LowBalanceDetected."""
    user_id = await _seed_user(session_maker)
    publisher = FakePublisher()
    async with session_maker() as session:
        service = build_billing_service(session, event_publisher=publisher)
        # threshold defaults to 50; leave 190 available.
        await service.add_credits(user_id, 200, CreditSource.TOP_UP)
        await service.deduct_credits(
            user_id=user_id,
            amount=10,
            reason=DeductionReason.TRANSCRIPTION,
            idempotency_key=f"evt-hi-{new_id('k')}",
        )
    assert publisher.of_type(LowBalanceDetected) == []


# --------------------------------------------------------------------------- #
# BUG-10 — crossing the (config-driven) threshold emits LowBalanceDetected.
# --------------------------------------------------------------------------- #
async def test_deduction_crossing_threshold_emits_low_balance(session_maker, settings) -> None:
    user_id = await _seed_user(session_maker)
    publisher = FakePublisher()
    threshold = settings.billing_low_balance_threshold  # config-driven

    async with session_maker() as session:
        service = build_billing_service(session, event_publisher=publisher)
        await service.add_credits(user_id, threshold + 10, CreditSource.TOP_UP)
        await service.deduct_credits(
            user_id=user_id,
            amount=15,  # drops available to threshold-5 -> crosses
            reason=DeductionReason.TRANSCRIPTION,
            idempotency_key=f"evt-low-{new_id('k')}",
        )

    low = publisher.of_type(LowBalanceDetected)
    assert len(low) == 1, "crossing the low-balance threshold must emit LowBalanceDetected"
    assert low[0].user_id == user_id
    assert low[0].current_balance == threshold - 5
    assert low[0].threshold == threshold
    assert low[0].equivalent_minutes == pytest.approx(
        (threshold - 5) / settings.billing_transcription_cost_per_minute
    )


async def test_settlement_crossing_threshold_emits_low_balance(session_maker, settings) -> None:
    """Settlement (reserve->settle) that crosses the threshold also emits LowBalanceDetected."""
    user_id = await _seed_user(session_maker)
    publisher = FakePublisher()
    threshold = settings.billing_low_balance_threshold

    # Settle an actual that leaves available below the threshold (100 - 55 = 45 <= 50).
    reservation_id = f"resv-settle-{new_id('r')}"
    async with session_maker() as session:
        service = build_billing_service(session, event_publisher=publisher)
        await service.add_credits(user_id, 100, CreditSource.TOP_UP)
        await service.reserve(user_id, reservation_id=reservation_id, amount=60)
        await service.settle(reservation_id, actual_amount=55)

    low = publisher.of_type(LowBalanceDetected)
    assert low, "settlement crossing the threshold must emit LowBalanceDetected"
    assert low[-1].user_id == user_id
    assert low[-1].current_balance <= threshold


# --------------------------------------------------------------------------- #
# QueueEventPublisher — turns LowBalanceDetected into a queued notification.
# --------------------------------------------------------------------------- #
async def test_queue_event_publisher_enqueues_low_balance_notification() -> None:
    queue = FakeQueue()
    adapter = QueueEventPublisher(publisher=cast(QueuePublisher, queue))

    await adapter.publish(
        LowBalanceDetected(
            event_id="evt-1",
            user_id="bale:42",
            current_balance=45,
            threshold=50,
            equivalent_minutes=4.5,
        )
    )

    assert len(queue.messages) == 1, "LowBalanceDetected must enqueue one notification"
    msg = queue.messages[0]
    assert msg["type"] == "low_balance"
    assert msg["user_id"] == "bale:42"
    assert msg["current_balance"] == 45
    assert msg["threshold"] == 50
    assert msg["minutes_remaining"] == 4.5


async def test_queue_event_publisher_ignores_non_low_balance_events() -> None:
    """CreditAdded/CreditDeducted must not produce a queued notification."""
    queue = FakeQueue()
    adapter = QueueEventPublisher(publisher=cast(QueuePublisher, queue))

    await adapter.publish(CreditAdded(event_id="e", user_id="u", amount=10))
    await adapter.publish(CreditDeducted(event_id="e", user_id="u", amount=5))

    assert queue.messages == []


# --------------------------------------------------------------------------- #
# notification_worker — delivers to the user's chat via the injected NotifierPort.
# --------------------------------------------------------------------------- #
async def test_worker_delivers_low_balance_to_user_chat() -> None:
    notifier = FakeNotifier()
    result = await handle_notification_message(
        {
            "type": "low_balance",
            "user_id": "bale:99",
            "current_balance": 30,
            "threshold": 50,
            "minutes_remaining": 3.0,
        },
        notifier=notifier,
        config=billing_config(),
        identity=billing_identity(),
    )

    assert result["status"] == "success"
    assert len(notifier.sent) == 1, "worker must deliver exactly one message"
    sent = notifier.sent[0]
    assert sent["chat_id"] == "bale:99", "must deliver to the user's chat id"
    assert "30" in sent["text"], "message must reference the current balance"
    assert "3.0" in sent["text"], "message must reference remaining minutes"


async def test_worker_respects_cooldown() -> None:
    notifier = FakeNotifier()
    payload = {
        "type": "low_balance",
        "user_id": "bale:cooldown",
        "current_balance": 10,
        "threshold": 50,
        "minutes_remaining": 1.0,
    }
    first = await handle_notification_message(
        payload, notifier=notifier, config=billing_config(), identity=billing_identity()
    )
    second = await handle_notification_message(
        payload, notifier=notifier, config=billing_config(), identity=billing_identity()
    )

    assert first["status"] == "success"
    assert second["status"] == "skipped"
    assert len(notifier.sent) == 1, "cooldown must suppress the duplicate delivery"


async def test_bale_notifier_adapter_delivers_via_transport() -> None:
    """BaleNotifierAdapter forwards to the Bale transport without billing importing it."""
    bale = FakeBaleAdapter()
    notifier = BaleNotifierAdapter(adapter=cast(BasePlatformAdapterService, bale))

    await notifier.send_message(chat_id="bale:7", text="hello")

    assert bale.delivery.calls == [{"chat_id": "bale:7", "text": "hello", "markup": None}]


# --------------------------------------------------------------------------- #
# Full chain: deduction -> event -> queued notification -> delivery.
# --------------------------------------------------------------------------- #
async def test_low_balance_end_to_end_deduction_to_delivery(session_maker, settings) -> None:
    """Threshold-crossing deduction ultimately delivers a low-balance message.

    Wires the *real* production adapters (QueueEventPublisher + notification
    worker) around a fake queue transport and a fake NotifierPort — the only
    un-owned boundaries — and asserts the observable delivery side effect.
    """
    user_id = await _seed_user(session_maker)
    queue = FakeQueue()
    event_publisher = QueueEventPublisher(publisher=cast(QueuePublisher, queue))
    threshold = settings.billing_low_balance_threshold

    # 1) A deduction crossing the threshold enqueues a low-balance notification.
    async with session_maker() as session:
        service = build_billing_service(session, event_publisher=event_publisher)
        await service.add_credits(user_id, threshold + 5, CreditSource.TOP_UP)
        await service.deduct_credits(
            user_id=user_id,
            amount=10,
            reason=DeductionReason.TRANSCRIPTION,
            idempotency_key=f"e2e-{new_id('k')}",
        )

    assert len(queue.messages) == 1, "one low-balance notification must be queued"
    queued = queue.messages[0]
    assert queued["type"] == "low_balance"
    assert queued["user_id"] == user_id

    # 2) The notification worker consumes it and delivers to the user's chat.
    notifier = FakeNotifier()
    result = await handle_notification_message(
        queued, notifier=notifier, config=billing_config(), identity=billing_identity()
    )

    assert result["status"] == "success"
    assert len(notifier.sent) == 1
    assert notifier.sent[0]["chat_id"] == user_id
    assert str(queued["current_balance"]) in notifier.sent[0]["text"]
