"""Transcription API contract schemas (owned by the transcription module).

Moved from ``sootak.app.api.schemas`` so the application layer no longer
depends on the transport layer; ``app.api.schemas`` re-exports these names
for existing transport/test imports.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from sootak.modules.transcription.domain.enums import TranscriptionStatus
from sootak.modules.transcription.domain.failures import FailureCause


class PollUrls(BaseModel):
    status_url: str
    partial_url: str
    result_url: str


class CreateTranscriptionResponse(BaseModel):
    transcription_id: str
    status: TranscriptionStatus
    created_at: datetime
    poll: PollUrls


class CreateTranscriptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    upload_id: str = Field(min_length=5, max_length=64)
    language_hint: str | None = None
    single_speaker_mode: bool = False


class TranscriptionProgress(BaseModel):
    progress_percentage: int
    chunk_total: int
    chunk_done: int
    chunk_failed: int
    percent: int


class GetTranscriptionResponse(BaseModel):
    transcription_id: str
    status: TranscriptionStatus
    progress: TranscriptionProgress
    updated_at: datetime
    failure_cause: FailureCause | None = None
    failure_message: str | None = None


class PartialResponse(BaseModel):
    transcription_id: str
    status: TranscriptionStatus
    revision: int
    assembled_until_chunk: int
    text: str
    updated_at: datetime


class PartialDeltaResponse(BaseModel):
    transcription_id: str
    status: TranscriptionStatus
    revision: int
    assembled_until_chunk: int
    delta_text: str
    full_text: str
    updated_at: datetime


class SegmentWord(BaseModel):
    text: str
    start_sec: float
    end_sec: float


class Segment(BaseModel):
    text: str
    start_sec: float
    end_sec: float
    words: list[SegmentWord] = []


class ResultResponse(BaseModel):
    transcription_id: str
    status: TranscriptionStatus
    output_type: Literal["raw_complete", "cleaned_complete"]
    text: str
    completed_at: datetime
    # Absolute-timeline segments (raw ASR only; None for cleaned output or
    # when the provider returned no segment timings).
    segments: list[Segment] | None = None
    # Detected language code when the provider reported one.
    language: str | None = None


class CancelTranscriptionResponse(BaseModel):
    transcription_id: str
    status: TranscriptionStatus
    canceled_at: datetime
