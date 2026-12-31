from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query, status

from sootak.app.api.dependencies import (
    get_asr_limit_provider,
    get_db_metrics_store,
    get_db_session,
    require_internal_admin,
)
from sootak.app.api.schemas_admin import (
    AsrLimitResponse,
    CostAggregationListResponse,
    CostAggregationResponse,
    DeleteAsrLimitResponse,
    FxRateListResponse,
    FxRateResponse,
    MetricRowResponse,
    MetricsListResponse,
    UpsertAsrLimitRequest,
    UpsertFxRateRequest,
    UsageCostListResponse,
    UsageCostRecordResponse,
)
from sootak.common.config import get_settings
from sootak.platform.asr.call_limiter import AsrLimitConfigProvider
from sootak.platform.db.session import AsyncSession
from sootak.platform.metrics.store import DbMetricsStore


router = APIRouter(
    prefix="/internal/admin",
    tags=["admin"],
    dependencies=[Depends(require_internal_admin)],
)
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


@router.get("/usage-cost", response_model=UsageCostListResponse, status_code=status.HTTP_200_OK)
async def list_usage_cost(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user_id: str | None = None,
    feature_type: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> UsageCostListResponse:
    from sootak.modules.billing.infrastructure.repositories import UsageCostRepository
    from sootak.platform.container.billing_adapters import billing_id_generator

    repo = UsageCostRepository(session, id_generator=billing_id_generator())
    if user_id:
        records = await repo.get_by_user(user_id=user_id, feature_type=feature_type, limit=limit, offset=offset)
    else:
        records = []
    return UsageCostListResponse(
        items=[UsageCostRecordResponse(**r) for r in records],
        total_count=len(records),
    )


@router.get("/usage-cost/aggregate", response_model=CostAggregationListResponse, status_code=status.HTTP_200_OK)
async def aggregate_usage_cost(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    start_date: str | None = Query(None, description="ISO datetime start"),
    end_date: str | None = Query(None, description="ISO datetime end"),
) -> CostAggregationListResponse:
    from datetime import datetime

    from sootak.modules.billing.infrastructure.repositories import UsageCostRepository
    from sootak.platform.container.billing_adapters import billing_id_generator

    start = datetime.fromisoformat(start_date) if start_date else None
    end = datetime.fromisoformat(end_date) if end_date else None

    repo = UsageCostRepository(session, id_generator=billing_id_generator())
    aggregates = await repo.aggregate_cost_by_feature(start_date=start, end_date=end)
    return CostAggregationListResponse(
        items=[
            CostAggregationResponse(
                feature_type=str(row["feature_type"]),
                record_count=int(row["record_count"]),
                total_cost_toman=float(row["total_cost_toman"]),
                total_credits_charged=int(row["total_credits_charged"]),
                total_audio_sec=float(row["total_audio_sec"]),
                total_input_tokens=int(row["total_input_tokens"]),
                total_output_tokens=int(row["total_output_tokens"]),
            )
            for row in aggregates
        ]
    )


@router.get("/fx-rates", response_model=FxRateListResponse, status_code=status.HTTP_200_OK)
async def list_fx_rates(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FxRateListResponse:
    from sootak.modules.billing.infrastructure.repositories import FxRateRepository

    repo = FxRateRepository(session)
    rates = await repo.get_all_rates()
    return FxRateListResponse(
        items=[
            FxRateResponse(currency_code=code, rate_to_irr=rate, source="db")
            for code, rate in rates.items()
        ]
    )


@router.put("/fx-rates", response_model=FxRateResponse, status_code=status.HTTP_200_OK)
async def upsert_fx_rate(
    body: Annotated[UpsertFxRateRequest, Body(...)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FxRateResponse:
    from sootak.modules.billing.infrastructure.repositories import FxRateRepository

    repo = FxRateRepository(session)
    await repo.set_rate(body.currency_code, body.rate_to_irr, body.source)
    return FxRateResponse(
        currency_code=body.currency_code,
        rate_to_irr=body.rate_to_irr,
        source=body.source,
    )
