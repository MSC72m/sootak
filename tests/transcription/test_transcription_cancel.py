from datetime import UTC, datetime
from typing import cast

import pytest

from sootak.common.errors import ConflictError
from sootak.modules.transcription.application.contracts import (
    QueuePublisherPort,
    TranscriptionRepository,
)
from sootak.modules.transcription.application.transcription_service import TranscriptionService
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.domain.enums import SourceChannel, TranscriptionStatus
from sootak.modules.transcription.domain.value_objects import UploadSession


class _FakeRepository:
    def __init__(self, *, status: TranscriptionStatus) -> None:
        now = datetime.now(tz=UTC)
        self.entity = Transcription(
            id="trn_1",
            user_id="usr_1",
            source_channel=SourceChannel.WEB,
            status=status,
            audio_object_key="raw/x.wav",
            progress_percentage=30,
            chunk_total=10,
            chunk_done=3,
            chunk_failed=0,
            assembled_until_chunk=2,
            partial_revision=1,
            partial_text="hello",
            raw_complete_text=None,
            created_at=now,
            updated_at=now,
            canceled_at=(now if status == TranscriptionStatus.CANCELED else None),
            completed_at=(now if status in {TranscriptionStatus.COMPLETED, TranscriptionStatus.FAILED} else None),
        )

    async def cancel_transcription(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        source: str,
        reason: str,
    ) -> Transcription | None:
        del transcription_id, trace_id, source, reason
        return self.entity

    async def get_by_id(self, transcription_id: str) -> Transcription | None:
        del transcription_id
        return self.entity

    async def get_upload_session(self, *, upload_id: str) -> UploadSession | None:
        del upload_id
        return None

    async def create(self, **kwargs: object) -> Transcription:
        del kwargs
        return self.entity

    async def attach_upload_session_to_transcription(
        self,
        *,
        upload_id: str,
        transcription_id: str,
    ) -> str | None:
        del upload_id, transcription_id
        return None

    async def append_event(self, *, event: object) -> None:
        del event


class _FakePublisher:
    def __init__(self) -> None:
        self.orchestrate_calls = 0

    async def publish_prepare(self, **kwargs: object) -> None:  # pragma: no cover
        del kwargs

    async def publish_adapter_bale_orchestrate(self, **kwargs: object) -> None:  # pragma: no cover
        del kwargs
        self.orchestrate_calls += 1

    async def publish_adapter_bale_delivery(self, **kwargs: object) -> None:  # pragma: no cover
        del kwargs


@pytest.mark.asyncio
async def test_cancel_returns_accepted_for_canceled() -> None:
    service = TranscriptionService(
        repository=cast(TranscriptionRepository, _FakeRepository(status=TranscriptionStatus.CANCELED)),
        queue_publisher=cast(QueuePublisherPort, _FakePublisher()),
    )
    response = await service.cancel_transcription(transcription_id="trn_1")
    assert response.status == TranscriptionStatus.CANCELED


@pytest.mark.asyncio
async def test_cancel_rejects_completed() -> None:
    service = TranscriptionService(
        repository=cast(TranscriptionRepository, _FakeRepository(status=TranscriptionStatus.COMPLETED)),
        queue_publisher=cast(QueuePublisherPort, _FakePublisher()),
    )
    with pytest.raises(ConflictError):
        await service.cancel_transcription(transcription_id="trn_1")
