from datetime import UTC, datetime
from typing import cast

import pytest

from sootak.modules.transcription.application.contracts import (
    QueuePublisherPort,
    TranscriptionRepository,
)
from sootak.modules.transcription.application.schemas import CreateTranscriptionRequest
from sootak.modules.transcription.application.transcription_service import TranscriptionService
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.domain.enums import (
    SourceChannel,
    TranscriptionStatus,
    UploadStatus,
)
from sootak.modules.transcription.domain.value_objects import UploadSession


class _FakeRepository:
    def __init__(self) -> None:
        self.sessions = {
            "upl-uploaded": UploadSession(
                id="upl-uploaded",
                transcription_id=None,
                user_id="usr-1",
                source_channel=SourceChannel.WEB,
                object_key="raw/upl-uploaded/input.wav",
                bucket_name="voice-messages",
                content_type="audio/wav",
                expected_size_bytes=1000,
                multipart_upload_id="multi-1",
                total_parts=1,
                uploaded_parts=1,
                uploaded_bytes=1000,
                progress_percentage=100,
                status=UploadStatus.UPLOADED,
            )
        }
        self.transcriptions: dict[str, Transcription] = {}
        self.events = 0

    async def get_upload_session(self, *, upload_id: str) -> UploadSession | None:
        return self.sessions.get(upload_id)

    async def create(
        self,
        *,
        transcription_id: str,
        user_id: str,
        source_channel: SourceChannel,
        audio_object_key: str,
        status: TranscriptionStatus,
        idempotency_key: str | None,
    ) -> Transcription:
        del idempotency_key
        now = datetime.now(tz=UTC)
        existing = self.transcriptions.get(transcription_id)
        if existing is not None:
            return existing
        entity = Transcription(
            id=transcription_id,
            user_id=user_id,
            source_channel=source_channel,
            status=status,
            audio_object_key=audio_object_key,
            progress_percentage=30,
            chunk_total=0,
            chunk_done=0,
            chunk_failed=0,
            assembled_until_chunk=-1,
            partial_revision=0,
            partial_text="",
            raw_complete_text=None,
            created_at=now,
            updated_at=now,
            canceled_at=None,
            completed_at=None,
        )
        self.transcriptions[transcription_id] = entity
        return entity

    async def attach_upload_session_to_transcription(
        self,
        *,
        upload_id: str,
        transcription_id: str,
    ) -> str | None:
        session = self.sessions[upload_id]
        if session.transcription_id and session.transcription_id != transcription_id:
            return session.transcription_id
        self.sessions[upload_id] = UploadSession(
            id=session.id,
            transcription_id=transcription_id,
            user_id=session.user_id,
            source_channel=session.source_channel,
            object_key=session.object_key,
            bucket_name=session.bucket_name,
            content_type=session.content_type,
            expected_size_bytes=session.expected_size_bytes,
            multipart_upload_id=session.multipart_upload_id,
            total_parts=session.total_parts,
            uploaded_parts=session.uploaded_parts,
            uploaded_bytes=session.uploaded_bytes,
            progress_percentage=session.progress_percentage,
            status=session.status,
        )
        return transcription_id

    async def get_by_id(self, transcription_id: str) -> Transcription | None:
        return self.transcriptions.get(transcription_id)

    async def append_event(
        self,
        *,
        event: object,
    ) -> None:
        del event
        self.events += 1

    async def cancel_transcription(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        source: str,
        reason: str,
    ) -> Transcription | None:
        del trace_id, source, reason
        return self.transcriptions.get(transcription_id)


class _FakePublisher:
    def __init__(self) -> None:
        self.orchestrate_calls = 0

    async def publish_prepare(
        self,
        *,
        transcription_id: str,
        user_id: str,
        source_channel: SourceChannel,
        audio_object_key: str,
        language_hint: str | None,
        trace_id: str,
    ) -> None:
        del transcription_id, user_id, source_channel, audio_object_key, language_hint, trace_id

    async def publish_adapter_bale_orchestrate(
        self,
        *,
        transcription_id: str,
        chat_id: str,
        trace_id: str,
        force: bool = False,
    ) -> None:
        del transcription_id, chat_id, trace_id, force
        self.orchestrate_calls += 1

    async def publish_adapter_bale_delivery(self, **kwargs: object) -> None:
        del kwargs


@pytest.mark.asyncio
async def test_create_transcription_from_upload_id_only() -> None:
    repository = _FakeRepository()
    service = TranscriptionService(repository=cast(TranscriptionRepository, repository), queue_publisher=cast(QueuePublisherPort, _FakePublisher()))

    response = await service.create_transcription(
        data=CreateTranscriptionRequest(
            upload_id="upl-uploaded",
            language_hint=None,
            single_speaker_mode=False,
        ),
        idempotency_key=None,
    )

    assert response.transcription_id
    assert response.status == "queued"
    assert response.poll.status_url.endswith(response.transcription_id)
    assert repository.events == 1
