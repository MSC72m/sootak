from typing import Any

from sootak.common.config import get_settings
from sootak.modules.audio_chunking.service import AudioChunkingService
from sootak.modules.transcription.application.worker_services import (
    PrepareTranscriptionWorkerService,
    TranscribeChunkWorkerService,
)
from sootak.platform.asr.call_limiter import AsrCallLimiter
from sootak.platform.asr.call_limiter import AsrLimitConfigProvider
from sootak.platform.asr.factory import build_asr_adapter
from sootak.platform.db.session import SessionFactory
from sootak.platform.queue.broker import broker
from sootak.platform.queue.contracts import ChunkPayload, MessageEnvelope, MessageType, PreparePayload
from sootak.platform.queue.publisher import QueuePublisher
from sootak.platform.storage.s3 import S3Storage
from functools import lru_cache


settings = get_settings()


@lru_cache(maxsize=1)
def get_asr_adapter():
    return build_asr_adapter()


@lru_cache(maxsize=1)
def get_asr_limit_provider() -> AsrLimitConfigProvider:
    return AsrLimitConfigProvider()


@lru_cache(maxsize=1)
def get_asr_call_limiter() -> AsrCallLimiter:
    return AsrCallLimiter(
        provider=settings.asr_provider,
        config_provider=get_asr_limit_provider(),
    )


@lru_cache(maxsize=1)
def get_storage() -> S3Storage:
    return S3Storage()


@lru_cache(maxsize=1)
def get_chunking() -> AudioChunkingService:
    return AudioChunkingService()


@lru_cache(maxsize=1)
def get_publisher() -> QueuePublisher:
    return QueuePublisher()


@broker.task(task_name=MessageType.TRANSCRIPTION_PREPARE_V1)
async def transcription_prepare_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = PreparePayload.model_validate(envelope.payload)

    from sootak.modules.transcription.infrastructure.repositories import (
        SqlAlchemyTranscriptionRepository,
    )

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

    from sootak.modules.transcription.infrastructure.repositories import (
        SqlAlchemyTranscriptionRepository,
    )

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        service = TranscribeChunkWorkerService(
            repository=repository,
            storage=get_storage(),
            asr_adapter=get_asr_adapter(),
            asr_call_limiter=get_asr_call_limiter(),
        )
        await service.handle(envelope, payload)
