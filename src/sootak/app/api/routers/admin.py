from typing import Annotated

from fastapi import APIRouter, Body, Depends, status

from sootak.app.api.dependencies import get_asr_limit_provider, get_db_metrics_store
from sootak.app.api.schemas_admin import (
    AsrLimitResponse,
    DeleteAsrLimitResponse,
    MetricRowResponse,
    MetricsListResponse,
    UpsertAsrLimitRequest,
)
from sootak.common.config import get_settings
from sootak.platform.asr.call_limiter import AsrLimitConfigProvider
from sootak.platform.metrics.store import DbMetricsStore


router = APIRouter(prefix="/internal/admin", tags=["admin"])
settings = get_settings()

def _coerce_metric_count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | str):
        return 0
    return int(value)


def _coerce_metric_float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return 0.0
    return float(value)


@router.put("/asr-limits", response_model=AsrLimitResponse, status_code=status.HTTP_200_OK)
async def upsert_asr_limit(
    body: Annotated[UpsertAsrLimitRequest, Body(...)],
    provider: Annotated[AsrLimitConfigProvider, Depends(get_asr_limit_provider)],
) -> AsrLimitResponse:
    await provider.upsert_limits(
        provider=body.provider,
        requests_per_minute=body.requests_per_minute,
        tokens_per_minute=body.tokens_per_minute,
        burst_requests=body.burst_requests,
        is_enabled=body.is_enabled,
    )
    updated = await provider.get_effective_limits(provider=body.provider)
    return AsrLimitResponse(
        provider=updated.provider,
        requests_per_minute=updated.requests_per_minute,
        tokens_per_minute=updated.tokens_per_minute,
        burst_requests=updated.burst_requests,
        is_enabled=updated.is_enabled,
    )


@router.get("/asr-limits/{provider_name}", response_model=AsrLimitResponse, status_code=status.HTTP_200_OK)
async def get_asr_limit(
    provider_name: str,
    provider: Annotated[AsrLimitConfigProvider, Depends(get_asr_limit_provider)],
) -> AsrLimitResponse:
    current = await provider.get_effective_limits(provider=(provider_name or settings.asr_provider))
    return AsrLimitResponse(
        provider=current.provider,
        requests_per_minute=current.requests_per_minute,
        tokens_per_minute=current.tokens_per_minute,
        burst_requests=current.burst_requests,
        is_enabled=current.is_enabled,
    )


@router.delete(
    "/asr-limits/{provider_name}",
    response_model=DeleteAsrLimitResponse,
    status_code=status.HTTP_200_OK,
)
async def delete_asr_limit(
    provider_name: str,
    provider: Annotated[AsrLimitConfigProvider, Depends(get_asr_limit_provider)],
) -> DeleteAsrLimitResponse:
    await provider.delete_limits(provider=provider_name)
    return DeleteAsrLimitResponse(provider=provider_name, deleted=True)


@router.get("/metrics", response_model=MetricsListResponse, status_code=status.HTTP_200_OK)
async def list_metrics(
    metrics_store: Annotated[DbMetricsStore, Depends(get_db_metrics_store)],
    metric_name: str | None = None,
    limit: int = 200,
) -> MetricsListResponse:
    rows = await metrics_store.list_recent(metric_name=metric_name, limit=limit)
    return MetricsListResponse(
        items=[
            MetricRowResponse(
                metric_name=str(row["metric_name"]),
                bucket_start=str(row["bucket_start"]),
                tags=dict(row["tags"]) if isinstance(row["tags"], dict) else {},
                sample_count=_coerce_metric_count(row["sample_count"]),
                sum_value=_coerce_metric_float(row["sum_value"]),
                avg_value=_coerce_metric_float(row["avg_value"]),
                min_value=(_coerce_metric_float(row["min_value"]) if row["min_value"] is not None else None),
                max_value=(_coerce_metric_float(row["max_value"]) if row["max_value"] is not None else None),
            )
            for row in rows
        ]
    )
