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
