from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorEnvelope(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    error: ErrorBody
    trace_id: str


def utcnow() -> datetime:
    return datetime.now(tz=UTC)
