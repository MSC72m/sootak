from dataclasses import dataclass
from datetime import datetime
from typing import Literal


TranscriptionStatus = Literal[
    "uploading",
    "queued",
    "processing",
    "partial_available",
    "completed",
    "failed",
    "canceled",
]


@dataclass(slots=True)
class Transcription:
    id: str
    user_id: str
    source_channel: str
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
    completed_at: datetime | None
