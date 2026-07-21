from pydantic import BaseModel, ConfigDict, Field


class UpsertAsrLimitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = Field(min_length=1, max_length=64)
    requests_per_minute: int = Field(ge=1)
    tokens_per_minute: int = Field(ge=1)
    burst_requests: int = Field(ge=1)
    is_enabled: bool = True


class AsrLimitResponse(BaseModel):
    provider: str
    requests_per_minute: int
    tokens_per_minute: int
    burst_requests: int
    is_enabled: bool


class DeleteAsrLimitResponse(BaseModel):
    provider: str
    deleted: bool


class MetricRowResponse(BaseModel):
    metric_name: str
    bucket_start: str
    tags: dict[str, object]
    sample_count: int
    sum_value: float
    avg_value: float
    min_value: float | None
    max_value: float | None


class MetricsListResponse(BaseModel):
    items: list[MetricRowResponse]


class UsageCostRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    idempotency_key: str
    user_id: str
    feature_type: str
    provider: str
    model: str
    reference_id: str | None = None
    audio_duration_sec: float | None = None
    asr_request_count: int | None = None
    asr_retry_count: int | None = None
    asr_latency_ms: float | None = None
    estimated_tokens: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    storage_bytes: int | None = None
    storage_retention_days: float | None = None
    egress_bytes: int | None = None
    provider_cost: float | None = None
    provider_currency: str | None = None
    cost_toman: float | None = None
    fx_rate: float | None = None
    credits_charged: int | None = None
    payment_amount_toman: int | None = None
    payment_gateway_fee_toman: int | None = None
    credits_purchased: int | None = None
    worker_cpu_sec: float | None = None
    queue_wait_sec: float | None = None
    created_at: str | None = None


class UsageCostListResponse(BaseModel):
    items: list[UsageCostRecordResponse]
    total_count: int | None = None


class CostAggregationResponse(BaseModel):
    feature_type: str
    record_count: int
    total_cost_toman: float
    total_credits_charged: int
    total_audio_sec: float
    total_input_tokens: int
    total_output_tokens: int


class CostAggregationListResponse(BaseModel):
    items: list[CostAggregationResponse]


class UpsertFxRateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency_code: str = Field(min_length=3, max_length=3)
    rate_to_irr: float = Field(gt=0)
    source: str = "manual"


class FxRateResponse(BaseModel):
    currency_code: str
    rate_to_irr: float
    source: str | None = None
    updated_at: str | None = None


class FxRateListResponse(BaseModel):
    items: list[FxRateResponse]
