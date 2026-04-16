from datetime import datetime
from typing import Literal

from pydantic import BaseModel


TranscriptionStatus = Literal[
    "uploading",
    "queued",
    "processing",
    "partial_available",
    "completed",
    "failed",
    "canceled",
]


class PollUrls(BaseModel):
    status_url: str
    partial_url: str
    result_url: str


class CreateTranscriptionResponse(BaseModel):
    transcription_id: str
    status: TranscriptionStatus
    created_at: datetime
    poll: PollUrls


class TranscriptionProgress(BaseModel):
    chunk_total: int
    chunk_done: int
    chunk_failed: int
    percent: int


class GetTranscriptionResponse(BaseModel):
    transcription_id: str
    status: TranscriptionStatus
    progress: TranscriptionProgress
    updated_at: datetime


class PartialResponse(BaseModel):
    transcription_id: str
    status: TranscriptionStatus
    revision: int
    assembled_until_chunk: int
    text: str
    updated_at: datetime


class ResultResponse(BaseModel):
    transcription_id: str
    status: TranscriptionStatus
    output_type: Literal["raw_complete"]
    text: str
    completed_at: datetime
