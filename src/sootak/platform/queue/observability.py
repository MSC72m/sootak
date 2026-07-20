"""Queue retry + dead-letter observability (Req 11.2).

The audit (E1/E2) found that the billing/payment (and transcription) queues had
**no retry policy and no dead-letter observability**: a transient failure either
lost the message or redelivered it forever, and the only queue metric was
``queue_lag_ms``. The ``task_retry_prepare_max`` / ``task_retry_chunk_max`` /
``billing_worker_retry_max`` config knobs were dead — referenced nowhere.

This module provides the missing pieces, wired onto the shared broker in
``broker.py``:

* :class:`QueueObservabilityMiddleware` — records processed / failed / retried /
  dead-lettered counters (per queue + task) and, when retries are exhausted,
  **explicitly publishes the poison message to the broker's dead-letter queue**
  so it is retained for inspection instead of being silently acked and lost.
* Retry itself is handled by taskiq's ``SimpleRetryMiddleware`` reading the
  ``retry_on_error`` / ``max_retries`` labels this codebase now sets on tasks.

The in-process :data:`QUEUE_METRICS` registry gives deterministic, dependency-free
counters for behavior tests; the middleware also best-effort forwards each event
to the DB-backed metrics store so the same signals are observable in production.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import TYPE_CHECKING, Any

from taskiq.abc.middleware import TaskiqMiddleware


if TYPE_CHECKING:
    from taskiq.message import TaskiqMessage
    from taskiq.result import TaskiqResult

    from sootak.platform.metrics.store import DbMetricsStore


logger = logging.getLogger(__name__)

# Metric name emitted for queue processing outcomes. Kept as a module constant
# so dashboards/tests reference one source of truth.
METRIC_QUEUE_TASK = "queue_task"

# Default dead-letter queue declared by ``taskiq_aio_pika`` (see AioPikaBroker
# ``dead_letter_queue`` default). Every task queue is declared with
# ``x-dead-letter-routing-key`` pointing here, so publishing to it via the
# default exchange lands the poison message in the same DLQ.
DEFAULT_DEAD_LETTER_QUEUE = "taskiq.dead_letter"


def _label_is_truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return bool(value)


class QueueMetricsRegistry:
    """Thread-safe in-process counters for queue processing outcomes.

    Events: ``processed`` | ``failed`` | ``retried`` | ``dead_lettered``.
    Counters are keyed by ``(event, queue, task_name)``. This is intentionally
    simple and synchronous so tests can assert observable outcomes without a
    database or a running broker.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[tuple[str, str, str], int] = {}

    def record(self, *, event: str, queue: str, task_name: str) -> None:
        with self._lock:
            key = (event, queue, task_name)
            self._counts[key] = self._counts.get(key, 0) + 1

    def get(
        self, event: str, *, queue: str | None = None, task_name: str | None = None
    ) -> int:
        """Sum counters for ``event`` optionally filtered by queue/task."""
        with self._lock:
            return sum(
                count
                for (ev, q, t), count in self._counts.items()
                if ev == event
                and (queue is None or q == queue)
                and (task_name is None or t == task_name)
            )

    def snapshot(self) -> dict[tuple[str, str, str], int]:
        with self._lock:
            return dict(self._counts)

    def reset(self) -> None:
        with self._lock:
            self._counts.clear()


# Process-wide registry shared by the middleware and readable by tests.
QUEUE_METRICS = QueueMetricsRegistry()


