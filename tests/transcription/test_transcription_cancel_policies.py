from datetime import UTC, datetime
from typing import cast

import pytest

from sootak.common.errors import ConflictError, NotFoundError
from sootak.modules.transcription.application.contracts import (
    QueuePublisherPort,
    TranscriptionRepository,
)
from sootak.modules.transcription.application.transcription_service import TranscriptionService
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.domain.enums import SourceChannel, TranscriptionStatus
from sootak.modules.transcription.domain.value_objects import UploadSession


class _CancelRepository:
    def __init__(
        self,
        *,
        status: TranscriptionStatus | None,
        source_channel: SourceChannel = SourceChannel.WEB,
    ) -> None:
        self.status = status
        self.source_channel = source_channel
        now = datetime.now(tz=UTC)
        self.entity = (
            None
            if status is None
            else Transcription(
                id="trn_1",
                user_id="usr_1",
                source_channel=source_channel,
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
        assert self.entity is not None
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


class _QueuePublisher:
    def __init__(self) -> None:
        self.orchestrate_calls: list[dict[str, object]] = []

    async def publish_prepare(self, **kwargs: object) -> None:
        del kwargs

    async def publish_adapter_bale_orchestrate(self, **kwargs: object) -> None:
        self.orchestrate_calls.append(kwargs)

    async def publish_adapter_bale_delivery(self, **kwargs: object) -> None:
        del kwargs

    async def publish_adapter_bale_media_ingest(self, **kwargs: object) -> None:
        del kwargs


@pytest.mark.asyncio
async def test_cancel_raises_not_found_when_transcription_missing() -> None:
    service = TranscriptionService(
        repository=cast(TranscriptionRepository, _CancelRepository(status=None)),
        queue_publisher=cast(QueuePublisherPort, _QueuePublisher()),
    )
    with pytest.raises(NotFoundError):
        await service.cancel_transcription(transcription_id="trn_missing")


@pytest.mark.asyncio
async def test_cancel_accepts_canceled_idempotently() -> None:
    service = TranscriptionService(
        repository=cast(TranscriptionRepository, _CancelRepository(status=TranscriptionStatus.CANCELED)),
        queue_publisher=cast(QueuePublisherPort, _QueuePublisher()),
    )
    response = await service.cancel_transcription(transcription_id="trn_1")
    assert response.status == TranscriptionStatus.CANCELED
    assert response.transcription_id == "trn_1"


@pytest.mark.asyncio
async def test_cancel_rejects_terminal_failed() -> None:
    service = TranscriptionService(
        repository=cast(TranscriptionRepository, _CancelRepository(status=TranscriptionStatus.FAILED)),
        queue_publisher=cast(QueuePublisherPort, _QueuePublisher()),
    )
    with pytest.raises(ConflictError):
        await service.cancel_transcription(transcription_id="trn_1")


@pytest.mark.asyncio
async def test_cancel_requires_backend_state_to_be_canceled() -> None:
    service = TranscriptionService(
        repository=cast(TranscriptionRepository, _CancelRepository(status=TranscriptionStatus.PROCESSING)),
        queue_publisher=cast(QueuePublisherPort, _QueuePublisher()),
    )
    with pytest.raises(ConflictError):
        await service.cancel_transcription(transcription_id="trn_1")


@pytest.mark.asyncio
async def test_cancel_triggers_bale_status_refresh_when_bale_channel() -> None:
    publisher = _QueuePublisher()
    service = TranscriptionService(
        repository=cast(TranscriptionRepository, _CancelRepository(
            status=TranscriptionStatus.CANCELED,
            source_channel=SourceChannel.BALE,
        )),
        queue_publisher=cast(QueuePublisherPort, publisher),
    )
    await service.cancel_transcription(transcription_id="trn_1")
    assert len(publisher.orchestrate_calls) == 1
    assert publisher.orchestrate_calls[0]["transcription_id"] == "trn_1"


@pytest.mark.asyncio
async def test_cancel_does_not_trigger_bale_refresh_for_non_bale_channel() -> None:
    publisher = _QueuePublisher()
    service = TranscriptionService(
        repository=cast(TranscriptionRepository, _CancelRepository(
            status=TranscriptionStatus.CANCELED,
            source_channel=SourceChannel.WEB,
        )),
        queue_publisher=cast(QueuePublisherPort, publisher),
    )
    await service.cancel_transcription(transcription_id="trn_1")
    assert publisher.orchestrate_calls == []
