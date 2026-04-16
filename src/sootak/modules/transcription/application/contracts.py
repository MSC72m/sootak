from dataclasses import dataclass
from datetime import datetime
from typing import Any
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
class DeferredUploadPlan:
    transcription_id: str
    user_id: str
    source_channel: str
    language_hint: str | None
    trace_id: str
    audio_object_key: str
    temp_file_path: str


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
        status: str,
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

    async def set_status(
        self,
        *,
        transcription_id: str,
        status: str,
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
    def build_raw_audio_key(self, *, transcription_id: str, filename: str | None) -> str: ...

    def build_raw_audio_metadata(self, *, transcription_id: str, user_id: str) -> dict[str, str]: ...

    async def persist_upload_to_temp(self, *, file: UploadFile) -> str: ...

    async def upload_path_as_raw_audio(
        self,
        *,
        key: str,
        path: str,
        metadata: dict[str, str],
    ) -> None: ...

class WorkerStoragePort(Protocol):
    async def download_to_tempfile(self, *, key: str) -> str: ...

    async def upload_file(self, *, key: str, path: str, metadata: dict[str, str]) -> str: ...


class AudioChunkingPort(Protocol):
    async def plan_and_export(
        self,
        *,
        input_path: str,
        config: Any,
    ) -> tuple[list[Any], list[str], str, str]: ...


class WorkerTranscriptionRepository(Protocol):
    async def claim_internal_message(self, *, idempotency_key: str) -> bool: ...

    async def find_internal_message_result(self, *, idempotency_key: str) -> str | None: ...

    async def complete_internal_message(self, *, idempotency_key: str, result_ref: str) -> None: ...

    async def release_internal_message(self, *, idempotency_key: str) -> None: ...

    async def create_chunks(
        self,
        *,
        transcription_id: str,
        chunks: list[dict[str, object]],
    ) -> None: ...

    async def mark_processing(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, object],
    ) -> Any: ...

    async def mark_chunk_done(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
        transcript_raw: str,
    ) -> None: ...

    async def mark_chunk_failed(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
        error_message: str,
    ) -> None: ...

    async def append_event(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, object],
    ) -> None: ...
