from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

import pytest

from sootak.modules.transcription.application.contracts import (
    QueuePublisherPort,
    TranscriptionRepository,
    WorkerStoragePort,
    WorkerTranscriptionRepository,
)
from sootak.modules.transcription.application.errors import RetryableWorkerError
from sootak.modules.transcription.application.schemas import GetTranscriptionResponse
from sootak.modules.transcription.application.transcription_service import TranscriptionService
from sootak.modules.transcription.application.worker_services import TranscribeChunkWorkerService
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.domain.enums import SourceChannel, TranscriptionStatus
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.modules.transcription.domain.value_objects import RecoverableChunk
from sootak.platform.asr.contracts import AsrAdapter
from sootak.platform.queue.contracts import ChunkPayload, MessageEnvelope, MessageType


class _RecoveryRepo:
    def __init__(self) -> None:
        now = datetime.now(tz=UTC)
        self.entity = Transcription(
            id="trn_1",
            user_id="usr_1",
            source_channel=SourceChannel.BALE,
            status=TranscriptionStatus.PARTIAL_AVAILABLE,
            audio_object_key="raw.wav",
            progress_percentage=50,
            chunk_total=10,
            chunk_done=3,
            chunk_failed=0,
            assembled_until_chunk=2,
            partial_revision=1,
            partial_text="hello",
            raw_complete_text=None,
            created_at=now,
            updated_at=now,
            canceled_at=None,
            completed_at=None,
            failure_cause=FailureCause.ORPHAN_RECOVERED,
            failure_message="requeued stale chunks",
        )

    async def get_by_id(self, transcription_id: str) -> Transcription | None:
        return self.entity if transcription_id == "trn_1" else None

    async def requeue_stale_chunks(
        self,
        *,
        transcription_id: str,
        older_than_seconds: float,
    ) -> list[RecoverableChunk]:
        del transcription_id, older_than_seconds
        return [
            RecoverableChunk(
                chunk_id="chk_9",
                chunk_index=9,
                core_start_sec=9.0,
                core_end_sec=10.0,
                decode_start_sec=9.0,
                decode_end_sec=10.0,
                boundary_after="eof",
                chunk_object_key="chunks/9.wav",
            )
        ]

    async def recover_orphaned_chunks(self, **kwargs: object) -> int:
        del kwargs
        return 0

    async def get_partial_revision_after(self, **kwargs: object) -> object | None:
        del kwargs
        return None


class _Publisher:
    def __init__(self) -> None:
        self.chunk_calls: list[dict[str, object]] = []

    async def publish_chunk(self, **kwargs: object) -> None:
        self.chunk_calls.append(kwargs)

    async def publish_prepare(self, **kwargs: object) -> None:
        del kwargs

    async def publish_adapter_bale_orchestrate(self, **kwargs: object) -> None:
        del kwargs

    async def publish_adapter_bale_delivery(self, **kwargs: object) -> None:
        del kwargs

    async def publish_adapter_bale_media_ingest(self, **kwargs: object) -> None:
        del kwargs


@pytest.mark.asyncio
async def test_get_status_requeues_stale_chunks_when_queue_work_is_missing() -> None:
    repository = _RecoveryRepo()
    publisher = _Publisher()
    service = TranscriptionService(repository=cast(TranscriptionRepository, repository), queue_publisher=cast(QueuePublisherPort, publisher), cache=None)

    response = await service.get_status("trn_1")

    assert isinstance(response, GetTranscriptionResponse)
    assert response.failure_cause == FailureCause.ORPHAN_RECOVERED
    assert publisher.chunk_calls
    assert publisher.chunk_calls[0]["chunk_id"] == "chk_9"


class _RetryableChunkRepo:
    def __init__(self) -> None:
        self.released = False
        self.marked_failed = False

    async def claim_internal_message(self, *, idempotency_key: str) -> bool:
        del idempotency_key
        return True

    async def reclaim_stale_internal_message(self, *, idempotency_key: str, older_than_seconds: float) -> bool:
        del idempotency_key, older_than_seconds
        return False

    async def find_internal_message_result(self, *, idempotency_key: str) -> str | None:
        del idempotency_key
        return None

    async def complete_internal_message(self, *, idempotency_key: str, result_ref: str) -> None:
        del idempotency_key, result_ref

    async def release_internal_message(self, *, idempotency_key: str) -> None:
        del idempotency_key
        self.released = True

    async def create_chunks(self, *, transcription_id: str, chunks: list[object]) -> None:
        del transcription_id, chunks

    async def mark_processing(self, **kwargs: object) -> object:
        del kwargs
        return object()

    async def mark_chunk_done(self, **kwargs: object) -> None:
        del kwargs

    async def mark_chunk_processing(self, *, transcription_id: str, chunk_id: str) -> bool:
        del transcription_id, chunk_id
        return True

    async def mark_chunk_failed(self, **kwargs: object) -> None:
        del kwargs
        self.marked_failed = True

    async def append_event(self, **kwargs: object) -> None:
        del kwargs

    async def is_canceled(self, *, transcription_id: str) -> bool:
        del transcription_id
        return False

    async def get_by_id(self, transcription_id: str) -> Transcription | None:
        del transcription_id
        return None

    async def are_prior_chunks_finalized(self, *, transcription_id: str, chunk_index: int) -> bool:
        del transcription_id, chunk_index
        return True

    async def recover_orphaned_chunks(self, **kwargs: object) -> int:
        del kwargs
        return 0

    async def record_failure_info(self, **kwargs: object) -> None:
        del kwargs


class _TimeoutAsr:
    async def transcribe_file(
        self,
        *,
        file_path: str,
        language_hint: str | None,
        dictionary_terms: tuple[str, ...] = (),
    ) -> str:
        del file_path, language_hint, dictionary_terms
        raise TimeoutError("asr timed out")


class _Storage:
    async def download_to_tempfile(self, *, key: str) -> str:
        del key
        return "/tmp/chunk.wav"


@pytest.mark.asyncio
async def test_chunk_worker_keeps_retryable_failures_out_of_terminal_state() -> None:
    repository = _RetryableChunkRepo()
    service = TranscribeChunkWorkerService(
        repository=cast(WorkerTranscriptionRepository, repository),
        storage=cast(WorkerStoragePort, _Storage()),
        asr_adapter=cast(AsrAdapter, _TimeoutAsr()),
        publisher=None,
    )
    envelope = MessageEnvelope(
        message_id="msg_1",
        type=MessageType.TRANSCRIPTION_CHUNK_V2,
        occurred_at=datetime.now(tz=UTC),
        trace_id="trc_1",
        idempotency_key="transcription.chunk:chk_1",
        payload={},
    )
    payload = ChunkPayload(
        transcription_id="trn_1",
        chunk_id="chk_1",
        chunk_index=0,
        chunk_object_key="chunks/1.wav",
        core_start_sec=0.0,
        core_end_sec=1.0,
        decode_start_sec=0.0,
        decode_end_sec=1.0,
        boundary_after="eof",
        language_hint="fa",
    )

    with pytest.raises(RetryableWorkerError):
        await service.handle(envelope, payload)

    assert repository.released is True
    assert repository.marked_failed is False
