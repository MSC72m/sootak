import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
import hashlib
import json
import logging
import time

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from sootak.common.config import get_settings
from sootak.modules.transcription.infrastructure.models import OperationalMetricModel
from sootak.platform.db.session import SessionFactory


logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _MetricAggregate:
    tags: dict[str, str]
    sample_count: int = 0
    sum_value: float = 0.0
    min_value: float | None = None
    max_value: float | None = None

    def add(self, value: float) -> None:
        numeric = float(value)
        self.sample_count += 1
        self.sum_value += numeric
        self.min_value = numeric if self.min_value is None else min(self.min_value, numeric)
        self.max_value = numeric if self.max_value is None else max(self.max_value, numeric)


class DbMetricsStore:
    def __init__(self) -> None:
        self._settings = get_settings()
        self._enabled = self._settings.metrics_db_enabled
        self._flush_interval_sec = max(1, self._settings.metrics_flush_interval_sec)
        self._queue_maxsize = max(100, self._settings.metrics_queue_maxsize)

        self._queue: asyncio.Queue[tuple[str, float, dict[str, str]]] = asyncio.Queue(
            maxsize=self._queue_maxsize
        )
        self._started = False
        self._start_lock = asyncio.Lock()
        self._shutdown_event = asyncio.Event()
        self._worker_task: asyncio.Task[None] | None = None
        self._last_queue_full_log = 0.0

    async def start(self) -> None:
        if not self._enabled:
            return
        if self._started:
            return
        async with self._start_lock:
            if self._started:
                return
            self._shutdown_event.clear()
            self._worker_task = asyncio.create_task(self._run(), name="db-metrics-flusher")
            self._started = True

    async def shutdown(self) -> None:
        if not self._started:
            return
        self._shutdown_event.set()
        if self._worker_task is not None:
            await self._worker_task
        self._worker_task = None
        self._started = False

    async def record(
        self,
        *,
        metric_name: str,
        value: float,
        tags: dict[str, str] | None = None,
    ) -> None:
        if not self._enabled:
            return
        await self.start()

        normalized_tags = dict(sorted((tags or {}).items()))
        item = (metric_name, float(value), normalized_tags)
        try:
            self._queue.put_nowait(item)
        except asyncio.QueueFull:
            now = time.monotonic()
            if now - self._last_queue_full_log > 60.0:  # log at most once per minute
                logger.warning(
                    "metrics queue is full; dropping sample",
                    extra={"metric_name": metric_name},
                )
                self._last_queue_full_log = now

    async def list_recent(self, *, metric_name: str | None = None, limit: int = 200) -> list[dict[str, object]]:
        safe_limit = max(1, min(limit, 1000))
        async with SessionFactory() as session:
            stmt = select(OperationalMetricModel).order_by(OperationalMetricModel.bucket_start.desc())
            if metric_name:
                stmt = stmt.where(OperationalMetricModel.metric_name == metric_name)
            rows = (await session.execute(stmt.limit(safe_limit))).scalars().all()

        result: list[dict[str, object]] = []
        for row in rows:
            avg = float(row.sum_value) / max(1, int(row.sample_count))
            result.append(
                {
                    "metric_name": row.metric_name,
                    "bucket_start": row.bucket_start.isoformat(),
                    "tags": row.tags,
                    "sample_count": int(row.sample_count),
                    "sum_value": float(row.sum_value),
                    "avg_value": avg,
                    "min_value": float(row.min_value) if row.min_value is not None else None,
                    "max_value": float(row.max_value) if row.max_value is not None else None,
                }
            )
        return result

    async def _run(self) -> None:
        while not self._shutdown_event.is_set():
            try:
                await asyncio.wait_for(self._shutdown_event.wait(), timeout=self._flush_interval_sec)
            except TimeoutError:
                pass
            await self._flush_once()
        await self._flush_once()

    async def _flush_once(self) -> None:
        drained: list[tuple[str, float, dict[str, str]]] = []
        while True:
            try:
                drained.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break

        if not drained:
            return

        bucket_start = datetime.now(UTC).replace(second=0, microsecond=0)
        aggregates: dict[tuple[str, str], _MetricAggregate] = {}

        for metric_name, value, tags in drained:
            tags_json = json.dumps(tags, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            tags_hash = hashlib.sha256(tags_json.encode("ascii")).hexdigest()
            key = (metric_name, tags_hash)
            aggregate = aggregates.get(key)
            if aggregate is None:
                aggregate = _MetricAggregate(tags=tags)
                aggregates[key] = aggregate
            aggregate.add(value)

        async with SessionFactory() as session:
            for (metric_name, tags_hash), aggregate in aggregates.items():
                stmt = insert(OperationalMetricModel).values(
                    metric_name=metric_name,
                    bucket_start=bucket_start,
                    tags_hash=tags_hash,
                    tags=aggregate.tags,
                    sample_count=aggregate.sample_count,
                    sum_value=aggregate.sum_value,
                    min_value=aggregate.min_value,
                    max_value=aggregate.max_value,
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=[
                        OperationalMetricModel.metric_name,
                        OperationalMetricModel.bucket_start,
                        OperationalMetricModel.tags_hash,
                    ],
                    set_={
                        "tags": stmt.excluded.tags,
                        "sample_count": OperationalMetricModel.sample_count + aggregate.sample_count,
                        "sum_value": OperationalMetricModel.sum_value + aggregate.sum_value,
                        "min_value": func.least(
                            func.coalesce(
                                OperationalMetricModel.min_value,
                                stmt.excluded.min_value,
                            ),
                            stmt.excluded.min_value,
                        ),
                        "max_value": func.greatest(
                            func.coalesce(
                                OperationalMetricModel.max_value,
                                stmt.excluded.max_value,
                            ),
                            stmt.excluded.max_value,
                        ),
                    },
                )
                await session.execute(stmt)

            await session.commit()


@lru_cache(maxsize=1)
def get_metrics_store() -> DbMetricsStore:
    return DbMetricsStore()
