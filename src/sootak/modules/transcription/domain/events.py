from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sootak.common.ids import new_id
from sootak.modules.transcription.domain.enums import SourceChannel


class TranscriptionEventType(StrEnum):
    JOB_CREATED_V1 = "job.created.v1"
    JOB_PROCESSING_STARTED_V1 = "job.processing.started.v1"
    CHUNK_TRANSCRIPTION_RECEIVED_V1 = "chunk.transcription.received.v1"
    CHUNK_TRANSCRIPTION_FAILED_V1 = "chunk.transcription.failed.v1"
    JOB_CANCELED_V1 = "job.canceled.v1"


@dataclass(slots=True, frozen=True)
class TranscriptionEvent:
    transcription_id: str
    trace_id: str
    event_type: TranscriptionEventType
    payload: dict[str, Any]
    event_version: int = 1

    @classmethod
    def job_created(
        cls,
        *,
        transcription_id: str,
        trace_id: str,
        source_channel: SourceChannel,
        has_language_hint: bool,
        audio_object_key: str,
        upload_id: str,
    ) -> "TranscriptionEvent":
        return cls(
            transcription_id=transcription_id,
            trace_id=trace_id,
            event_type=TranscriptionEventType.JOB_CREATED_V1,
            payload={
                "source_channel": source_channel,
                "has_language_hint": has_language_hint,
                "audio_object_key": audio_object_key,
                "upload_id": upload_id,
            },
        )

    @classmethod
    def job_processing_started(
        cls,
        *,
        transcription_id: str,
        trace_id: str,
        message_id: str,
        message_type: str,
        idempotency_key: str,
        source_channel: SourceChannel,
        manifest_object_key: str,
        analysis_object_key: str,
        chunk_total: int,
    ) -> "TranscriptionEvent":
        return cls(
            transcription_id=transcription_id,
            trace_id=trace_id,
            event_type=TranscriptionEventType.JOB_PROCESSING_STARTED_V1,
            payload={
                "message_id": message_id,
                "message_type": message_type,
                "idempotency_key": idempotency_key,
                "source_channel": source_channel,
                "manifest_object_key": manifest_object_key,
                "analysis_object_key": analysis_object_key,
                "chunk_total": chunk_total,
            },
        )

    @classmethod
    def chunk_transcription_received(
        cls,
        *,
        transcription_id: str,
        trace_id: str,
        chunk_id: str,
        chunk_index: int,
        chunk_object_key: str,
        core_start_sec: float,
        core_end_sec: float,
        decode_start_sec: float,
        decode_end_sec: float,
        boundary_after: str,
        transcript_raw: str,
    ) -> "TranscriptionEvent":
        return cls(
            transcription_id=transcription_id,
            trace_id=trace_id,
            event_type=TranscriptionEventType.CHUNK_TRANSCRIPTION_RECEIVED_V1,
            payload={
                "chunk_id": chunk_id,
                "chunk_index": chunk_index,
                "chunk_object_key": chunk_object_key,
                "core_range": [core_start_sec, core_end_sec],
                "decode_range": [decode_start_sec, decode_end_sec],
                "boundary_after": boundary_after,
                "transcript_raw": transcript_raw,
            },
        )

    @classmethod
    def chunk_transcription_failed(
        cls,
        *,
        transcription_id: str,
        trace_id: str,
        chunk_id: str,
        chunk_index: int,
        chunk_object_key: str,
        error: str,
    ) -> "TranscriptionEvent":
        return cls(
            transcription_id=transcription_id,
            trace_id=trace_id,
            event_type=TranscriptionEventType.CHUNK_TRANSCRIPTION_FAILED_V1,
            payload={
                "chunk_id": chunk_id,
                "chunk_index": chunk_index,
                "chunk_object_key": chunk_object_key,
                "error": error,
            },
        )

    @classmethod
    def job_canceled(
        cls,
        *,
        transcription_id: str,
        trace_id: str,
        source: str,
        reason: str,
    ) -> "TranscriptionEvent":
        return cls(
            transcription_id=transcription_id,
            trace_id=trace_id,
            event_type=TranscriptionEventType.JOB_CANCELED_V1,
            payload={
                "source": source,
                "reason": reason,
            },
        )


@dataclass(slots=True, frozen=True)
class QueueMessageEnvelope:
    message_id: str
    message_type: str
    occurred_at: datetime
    trace_id: str
    idempotency_key: str
    payload: dict[str, Any]

    @classmethod
    def new(
        cls,
        *,
        message_type: str,
        trace_id: str,
        idempotency_key: str,
        payload: dict[str, Any],
    ) -> "QueueMessageEnvelope":
        return cls(
            message_id=new_id("msg"),
            message_type=message_type,
            occurred_at=datetime.now(tz=UTC),
            trace_id=trace_id,
            idempotency_key=idempotency_key,
            payload=payload,
        )
