"""Prometheus scrape endpoint.

Combines in-process HTTP/process series with DB-derived gauges (queue lag
from the operational metrics store, transcription counts by status), so
worker-side signals persisted by the taskiq workers are visible without
requiring workers to expose HTTP listeners. If ``PROMETHEUS_TOKEN`` is
configured, scrapes must send it as ``X-Prometheus-Token``.
"""

from __future__ import annotations

import logging
import resource
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Header, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.dependencies import get_db_metrics_store, get_db_session
from sootak.common.config import (  # noqa: TC001 - FastAPI DI resolves annotations at runtime
    Settings,
    get_settings,
)
from sootak.modules.metrics.prometheus import (
    PROCESS_CPU,
    PROCESS_MEMORY,
    PROCESS_UPTIME,
    REGISTRY,
)
from sootak.modules.transcription.infrastructure.models import TranscriptionModel
from sootak.platform.metrics.store import (
    DbMetricsStore,  # noqa: TC001 - FastAPI DI resolves annotations at runtime
)


logger = logging.getLogger(__name__)
router = APIRouter(tags=["metrics"])

_STARTED_AT = time.monotonic()
_LAST_CPU_SECONDS = 0.0


def _configured_queue_names(settings: object) -> list[str]:
    names: list[str] = []
    for attr in (
        "queue_name_prepare",
        "queue_name_chunk",
        "queue_name_cleanup",
        "queue_name_adapter_bale_orchestrate",
        "queue_name_adapter_bale_delivery",
        "queue_name_adapter_bale_media_ingest",
        "queue_name_adapter_telegram_orchestrate",
        "queue_name_adapter_telegram_delivery",
        "queue_name_adapter_telegram_media_ingest",
        "queue_name_intelligence_run",
        "queue_name_billing_notifications",
        "queue_name_maintenance",
    ):
        value = getattr(settings, attr, None)
        if value:
            names.append(str(value))
    return names


def _tags_of(row: dict[str, object]) -> dict[str, str]:
    """Normalize a metrics-store row's tags (dict or JSON string) to str<->str."""
    tags = row.get("tags") or {}
    if isinstance(tags, str):
        import json as _json

        try:
            tags = _json.loads(tags)
        except ValueError:
            tags = {}
    if not isinstance(tags, dict):
        return {}
    return {str(k): str(v) for k, v in tags.items()}


def _latest_by_tagset(rows: list[dict[str, object]]) -> list[tuple[dict[str, str], dict[str, object]]]:
    """First row per distinct tagset (rows arrive newest-bucket first)."""
    seen: dict[tuple[tuple[str, str], ...], dict[str, object]] = {}
    for row in rows:
        tags = _tags_of(row)
        key = tuple(sorted(tags.items()))
        if key not in seen:
            seen[key] = row
    return [(dict(key), seen[key]) for key in seen]


def _as_float(value: object) -> float:
    return float(value) if isinstance(value, (int, float, str)) else 0.0


# DB-backed operational metrics surfaced as Prometheus gauges. ``avg`` kinds
# are per-minute averages (latencies); ``sum`` kinds are per-minute totals of
# the latest bucket (outcomes/alerts) — semantics documented in HELP text and
# matched by the Grafana dashboard/alert rules.
_DB_GAUGE_METRICS: tuple[tuple[str, str, str], ...] = (
    ("queue_task", "sum_value", "Queue task outcomes in the latest minute by event."),
    ("operational_alert_total", "sum_value", "Operational alerts in the latest minute."),
    ("worker_prepare_duration_ms", "avg_value", "Prepare worker duration (latest minute avg, ms)."),
    ("worker_chunk_duration_ms", "avg_value", "Chunk worker duration (latest minute avg, ms)."),
    ("transcription_cleanup_duration_ms", "avg_value", "Cleanup duration (latest minute avg, ms)."),
    ("asr_transcribe_latency_ms", "avg_value", "ASR transcribe latency (latest minute avg, ms)."),
    ("asr_limiter_wait_ms", "avg_value", "ASR limiter wait (latest minute avg, ms)."),
    ("asr_global_reserve", "sum_value", "ASR global budget reservations in the latest minute."),
    ("asr_transcribe_success", "sum_value", "Successful ASR transcriptions in the latest minute."),
    ("adapter_delivery_error_rate", "avg_value", "Adapter delivery error ratio (latest minute avg)."),
    ("time_to_first_text_ms", "avg_value", "Time to first transcript text (latest minute avg, ms)."),
    ("worker_chunk_cancel_audit", "sum_value", "Chunk cancel audits in the latest minute."),
)


