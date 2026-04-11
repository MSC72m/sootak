from typing import Any

from sootak.platform.db.session import SessionFactory
from sootak.platform.queue.contracts import ChunkPayload, MessageEnvelope, PreparePayload
from sootak.platform.queue.broker import broker


@broker.task(task_name="transcription.prepare.v1")
async def transcription_prepare_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = PreparePayload.model_validate(envelope.payload)

    from sootak.modules.transcription.infrastructure.repositories import (
        SqlAlchemyTranscriptionRepository,
    )

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        await repository.mark_processing(
            transcription_id=payload.transcription_id,
            trace_id=envelope.trace_id,
            event_type="job.processing.started.v1",
            payload={
                "message_id": envelope.message_id,
                "message_type": envelope.type,
                "idempotency_key": envelope.idempotency_key,
                "source_channel": payload.source_channel,
            },
        )


@broker.task(task_name="transcription.chunk.v1")
async def transcription_chunk_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = ChunkPayload.model_validate(envelope.payload)

    from sootak.modules.transcription.infrastructure.repositories import (
        SqlAlchemyTranscriptionRepository,
    )

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        await repository.append_event(
            transcription_id=payload.transcription_id,
            trace_id=envelope.trace_id,
            event_type="chunk.transcription.received.v1",
            payload={
                "chunk_id": payload.chunk_id,
                "chunk_index": payload.chunk_index,
                "chunk_object_key": payload.chunk_object_key,
                "range": [payload.start_sec, payload.end_sec],
            },
        )
