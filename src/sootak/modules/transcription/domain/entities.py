from dataclasses import dataclass
from datetime import datetime

from sootak.modules.transcription.domain.enums import SourceChannel, TranscriptionStatus
from sootak.modules.transcription.domain.failures import FailureCause


@dataclass(slots=True)
class Transcription:
    id: str
    user_id: str
    source_channel: SourceChannel
    status: TranscriptionStatus
    audio_object_key: str
    progress_percentage: int
    chunk_total: int
    chunk_done: int
    chunk_failed: int
    assembled_until_chunk: int
    partial_revision: int
    partial_text: str
    raw_complete_text: str | None
    created_at: datetime
    updated_at: datetime
    canceled_at: datetime | None
    completed_at: datetime | None
    title: str | None = None
    cleaned_complete_text: str | None = None
    cleanup_status: str | None = None
    cleanup_metadata: str | None = None
    failure_cause: FailureCause | None = None
    failure_message: str | None = None