class QueueObservabilityMiddleware(TaskiqMiddleware):
    """Records queue outcomes and dead-letters poison messages.

    A ``taskiq`` middleware: added to the broker via ``add_middlewares`` (which
    calls ``set_broker``). It counts processed/failed/retried/dead-lettered
    outcomes and, once retries are exhausted, publishes the poison message to the
    broker's dead-letter queue so it is retained instead of silently acked/lost.
    """

    def __init__(
        self,
        *,
        registry: QueueMetricsRegistry = QUEUE_METRICS,
        metrics_store: DbMetricsStore | None = None,
        dead_letter_queue: str = DEFAULT_DEAD_LETTER_QUEUE,
        default_retry_count: int = 0,
    ) -> None:
        super().__init__()
        self._registry = registry
        self._metrics_store = metrics_store
        self._dead_letter_queue = dead_letter_queue
        self._default_retry_count = default_retry_count

    # -- taskiq middleware protocol ---------------------------------------- #
    @staticmethod
    def _queue_name(message: TaskiqMessage) -> str:
        return str(message.labels.get("queue_name") or message.task_name)

    async def post_execute(
        self, message: TaskiqMessage, result: TaskiqResult[Any]
    ) -> None:
        if getattr(result, "is_err", False):
            # Failures are counted in ``on_error`` where the retry decision lives.
            return
        await self._emit(event="processed", message=message)

    async def on_error(
        self,
        message: TaskiqMessage,
        result: TaskiqResult[Any],
        exception: BaseException,
    ) -> None:
        await self._emit(event="failed", message=message)

        retry_on_error = _label_is_truthy(message.labels.get("retry_on_error"))
        previous_retries = int(message.labels.get("_retries", 0))
        max_retries = int(message.labels.get("max_retries", self._default_retry_count))
        will_retry = retry_on_error and (previous_retries + 1) < max_retries

        if will_retry:
            await self._emit(event="retried", message=message)
            return

        # Retries exhausted (or retry disabled): this is a poison message.
        await self._emit(event="dead_lettered", message=message)
        await self._dead_letter(message, exception)

    # -- internals --------------------------------------------------------- #
    async def _emit(self, *, event: str, message: TaskiqMessage) -> None:
        queue = self._queue_name(message)
        task_name = message.task_name
        self._registry.record(event=event, queue=queue, task_name=task_name)
        if self._metrics_store is not None:
            try:
                await self._metrics_store.record(
                    metric_name=METRIC_QUEUE_TASK,
                    value=1.0,
                    tags={"queue": queue, "task": task_name, "event": event},
                )
            except Exception:  # pragma: no cover - metrics must never break the queue
                logger.debug("failed to record queue metric", exc_info=True)

    async def _dead_letter(
        self, message: TaskiqMessage, exception: BaseException
    ) -> None:
        """Publish the poison message to the broker's dead-letter queue.

        taskiq acks messages even after a failed execution, so without this the
        exhausted message would be silently dropped. Publishing it to the
        dead-letter queue retains it for inspection/replay. Best-effort: a broker
        without an open write channel (e.g. a bare unit test) is a no-op.
        """
        write_channel = getattr(self.broker, "write_channel", None)
        if write_channel is None:
            logger.warning(
                "no broker write channel; cannot dead-letter poison message",
                extra={"task_name": message.task_name},
            )
            return

        payload = json.dumps(
            {
                "task_id": message.task_id,
                "task_name": message.task_name,
                "queue": self._queue_name(message),
                "labels": message.labels,
                "args": message.args,
                "kwargs": message.kwargs,
                "error": repr(exception),
            },
            default=str,
        ).encode("utf-8")

        try:
            from aio_pika import DeliveryMode, Message

            await write_channel.default_exchange.publish(
                Message(
                    body=payload,
                    headers={
                        "x-death-reason": "max-retries-exhausted",
                        "task_name": message.task_name,
                        "queue": self._queue_name(message),
                    },
                    delivery_mode=DeliveryMode.PERSISTENT,
                    content_type="application/json",
                ),
                routing_key=self._dead_letter_queue,
            )
            logger.warning(
                "dead-lettered poison message",
                extra={
                    "task_name": message.task_name,
                    "queue": self._queue_name(message),
                    "dead_letter_queue": self._dead_letter_queue,
                },
            )
        except Exception:  # pragma: no cover - DLQ publish must never re-raise
            logger.exception("failed to publish poison message to dead-letter queue")
