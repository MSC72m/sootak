from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from sootak.common.contracts import utcnow
from sootak.common.ids import new_id
from sootak.modules.clients.base.contracts import RequestStage
from sootak.modules.intelligence.domain.enums import IntelligenceOutputType
from sootak.modules.transcription.domain.enums import SourceChannel


class MessageType(StrEnum):
    TRANSCRIPTION_PREPARE_V1 = "transcription.prepare.v1"
    TRANSCRIPTION_CHUNK_V2 = "transcription.chunk.v2"
    TRANSCRIPTION_CLEANUP_V1 = "transcription.cleanup.v1"
    ADAPTER_BALE_ORCHESTRATE_V1 = "adapter.bale.orchestrate.v1"
    ADAPTER_BALE_DELIVERY_V1 = "adapter.bale.delivery.v1"
    ADAPTER_BALE_MEDIA_INGEST_V1 = "adapter.bale.media.ingest.v1"
    ADAPTER_TELEGRAM_ORCHESTRATE_V1 = "adapter.telegram.orchestrate.v1"
    ADAPTER_TELEGRAM_DELIVERY_V1 = "adapter.telegram.delivery.v1"
    ADAPTER_TELEGRAM_MEDIA_INGEST_V1 = "adapter.telegram.media.ingest.v1"
    # Short aliases (same values) for callers that use the TELEGRAM_* names.
    TELEGRAM_ORCHESTRATE_V1 = "adapter.telegram.orchestrate.v1"
    TELEGRAM_DELIVERY_V1 = "adapter.telegram.delivery.v1"
    TELEGRAM_MEDIA_INGEST_V1 = "adapter.telegram.media.ingest.v1"
    INTELLIGENCE_RUN_V1 = "intelligence.run.v1"


class MessageEnvelope(BaseModel):
    message_id: str
    type: MessageType
    occurred_at: datetime
    trace_id: str
    idempotency_key: str
    payload: dict[str, Any]

    @classmethod
    def new(
        cls,
        *,
        message_type: MessageType,
        trace_id: str,
        idempotency_key: str,
        payload: BaseModel,
        json_mode: bool = False,
    ) -> "MessageEnvelope":
        return cls(
            message_id=new_id("msg"),
            type=message_type,
            occurred_at=utcnow(),
            trace_id=trace_id,
            idempotency_key=idempotency_key,
            payload=payload.model_dump(mode="json") if json_mode else payload.model_dump(),
        )


class PreparePayload(BaseModel):
    transcription_id: str
    user_id: str
    source_channel: SourceChannel
    audio_object_key: str
    language_hint: str | None = None
    chunk_config: dict[str, float]


