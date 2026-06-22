from dataclasses import dataclass
from datetime import datetime

from sootak.modules.intelligence.domain.enums import (
    IntelligenceOutputType,
    IntelligenceRunSource,
    IntelligenceRunStatus,
)


@dataclass(slots=True)
class PlatformChat:
    id: str
    platform: str
    platform_chat_id: str
    user_id: str
    created_at: datetime
    updated_at: datetime
    last_seen_at: datetime | None


@dataclass(slots=True)
class IntelligenceRun:
    id: str
    user_id: str
    transcription_id: str
    output_type: IntelligenceOutputType
    mode: str
    status: IntelligenceRunStatus
    source: IntelligenceRunSource
    chat_id: str | None
    idempotency_key: str | None
    error_code: str | None
    error_message: str | None
    credits_estimated: int
    credits_charged: int | None
    billing_event_id: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    billed_at: datetime | None


@dataclass(slots=True)
class IntelligenceOutput:
    id: str
    run_id: str
    user_id: str
    transcription_id: str
    output_type: IntelligenceOutputType
    mode: str
    text: str
    payload: dict[str, object]
    chat_id: str | None
    created_at: datetime
