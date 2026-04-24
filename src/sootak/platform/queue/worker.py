from typing import Any
from functools import lru_cache

from sootak.common.config import get_settings
from sootak.modules.clients.bale.worker_services import (
    BaleDeliveryWorkerService,
    BaleMediaIngestWorkerService,
    BaleOrchestrateWorkerService,
)
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.transcription.application.worker_services import (
    PrepareTranscriptionWorkerService,
    TranscribeChunkWorkerService,
)
from sootak.modules.transcription.infrastructure.repositories import SqlAlchemyTranscriptionRepository
from sootak.platform.container.providers import (
    get_asr_adapter,
    get_asr_call_limiter,
    get_chunking,
    get_publisher,
    get_storage,
)
from sootak.platform.db.session import SessionFactory
from sootak.platform.queue.broker import broker
from sootak.platform.queue.contracts import (
    AdapterBaleDeliveryPayload,
    AdapterBaleMediaIngestPayload,
    AdapterBaleOrchestratePayload,
    ChunkPayload,
    MessageEnvelope,
    MessageType,
    PreparePayload,
)


settings = get_settings()


@lru_cache(maxsize=1)
def _get_bale_adapter() -> BaleAdapterService:
    return BaleAdapterService()


@broker.task(task_name=MessageType.TRANSCRIPTION_PREPARE_V1)
async def transcription_prepare_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = PreparePayload.model_validate(envelope.payload)

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        service = PrepareTranscriptionWorkerService(
            repository=repository,
            storage=get_storage(),
            chunking=get_chunking(),
            publisher=get_publisher(),
        )
        await service.handle(envelope, payload)


@broker.task(task_name=MessageType.TRANSCRIPTION_CHUNK_V1)
async def transcription_chunk_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = ChunkPayload.model_validate(envelope.payload)

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        service = TranscribeChunkWorkerService(
            repository=repository,
            storage=get_storage(),
            asr_adapter=get_asr_adapter(),
            publisher=get_publisher(),
            asr_call_limiter=get_asr_call_limiter(),
        )
        await service.handle(envelope, payload)


@broker.task(task_name=MessageType.ADAPTER_BALE_ORCHESTRATE_V1)
async def adapter_bale_orchestrate_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = AdapterBaleOrchestratePayload.model_validate(envelope.payload)

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        service = BaleOrchestrateWorkerService(
            repository=repository,
            publisher=get_publisher(),
        )
        await service.handle(
            transcription_id=payload.transcription_id,
            chat_id=payload.chat_id,
            force=payload.force,
        )


@broker.task(task_name=MessageType.ADAPTER_BALE_DELIVERY_V1)
async def adapter_bale_delivery_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = AdapterBaleDeliveryPayload.model_validate(envelope.payload)
    service = BaleDeliveryWorkerService(adapter=_get_bale_adapter())
    await service.handle(
        chat_id=payload.chat_id,
        transcription_id=payload.transcription_id,
        stage=payload.stage,
        progress_percentage=payload.progress_percentage,
        chunk_total=payload.chunk_total,
        chunk_done=payload.chunk_done,
        chunk_failed=payload.chunk_failed,
        partial_preview=payload.partial_preview,
        updated_at_iso=payload.updated_at_iso,
        force=payload.force,
    )


@broker.task(task_name=MessageType.ADAPTER_BALE_MEDIA_INGEST_V1)
async def adapter_bale_media_ingest_task(message: dict[str, Any]) -> None:
    payload = AdapterBaleMediaIngestPayload.model_validate(
        MessageEnvelope.model_validate(message).payload
    )
    service = BaleMediaIngestWorkerService(adapter=_get_bale_adapter())
    await service.handle(
        chat_id=payload.chat_id,
        file_id=payload.file_id,
        filename=payload.filename,
        file_size_bytes=payload.file_size_bytes,
    )
