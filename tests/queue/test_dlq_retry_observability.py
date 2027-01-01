"""Retry + dead-letter observability tests (Req 11.2 / audit E1/E2).

Behavior asserted:
* a transient failure with retries remaining is counted as a retry (not lost);
* a poison message with retries exhausted is counted as dead-lettered AND the
  message is published to the dead-letter queue;
* against a REAL RabbitMQ (Docker harness) a poisoned billing/payment message
  lands in the broker's dead-letter queue with a recorded metric.
"""

import json
from typing import Any, cast

import pytest
from taskiq.message import TaskiqMessage
from taskiq.result.result import TaskiqResult

from sootak.platform.queue.observability import (
    DEFAULT_DEAD_LETTER_QUEUE,
    QueueMetricsRegistry,
    QueueObservabilityMiddleware,
)


pytestmark = pytest.mark.integration

BILLING_QUEUE = "q.billing.notifications"
BILLING_TASK = "billing.notification.v1"


def _message(**labels) -> TaskiqMessage:
    return TaskiqMessage(
        task_id="task-1",
        task_name=BILLING_TASK,
        labels={"queue_name": BILLING_QUEUE, **labels},
        labels_types=None,
        args=[],
        kwargs={},
    )


def _err_result() -> TaskiqResult:
    return TaskiqResult(
        is_err=True,
        return_value=None,
        execution_time=0.0,
        error=RuntimeError("boom"),
        log=None,
        labels={},
    )


def _ok_result() -> TaskiqResult:
    return TaskiqResult(
        is_err=False, return_value=None, execution_time=0.0, error=None, log=None, labels={}
    )


class _FakeExchange:
    def __init__(self) -> None:
        self.published: list[tuple[str, object]] = []

    async def publish(self, message, routing_key: str) -> None:
        self.published.append((routing_key, message))


class _FakeChannel:
    def __init__(self) -> None:
        self.default_exchange = _FakeExchange()


class _FakeBroker:
    def __init__(self) -> None:
        self.write_channel = _FakeChannel()


def _middleware(broker=None) -> tuple[QueueObservabilityMiddleware, QueueMetricsRegistry]:
    registry = QueueMetricsRegistry()
    mw = QueueObservabilityMiddleware(registry=registry)
    if broker is not None:
        mw.set_broker(broker)
    return mw, registry


async def test_retry_counted_when_retries_remaining() -> None:
    mw, registry = _middleware(_FakeBroker())
    msg = _message(retry_on_error="true", max_retries="3", _retries="0")

    await mw.on_error(msg, _err_result(), RuntimeError("boom"))

    assert registry.get("failed", queue=BILLING_QUEUE) == 1
    assert registry.get("retried", queue=BILLING_QUEUE) == 1
    assert registry.get("dead_lettered", queue=BILLING_QUEUE) == 0


async def test_poison_message_dead_lettered_when_retries_exhausted() -> None:
    broker = _FakeBroker()
    mw, registry = _middleware(broker)
    # attempt 3 of max 3 → exhausted.
    msg = _message(retry_on_error="true", max_retries="3", _retries="2")

    await mw.on_error(msg, _err_result(), RuntimeError("boom"))

    assert registry.get("dead_lettered", queue=BILLING_QUEUE) == 1
    assert registry.get("retried", queue=BILLING_QUEUE) == 0

    published = broker.write_channel.default_exchange.published
    assert len(published) == 1
    routing_key, message = published[0]
    assert routing_key == DEFAULT_DEAD_LETTER_QUEUE
    body = json.loads(cast(Any, message).body)
    assert body["task_name"] == BILLING_TASK
    assert body["queue"] == BILLING_QUEUE


async def test_dead_lettered_immediately_when_retry_disabled() -> None:
    broker = _FakeBroker()
    mw, registry = _middleware(broker)
    msg = _message()  # no retry_on_error label

    await mw.on_error(msg, _err_result(), RuntimeError("boom"))

    assert registry.get("dead_lettered", queue=BILLING_QUEUE) == 1
    assert len(broker.write_channel.default_exchange.published) == 1


async def test_processed_metric_recorded_on_success() -> None:
    mw, registry = _middleware(_FakeBroker())
    await mw.post_execute(_message(), _ok_result())
    assert registry.get("processed", queue=BILLING_QUEUE) == 1


async def test_poisoned_payment_message_lands_in_dlq_with_metric_real_broker(
    rabbitmq,
) -> None:
    """Real RabbitMQ: an exhausted poison message is retained in the DLQ + metered."""
    import pika
    from taskiq_aio_pika import AioPikaBroker

    registry = QueueMetricsRegistry()
    mw = QueueObservabilityMiddleware(registry=registry)

    broker = AioPikaBroker(rabbitmq.url)
    broker.add_middlewares(mw)  # sets broker on the middleware
    await broker.startup()
    try:
        msg = _message(retry_on_error="true", max_retries="2", _retries="1")
        await mw.on_error(msg, _err_result(), RuntimeError("poison"))

        # Metric recorded.
        assert registry.get("dead_lettered", queue=BILLING_QUEUE) == 1

        # Message physically retained in the broker's dead-letter queue.
        params = rabbitmq.connection_params()
        connection = pika.BlockingConnection(params)
        try:
            channel = connection.channel()
            method, _properties, body = channel.basic_get(
                queue=DEFAULT_DEAD_LETTER_QUEUE, auto_ack=True
            )
            assert method is not None, "no message found in dead-letter queue"
            assert body is not None
            payload = json.loads(body)
            assert payload["task_name"] == BILLING_TASK
            assert payload["error"].startswith("RuntimeError")
        finally:
            connection.close()
    finally:
        await broker.shutdown()
