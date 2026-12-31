from typing import Any, Protocol

from sootak.modules.clients.base.contracts import RequestStage
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.domain.enums import (
    SourceChannel,
    TranscriptionStatus,
    UploadStatus,
)
from sootak.modules.transcription.domain.events import TranscriptionEvent, TranscriptionEventType
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.modules.transcription.domain.value_objects import (
    ChunkCreateInput,
    RecoverableChunk,
    UploadSession,
)


class CachePort(Protocol):
    async def get(self, *, key: str) -> Any: ...

    async def set(self, *, key: str, value: Any, ttl_sec: int | None = None) -> None: ...

    async def delete(self, *, key: str) -> None: ...


class TranscriptionBillingPort(Protocol):
    """Pre-paid credit reservation lifecycle for a transcription job (Req 8.1-8.3).

    Abstracts the billing module's reserve/settle/release API so the
    transcription pipeline stays decoupled from billing internals. All three
    operations are idempotent by the underlying reservation identity (derived
    deterministically from ``transcription_id``), so retries/duplicate terminal
    transitions are safe no-ops.
    """

    async def reserve(
        self,
        *,
        user_id: str,
        transcription_id: str,
        estimated_duration_sec: float,
    ) -> None:
        """Reserve estimated credits at job creation.

        Raises:
            InsufficientCreditsError: if available credits < estimated cost.
        """
        ...

    async def check_entitlement(
        self,
        *,
        user_id: str,
        estimated_duration_sec: float,
    ) -> None:
        """Policy pre-check before reserving: subscription/welcome-trial gate.

        Raises a billing-domain error when the user may not start a
        transcription (no active/grace subscription and no spendable welcome
        credit covering the estimate).
        """
        ...

    async def settle(
        self,
        *,
        transcription_id: str,
        actual_duration_sec: float,
    ) -> None:
        """Settle the actual duration-based cost and release any remainder."""
        ...

    async def release(self, *, transcription_id: str) -> None:
        """Release the full reservation without deducting (failure/cancel)."""
        ...


class TranscriptionRepository(Protocol):
    async def create(
        self,
        *,
        transcription_id: str,
        user_id: str,
        source_channel: SourceChannel,
        audio_object_key: str,
        status: TranscriptionStatus,
        title: str | None = None,
        idempotency_key: str | None = None,
    ) -> Transcription: ...

    async def get_by_id(self, transcription_id: str) -> Transcription | None: ...

    async def list_by_user_id(
        self,
        *,
        user_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Transcription]: ...

    async def list_by_user_id_count(
        self,
        *,
        user_id: str,
    ) -> int: ...

    async def update_title(
        self,
        *,
        transcription_id: str,
        title: str,
    ) -> Transcription | None: ...

    async def record_failure_info(
        self,
        *,
        transcription_id: str,
        failure_cause: FailureCause,
        failure_message: str,
    ) -> None: ...

    async def claim_cleanup_pending(self, *, transcription_id: str) -> bool: ...

    async def update_cleanup(
        self,
        *,
        transcription_id: str,
        cleaned_text: str | None,
        status: str,
        metadata: str | None = None,
    ) -> None: ...

    async def mark_processing(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        event_type: TranscriptionEventType,
        payload: dict[str, object],
    ) -> Transcription | None: ...

    async def append_event(
        self,
        *,
        event: TranscriptionEvent,
    ) -> None: ...

    async def cancel_transcription(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        source: str,
        reason: str,
    ) -> Transcription | None: ...

    async def create_upload_session(
        self,
        *,
        upload_id: str,
        user_id: str,
        source_channel: SourceChannel,
        object_key: str,
        bucket_name: str,
        content_type: str,
        expected_size_bytes: int,
        multipart_upload_id: str,
        total_parts: int,
        idempotency_key: str | None,
    ) -> str | None: ...

    async def find_upload_session_by_idempotency_key(
        self,
        *,
        idempotency_key: str,
    ) -> str | None: ...

    async def get_upload_session(self, *, upload_id: str) -> UploadSession | None: ...

    async def set_upload_progress(
        self,
        *,
        upload_id: str,
        uploaded_parts: int,
        uploaded_bytes: int,
        progress_percentage: int,
        status: UploadStatus,
    ) -> None: ...

    async def set_upload_progress_from_parts(
        self,
        *,
        upload_id: str,
        uploaded_parts: int,
        status: UploadStatus,
    ) -> None: ...

    async def fail_upload_session(
        self,
        *,
        upload_id: str,
        message: str,
        failure_cause: FailureCause = FailureCause.UPLOAD_FAILED,
    ) -> None: ...

    async def attach_upload_session_to_transcription(
        self,
        *,
        upload_id: str,
        transcription_id: str,
    ) -> str | None: ...

    async def recover_orphaned_chunks(
        self,
        *,
        transcription_id: str,
        older_than_seconds: float,
        error_message: str,
    ) -> int: ...

    async def requeue_stale_chunks(
        self,
        *,
        transcription_id: str,
        older_than_seconds: float,
    ) -> list[RecoverableChunk]: ...

    async def get_partial_revision_after(
        self,
        *,
        transcription_id: str,
        since_revision: int,
    ) -> Any: ...