async def _db_metric_lines(
    metrics_store: DbMetricsStore, metric_name: str, value_field: str, help_text: str
) -> list[str]:
    """Emit the latest per-tagset gauge series for one DB-backed metric."""
    try:
        rows = await metrics_store.list_recent(metric_name=metric_name, limit=200)
    except Exception as exc:  # metrics must never break scraping
        logger.warning("prometheus %s query failed: %s", metric_name, exc)
        return []
    series = [(tags, _as_float(row.get(value_field))) for tags, row in _latest_by_tagset(rows)]
    if not series:
        return []
    return _db_gauge_lines(metric_name, help_text, series)


def _db_gauge_lines(
    name: str, help: str, series: list[tuple[dict[str, str], float]]
) -> list[str]:
    lines = [f"# HELP {name} {help}", f"# TYPE {name} gauge"]
    for labels, value in sorted(series, key=lambda kv: sorted(kv[0].items())):
        rendered = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
        lines.append(f"{name}{{{rendered}}} {value:g}" if rendered else f"{name} {value:g}")
    return lines


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    metrics_store: Annotated[DbMetricsStore, Depends(get_db_metrics_store)],
    settings: Annotated[Settings, Depends(get_settings)],
    token: Annotated[str | None, Header(alias="X-Prometheus-Token")] = None,
) -> Response:
    if settings.prometheus_token and token != settings.prometheus_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid prometheus token"
        )

    # Refresh process series from the OS (cheap, scrape-rate only). CPU is a
    # cumulative OS counter, so convert it to a delta for our counter family.
    global _LAST_CPU_SECONDS
    PROCESS_UPTIME.set(time.monotonic() - _STARTED_AT)
    PROCESS_MEMORY.set(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024)
    now_cpu = time.process_time()
    PROCESS_CPU.inc(max(0.0, now_cpu - _LAST_CPU_SECONDS))
    _LAST_CPU_SECONDS = now_cpu

    extra: list[str] = []

    # Queue-lag gauges from the DB-backed operational metrics store.
    try:
        lag_rows = await metrics_store.list_recent(metric_name="queue_lag_ms", limit=500)
        latest_by_queue: dict[str, float] = {}
        for tags, row in _latest_by_tagset(lag_rows):
            queue = tags.get("queue", "")
            if queue and queue not in latest_by_queue:
                latest_by_queue[queue] = _as_float(row.get("avg_value")) / 1000.0
        lag_series: list[tuple[dict[str, str], float]] = [
            ({"queue": q}, v) for q, v in latest_by_queue.items()
        ]
        for name in _configured_queue_names(settings):
            if name not in latest_by_queue:
                lag_series.append(({"queue": name}, 0.0))
        extra.extend(
            _db_gauge_lines(
                "queue_lag_seconds",
                "Latest observed queue lag in seconds (from operational metrics).",
                lag_series,
            )
        )
    except Exception as exc:  # metrics must never break scraping
        logger.warning("prometheus queue-lag query failed: %s", exc)

    # Curated worker/ASR/billing operational metrics (latest-bucket gauges).
    for metric_name, value_field, help_text in _DB_GAUGE_METRICS:
        extra.extend(await _db_metric_lines(metrics_store, metric_name, value_field, help_text))

    # Transcription counts by status (business gauge).
    try:
        result = await session.execute(
            select(TranscriptionModel.status, func.count())
            .group_by(TranscriptionModel.status)
        )
        counts = [
            ({"status": str(getattr(status_value, "value", status_value))}, float(count))
            for status_value, count in result.all()
        ]
        extra.extend(
            _db_gauge_lines(
                "transcription_jobs",
                "Transcription jobs by stored status.",
                counts,
            )
        )
    except Exception as exc:
        logger.warning("prometheus job-count query failed: %s", exc)

    return Response(content=REGISTRY.render(extra), media_type="text/plain; version=0.0.4")
