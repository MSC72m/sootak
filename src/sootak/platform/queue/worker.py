from typing import Any

from sootak.common.ids import new_id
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
        chunks: list[dict[str, object]] = []
        start = 0.0
        chunk_span = payload.chunk_config.get("target_sec", 25.0)
        for idx in range(3):
            end = start + chunk_span
            chunks.append(
                {
                    "chunk_id": new_id("chk"),
                    "chunk_index": idx,
                    "start_sec": start,
                    "end_sec": end,
                    "chunk_object_key": f"chunks/mock/{payload.transcription_id}/{idx:06d}.wav",
                }
            )
            start = end

        await repository.create_chunks(transcription_id=payload.transcription_id, chunks=chunks)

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

    for chunk in chunks:
        await transcription_chunk_task.kiq(
            {
                "message_id": new_id("msg"),
                "type": "transcription.chunk.v1",
                "occurred_at": envelope.occurred_at,
                "trace_id": envelope.trace_id,
                "idempotency_key": f"transcription.chunk:{chunk['chunk_id']}",
                "payload": {
                    "transcription_id": payload.transcription_id,
                    "chunk_id": chunk["chunk_id"],
                    "chunk_index": chunk["chunk_index"],
                    "chunk_object_key": chunk["chunk_object_key"],
                    "start_sec": chunk["start_sec"],
                    "end_sec": chunk["end_sec"],
                    "language_hint": payload.language_hint,
                },
            }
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
        transcript_raw = f"chunk-{payload.chunk_index}"
        await repository.mark_chunk_done(
            transcription_id=payload.transcription_id,
            chunk_id=payload.chunk_id,
            transcript_raw=transcript_raw,
        )
        await repository.append_event(
            transcription_id=payload.transcription_id,
            trace_id=envelope.trace_id,
            event_type="chunk.transcription.received.v1",
            payload={
                "chunk_id": payload.chunk_id,
                "chunk_index": payload.chunk_index,
                "chunk_object_key": payload.chunk_object_key,
                "range": [payload.start_sec, payload.end_sec],
                "transcript_raw": transcript_raw,
            },
        )