def build_prepare_message(
    *,
    transcription_id: str,
    user_id: str,
    source_channel: SourceChannel,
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
    return MessageEnvelope.new(
        message_type=MessageType.TRANSCRIPTION_PREPARE_V1,
        trace_id=trace_id,
        idempotency_key=f"transcription.prepare:{transcription_id}",
        payload=payload,
    )


class ChunkPayload(BaseModel):
    transcription_id: str
    chunk_id: str
    chunk_index: int
    chunk_object_key: str
    core_start_sec: float
    core_end_sec: float
    decode_start_sec: float
    decode_end_sec: float
    boundary_after: str
    language_hint: str | None = None


class CleanupPayload(BaseModel):
    transcription_id: str
    language_hint: str | None = None


def build_cleanup_message(
    *,
    transcription_id: str,
    language_hint: str | None,
    trace_id: str,
) -> MessageEnvelope:
    payload = CleanupPayload(
        transcription_id=transcription_id,
        language_hint=language_hint,
    )
    return MessageEnvelope.new(
        message_type=MessageType.TRANSCRIPTION_CLEANUP_V1,
        trace_id=trace_id,
        idempotency_key=f"transcription.cleanup:{transcription_id}",
        payload=payload,
    )

class AdapterOrchestratePayload(BaseModel):
    transcription_id: str
    chat_id: str
    force: bool = False


AdapterBaleOrchestratePayload = AdapterOrchestratePayload
AdapterTelegramOrchestratePayload = AdapterOrchestratePayload

class AdapterDeliveryPayload(BaseModel):
    transcription_id: str
    chat_id: str
    stage: RequestStage
    progress_percentage: int
    chunk_total: int
    chunk_done: int
    chunk_failed: int
    partial_preview: str | None = None
    updated_at_iso: str
    force: bool = False


AdapterBaleDeliveryPayload = AdapterDeliveryPayload
AdapterTelegramDeliveryPayload = AdapterDeliveryPayload

class AdapterMediaIngestPayload(BaseModel):
    chat_id: str
    file_id: str
    filename: str
    file_size_bytes: int


AdapterBaleMediaIngestPayload = AdapterMediaIngestPayload
AdapterTelegramMediaIngestPayload = AdapterMediaIngestPayload




class IntelligenceRunPayload(BaseModel):
    ai_run_id: str
    transcription_id: str
    user_id: str
    output_type: IntelligenceOutputType
    mode: str


def build_intelligence_run_message(
    *,
    ai_run_id: str,
    transcription_id: str,
    user_id: str,
    output_type: IntelligenceOutputType,
    mode: str,
    trace_id: str,
) -> MessageEnvelope:
    payload = IntelligenceRunPayload(
        ai_run_id=ai_run_id,
        transcription_id=transcription_id,
        user_id=user_id,
        output_type=output_type,
        mode=mode,
    )
    return MessageEnvelope.new(
        message_type=MessageType.INTELLIGENCE_RUN_V1,
        trace_id=trace_id,
        idempotency_key=f"intelligence.run:{ai_run_id}",
        payload=payload,
        json_mode=True,
    )

def build_adapter_bale_orchestrate_message(
    *,
    transcription_id: str,
    chat_id: str,
    trace_id: str,
    force: bool = False,
) -> MessageEnvelope:
    payload = AdapterBaleOrchestratePayload(
        transcription_id=transcription_id,
        chat_id=chat_id,
        force=force,
    )
    return MessageEnvelope.new(
        message_type=MessageType.ADAPTER_BALE_ORCHESTRATE_V1,
        trace_id=trace_id,
        idempotency_key=f"adapter.bale.orchestrate:{transcription_id}:{chat_id}",
        payload=payload,
    )

def build_adapter_bale_media_ingest_message(
    *,
    chat_id: str,
    file_id: str,
    filename: str,
    file_size_bytes: int,
    trace_id: str,
) -> MessageEnvelope:
    payload = AdapterBaleMediaIngestPayload(
        chat_id=chat_id,
        file_id=file_id,
        filename=filename,
        file_size_bytes=file_size_bytes,
    )
    return MessageEnvelope.new(
        message_type=MessageType.ADAPTER_BALE_MEDIA_INGEST_V1,
        trace_id=trace_id,
        idempotency_key=f"adapter.bale.media.ingest:{chat_id}:{file_id}",
        payload=payload,
    )

def build_adapter_bale_delivery_message(
    *,
    transcription_id: str,
    chat_id: str,
    stage: RequestStage,
    progress_percentage: int,
    chunk_total: int,
    chunk_done: int,
    chunk_failed: int,
    partial_preview: str | None,
    updated_at_iso: str,
    trace_id: str,
    force: bool = False,
) -> MessageEnvelope:
    payload = AdapterBaleDeliveryPayload(
        transcription_id=transcription_id,
        chat_id=chat_id,
        stage=stage,
        progress_percentage=progress_percentage,
        chunk_total=chunk_total,
        chunk_done=chunk_done,
        chunk_failed=chunk_failed,
        partial_preview=partial_preview,
        updated_at_iso=updated_at_iso,
        force=force,
    )
    return MessageEnvelope.new(
        message_type=MessageType.ADAPTER_BALE_DELIVERY_V1,
        trace_id=trace_id,
        idempotency_key=(
            f"adapter.bale.delivery:{transcription_id}:{stage}:"
            f"{progress_percentage}:{chunk_done}:{chunk_failed}"
        ),
        payload=payload,
    )

def build_adapter_telegram_orchestrate_message(
    *,
    transcription_id: str,
    chat_id: str,
    trace_id: str,
    force: bool = False,
) -> MessageEnvelope:
    payload = AdapterTelegramOrchestratePayload(
        transcription_id=transcription_id,
        chat_id=chat_id,
        force=force,
    )
    return MessageEnvelope.new(
        message_type=MessageType.ADAPTER_TELEGRAM_ORCHESTRATE_V1,
        trace_id=trace_id,
        idempotency_key=f"adapter.telegram.orchestrate:{transcription_id}:{chat_id}",
        payload=payload,
    )

def build_adapter_telegram_media_ingest_message(
    *,
    chat_id: str,
    file_id: str,
    filename: str,
    file_size_bytes: int,
    trace_id: str,
) -> MessageEnvelope:
    payload = AdapterTelegramMediaIngestPayload(
        chat_id=chat_id,
        file_id=file_id,
        filename=filename,
        file_size_bytes=file_size_bytes,
    )
    return MessageEnvelope.new(
        message_type=MessageType.ADAPTER_TELEGRAM_MEDIA_INGEST_V1,
        trace_id=trace_id,
        idempotency_key=f"adapter.telegram.media.ingest:{chat_id}:{file_id}",
        payload=payload,
    )

def build_adapter_telegram_delivery_message(
    *,
    transcription_id: str,
    chat_id: str,
    stage: RequestStage,
    progress_percentage: int,
    chunk_total: int,
    chunk_done: int,
    chunk_failed: int,
    partial_preview: str | None,
    updated_at_iso: str,
    trace_id: str,
    force: bool = False,
) -> MessageEnvelope:
    payload = AdapterTelegramDeliveryPayload(
        transcription_id=transcription_id,
        chat_id=chat_id,
        stage=stage,
        progress_percentage=progress_percentage,
        chunk_total=chunk_total,
        chunk_done=chunk_done,
        chunk_failed=chunk_failed,
        partial_preview=partial_preview,
        updated_at_iso=updated_at_iso,
        force=force,
    )
    return MessageEnvelope.new(
        message_type=MessageType.ADAPTER_TELEGRAM_DELIVERY_V1,
        trace_id=trace_id,
        idempotency_key=(
            f"adapter.telegram.delivery:{transcription_id}:{stage}:"
            f"{progress_percentage}:{chunk_done}:{chunk_failed}"
        ),
        payload=payload,
    )

def build_chunk_message(
    *,
    transcription_id: str,
    chunk_id: str,
    chunk_index: int,
    chunk_object_key: str,
    core_start_sec: float,
    core_end_sec: float,
    decode_start_sec: float,
    decode_end_sec: float,
    boundary_after: str,
    language_hint: str | None,
    trace_id: str,
) -> MessageEnvelope:
    payload = ChunkPayload(
        transcription_id=transcription_id,
        chunk_id=chunk_id,
        chunk_index=chunk_index,
        chunk_object_key=chunk_object_key,
        core_start_sec=core_start_sec,
        core_end_sec=core_end_sec,
        decode_start_sec=decode_start_sec,
        decode_end_sec=decode_end_sec,
        boundary_after=boundary_after,
        language_hint=language_hint,
    )
    return MessageEnvelope.new(
        message_type=MessageType.TRANSCRIPTION_CHUNK_V2,
        trace_id=trace_id,
        idempotency_key=f"transcription.chunk:{chunk_id}",
        payload=payload,
    )
