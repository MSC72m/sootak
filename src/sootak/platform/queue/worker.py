from typing import Any

from sootak.common.config import get_settings
from sootak.modules.transcription.application.worker_services import (
    PrepareTranscriptionWorkerService,
    TranscribeChunkWorkerService,
)
from sootak.modules.transcription.infrastructure.repositories import SqlAlchemyTranscriptionRepository
from sootak.platform.container.providers import (
    get_asr_adapter,
    get_asr_call_limiter,
    get_asr_limit_provider,
    get_chunking,
    get_publisher,
    get_storage,
)
from sootak.platform.db.session import SessionFactory
from sootak.platform.queue.broker import broker
from sootak.platform.queue.contracts import ChunkPayload, MessageEnvelope, MessageType, PreparePayload
from functools import lru_cache


settings = get_settings()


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
            asr_call_limiter=get_asr_call_limiter(),
        )
        await service.handle(envelope, payload)
