from typing import Any

from sootak.platform.db.session import SessionFactory
from sootak.platform.queue.contracts import MessageEnvelope, PreparePayload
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
            event_type="job.created.v1",
            payload={
                "message_id": envelope.message_id,
                "message_type": envelope.type,
                "idempotency_key": envelope.idempotency_key,
                "source_channel": payload.source_channel,
            },
        )