class QueuePublisherPort(Protocol):
    async def publish_prepare(
        self,
        *,
        transcription_id: str,
        user_id: str,
        source_channel: SourceChannel,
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
        core_start_sec: float,
        core_end_sec: float,
        decode_start_sec: float,
        decode_end_sec: float,
        boundary_after: str,
        language_hint: str | None,
        trace_id: str,
    ) -> None: ...

    async def publish_adapter_bale_orchestrate(
        self,
        *,
        transcription_id: str,
        chat_id: str,
        trace_id: str,
        force: bool = False,
    ) -> None: ...

    async def publish_adapter_telegram_orchestrate(
        self,
        *,
        transcription_id: str,
        chat_id: str,
        trace_id: str,
        force: bool = False,
    ) -> None: ...

    async def publish_adapter_bale_delivery(
        self,
        *,
        transcription_id: str,
        chat_id: str,
        stage: RequestStage,
        progress_percentage: int,
        chunk_total: int,
        chunk_done: int,
        chunk_failed: int,
        partial_preview: str | None,
        updated_at_iso: str,
        trace_id: str,
        force: bool = False,
    ) -> None: ...

    async def publish_adapter_bale_media_ingest(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
        trace_id: str,
    ) -> None: ...

    async def publish_cleanup(
        self,
        *,
        transcription_id: str,
        language_hint: str | None,
        trace_id: str,
    ) -> None: ...


class WorkerStoragePort(Protocol):
    async def download_to_tempfile(self, *, key: str) -> str: ...

    async def upload_file(self, *, key: str, path: str, metadata: dict[str, str]) -> str: ...

    async def upload_files(
        self,
        *,
        items: list[tuple[str, str, dict[str, str]]],
        max_concurrency: int,
    ) -> list[str]: ...


class AudioChunkingPort(Protocol):
    async def plan_and_export(
        self,
        *,
        input_path: str,
        config: Any,
    ) -> tuple[list[Any], list[str], str, str, dict[str, float]]: ...


class WorkerTranscriptionRepository(Protocol):
    async def claim_internal_message(self, *, idempotency_key: str) -> bool: ...

    async def reclaim_stale_internal_message(
        self,
        *,
        idempotency_key: str,
        older_than_seconds: float,
    ) -> bool: ...

    async def find_internal_message_result(self, *, idempotency_key: str) -> str | None: ...

    async def complete_internal_message(self, *, idempotency_key: str, result_ref: str) -> None: ...

    async def release_internal_message(self, *, idempotency_key: str) -> None: ...

    async def create_chunks(
        self,
        *,
        transcription_id: str,
        chunks: list[ChunkCreateInput],
    ) -> None: ...

    async def mark_processing(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        event_type: TranscriptionEventType,
        payload: dict[str, object],
    ) -> Any: ...

    async def mark_no_audio(
        self,
        *,
        transcription_id: str,
        failure_cause: FailureCause,
        failure_message: str,
    ) -> None: ...

    async def claim_cleanup_pending(self, *, transcription_id: str) -> bool: ...

    async def update_cleanup(
        self,
        *,
        transcription_id: str,
        cleaned_text: str | None,
        status: str,
        metadata: str | None = None,
    ) -> None: ...

    async def mark_chunk_done(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
        transcript_raw: str,
        quality_metadata: str | None = None,
    ) -> None: ...

    async def mark_chunk_processing(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
    ) -> bool: ...

    async def mark_chunk_failed(
        self,
        *,
        transcription_id: str,
        chunk_id: str,
        error_message: str,
        failure_cause: FailureCause,
    ) -> None: ...

    async def append_event(
        self,
        *,
        event: TranscriptionEvent,
    ) -> None: ...

    async def is_canceled(self, *, transcription_id: str) -> bool: ...

    async def get_by_id(self, transcription_id: str) -> Transcription | None: ...

    async def get_transcription_duration_sec(self, *, transcription_id: str) -> float: ...

    async def record_failure_info(
        self,
        *,
        transcription_id: str,
        failure_cause: FailureCause,
        failure_message: str,
    ) -> None: ...

    async def are_prior_chunks_finalized(
        self,
        *,
        transcription_id: str,
        chunk_index: int,
    ) -> bool: ...

    async def recover_orphaned_chunks(
        self,
        *,
        transcription_id: str,
        older_than_seconds: float,
        error_message: str,
    ) -> int: ...
