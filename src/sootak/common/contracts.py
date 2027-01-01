from datetime import datetime
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from sootak.common.clock import SystemClock


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorEnvelope(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    error: ErrorBody
    trace_id: str


def parse_json_object(raw: str | None) -> dict[str, Any]:
    """Parse a JSON string that should hold an object; ``{}`` on any failure."""
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


_SYSTEM_CLOCK = SystemClock()


def utcnow() -> datetime:
    """Current UTC time via the shared SystemClock (single implementation)."""
    return _SYSTEM_CLOCK.now()
