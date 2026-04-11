from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from fastapi import UploadFile

from sootak.modules.transcription.domain.entities import Transcription


@dataclass(slots=True)
class CreateTranscriptionInput:
    file: UploadFile
    source_channel: str
    language_hint: str | None
    single_speaker_mode: bool
    idempotency_key: str | None


@dataclass(slots=True)
class CreateTranscriptionOutput:
    transcription_id: str
    status: str
    created_at: datetime


@dataclass(slots=True)
class TranscriptionStatusOutput:
    transcription_id: str
    status: str
    chunk_total: int
    chunk_done: int
    chunk_failed: int
    updated_at: datetime


@dataclass(slots=True)
class PartialOutput:
    transcription_id: str
    status: str
    revision: int
    assembled_until_chunk: int
    text: str
    updated_at: datetime


@dataclass(slots=True)
class ResultOutput:
    transcription_id: str
    status: str
    text: str
    completed_at: datetime


class TranscriptionRepository(Protocol):
    async def create(
        self,
        *,
        transcription_id: str,
        user_id: str,
        source_channel: str,
        audio_object_key: str,
        idempotency_key: str | None,
    ) -> Transcription: ...

    async def get_by_id(self, transcription_id: str) -> Transcription | None: ...

    async def mark_processing(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, object],
    ) -> Transcription | None: ...

    async def append_event(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, object],
    ) -> None: ...


class QueuePublisherPort(Protocol):
    async def publish_prepare(
        self,
        *,
        transcription_id: str,
        user_id: str,
        source_channel: str,
        audio_object_key: str,
        language_hint: str | None,
        trace_id: str,
    ) -> None: ...

    async def publish_chunk(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
        chunk_index: int,
        chunk_object_key: str,
        start_sec: float,
        end_sec: float,
        language_hint: str | None,
        trace_id: str,
    ) -> None: ...


class StoragePort(Protocol):
    async def upload_raw_audio(
        self, *, transcription_id: str, file: UploadFile, user_id: str
    ) -> str: ...
