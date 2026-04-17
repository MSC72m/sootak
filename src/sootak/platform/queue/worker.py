from typing import Any

from sootak.modules.audio_chunking.service import AudioChunkingService
from sootak.modules.transcription.application.worker_services import (
    PrepareTranscriptionWorkerService,
    TranscribeChunkWorkerService,
)
from sootak.platform.asr.factory import build_asr_adapter
from sootak.platform.db.session import SessionFactory
from sootak.platform.queue.broker import broker
from sootak.platform.queue.contracts import ChunkPayload, MessageEnvelope, MessageType, PreparePayload
from sootak.platform.queue.publisher import QueuePublisher
from sootak.platform.storage.s3 import S3Storage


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
            storage=S3Storage(),
            chunking=AudioChunkingService(),
            publisher=QueuePublisher(),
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
            storage=S3Storage(),
            asr_adapter=build_asr_adapter(),
        )
        await service.handle(envelope, payload)
