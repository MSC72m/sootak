from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from sootak.common.ids import new_id


class MessageEnvelope(BaseModel):
    message_id: str
    type: str
    occurred_at: datetime
    trace_id: str
    idempotency_key: str
    payload: dict[str, Any]


class PreparePayload(BaseModel):
    transcription_id: str
    user_id: str
    source_channel: str
    audio_object_key: str
    language_hint: str | None = None
    chunk_config: dict[str, float]


def build_prepare_message(
    *,
    transcription_id: str,
    user_id: str,
    source_channel: str,
    audio_object_key: str,
    language_hint: str | None,
    trace_id: str,
    chunk_config: dict[str, float],
) -> MessageEnvelope:
    payload = PreparePayload(
        transcription_id=transcription_id,
        user_id=user_id,
        source_channel=source_channel,
        audio_object_key=audio_object_key,
        language_hint=language_hint,
        chunk_config=chunk_config,
    )
    return MessageEnvelope(
        message_id=new_id("msg"),
        type="transcription.prepare.v1",
        occurred_at=datetime.now(tz=UTC),
        trace_id=trace_id,
        idempotency_key=f"transcription.prepare:{transcription_id}",
        payload=payload.model_dump(),
    )


class PrepareTaskInput(BaseModel):
    transcription_id: str
    trace_id: str
    idempotency_key: str = Field(min_length=1)
    payload: PreparePayload


class ChunkPayload(BaseModel):
    transcription_id: str
    chunk_id: str
    chunk_index: int
    chunk_object_key: str
    start_sec: float
    end_sec: float
    language_hint: str | None = None


def build_chunk_message(
    *,
    transcription_id: str,
    chunk_id: str,
    chunk_index: int,
    chunk_object_key: str,
    start_sec: float,
    end_sec: float,
    language_hint: str | None,
    trace_id: str,
) -> MessageEnvelope:
    payload = ChunkPayload(
        transcription_id=transcription_id,
        chunk_id=chunk_id,
        chunk_index=chunk_index,
        chunk_object_key=chunk_object_key,
        start_sec=start_sec,
        end_sec=end_sec,
        language_hint=language_hint,
    )
    return MessageEnvelope(
        message_id=new_id("msg"),
        type="transcription.chunk.v1",
        occurred_at=datetime.now(tz=UTC),
        trace_id=trace_id,
        idempotency_key=f"transcription.chunk:{chunk_id}",
        payload=payload.model_dump(),
    )
