from datetime import UTC, datetime
from typing import cast

import pytest

from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.clients.bale.worker_services import (
    BaleDeliveryWorkerService,
    BaleOrchestrateWorkerService,
)
from sootak.modules.clients.base.contracts import RequestStage
from sootak.modules.transcription.application.contracts import TranscriptionRepository
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.domain.enums import SourceChannel, TranscriptionStatus


class _FakeRepository:
    async def get_by_id(self, transcription_id: str) -> Transcription | None:
        del transcription_id
        now = datetime.now(tz=UTC)
        return Transcription(
            id="trn_1",
            user_id="usr_1",
            source_channel=SourceChannel.BALE,
            status=TranscriptionStatus.PROCESSING,
            audio_object_key="raw/key.wav",
            progress_percentage=35,
            chunk_total=10,
            chunk_done=3,
            chunk_failed=0,
            assembled_until_chunk=2,
            partial_revision=1,
            partial_text="hello world",
            raw_complete_text=None,
            created_at=now,
            updated_at=now,
            canceled_at=None,
            completed_at=None,
        )


class _FakePublisher:
    def __init__(self) -> None:
        self.delivery_calls: list[dict[str, object]] = []

    async def publish_adapter_bale_delivery(self, **kwargs: object) -> None:
        self.delivery_calls.append(kwargs)

    async def publish_prepare(self, **kwargs: object) -> None:
        del kwargs

    async def publish_chunk(self, **kwargs: object) -> None:
        del kwargs

    async def publish_adapter_bale_orchestrate(self, **kwargs: object) -> None:
        del kwargs


class _FakeAdapter:
    async def upsert_status_card(self, **kwargs: object) -> str:
        del kwargs
        return "42"


@pytest.mark.asyncio
async def test_bale_orchestrate_worker_publishes_delivery_intent() -> None:
    publisher = _FakePublisher()
    service = BaleOrchestrateWorkerService(repository=cast(TranscriptionRepository, _FakeRepository()), publisher=publisher)

    await service.handle(transcription_id="trn_1", chat_id="chat_9", force=False)

    assert len(publisher.delivery_calls) == 1
    call = publisher.delivery_calls[0]
    assert call["stage"] == RequestStage.PROCESSING
    assert call["chat_id"] == "chat_9"


@pytest.mark.asyncio
async def test_bale_delivery_worker_calls_adapter() -> None:
    service = BaleDeliveryWorkerService(adapter=cast(BaleAdapterService, _FakeAdapter()))
    message_id = await service.handle(
        chat_id="chat_1",
        transcription_id="trn_1",
        stage=RequestStage.PROCESSING,
        progress_percentage=22,
        chunk_total=10,
        chunk_done=2,
        chunk_failed=0,
        partial_preview="abc",
        updated_at_iso="2026-04-22T10:00:00+00:00",
        force=False,
    )
    assert message_id == "42"
