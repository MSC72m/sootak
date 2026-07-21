from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from sootak.modules.transcription.domain.enums import (
    ChunkStatus,
    SourceChannel,
    TranscriptionStatus,
    UploadStatus,
)
from sootak.modules.transcription.domain.events import TranscriptionEventType
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.platform.db.base import Base


def _enum_values(enum_cls: Any) -> list[str]:
    return [str(member.value) for member in enum_cls]


class UserModel(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    preferred_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    output_style: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    welcome_credits_granted: Mapped[bool] = mapped_column(Boolean, server_default="false")
    # Billing owns its own metadata (Req 9.3), so ``plans`` is not resolvable from
    # this (app-side) metadata. Keep the column as an opaque reference — the real
    # FK is enforced by the production migration, not the ORM model.
    current_plan_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class TranscriptionModel(Base):
    __tablename__ = "transcriptions"
    __table_args__ = (
        Index("ix_transcriptions_user_created", "user_id", "created_at"),
        Index("ix_transcriptions_status_created", "status", "created_at"),
        Index("ix_transcriptions_updated", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    source_channel: Mapped[SourceChannel] = mapped_column(
        Enum(
            SourceChannel,
            native_enum=False,
            validate_strings=True,
            values_callable=_enum_values,
            length=32,
        )
    )
    status: Mapped[TranscriptionStatus] = mapped_column(
        Enum(
            TranscriptionStatus,
            native_enum=False,
            validate_strings=True,
            values_callable=_enum_values,
            length=32,
        ),
        default=TranscriptionStatus.QUEUED,
    )
    audio_object_key: Mapped[str] = mapped_column(Text())
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    progress_percentage: Mapped[int] = mapped_column(Integer, default=0)
    chunk_total: Mapped[int] = mapped_column(Integer, default=0)
    chunk_done: Mapped[int] = mapped_column(Integer, default=0)
    chunk_failed: Mapped[int] = mapped_column(Integer, default=0)
    assembled_until_chunk: Mapped[int] = mapped_column(Integer, default=-1)
    partial_revision: Mapped[int] = mapped_column(Integer, default=0)
    partial_text: Mapped[str] = mapped_column(Text(), default="")
    raw_complete_text: Mapped[str | None] = mapped_column(Text(), nullable=True)
    cleaned_complete_text: Mapped[str | None] = mapped_column(Text(), nullable=True)
    cleanup_status: Mapped[str | None] = mapped_column(String(32), nullable=True)  # pending/ok/failed
    cleanup_metadata: Mapped[str | None] = mapped_column(Text(), nullable=True)  # JSON
    failure_cause: Mapped[FailureCause | None] = mapped_column(
        Enum(
            FailureCause,
            native_enum=False,
            validate_strings=True,
            values_callable=_enum_values,
            length=64,
        ),
        nullable=True,
    )
    failure_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UploadSessionModel(Base):
    __tablename__ = "upload_sessions"
    __table_args__ = (
        Index("ix_upload_sessions_status_created", "status", "created_at"),
        Index("ix_upload_sessions_transcription_id", "transcription_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    transcription_id: Mapped[str | None] = mapped_column(ForeignKey("transcriptions.id"), nullable=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    source_channel: Mapped[SourceChannel] = mapped_column(
        Enum(
            SourceChannel,
            native_enum=False,
            validate_strings=True,
            values_callable=_enum_values,
            length=32,
        ),
        nullable=False,
    )
    object_key: Mapped[str] = mapped_column(Text(), nullable=False)
    bucket_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    expected_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    multipart_upload_id: Mapped[str] = mapped_column(String(1024), nullable=False)
    total_parts: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_parts: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_bytes: Mapped[int] = mapped_column(Integer, default=0)
    progress_percentage: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[UploadStatus] = mapped_column(
        Enum(
            UploadStatus,
            native_enum=False,
            validate_strings=True,
            values_callable=_enum_values,
            length=32,
        ),
        default=UploadStatus.INITIATED,
    )
    error_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class IdempotencyRecordModel(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (Index("ix_idempotency_scope_key", "scope", "scope_key", unique=True),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    scope: Mapped[str] = mapped_column(String(32))
    scope_key: Mapped[str] = mapped_column(String(255))
    result_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TranscriptionEventModel(Base):
    __tablename__ = "transcription_events"
    __table_args__ = (
        Index("ix_transcription_events_tid_created", "transcription_id", "created_at"),
        Index("ix_transcription_events_type_created", "event_type", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    transcription_id: Mapped[str] = mapped_column(ForeignKey("transcriptions.id"), index=True)
    event_type: Mapped[TranscriptionEventType] = mapped_column(
        Enum(
            TranscriptionEventType,
            native_enum=False,
            validate_strings=True,
            values_callable=_enum_values,
            length=100,
        )
    )
    event_version: Mapped[int] = mapped_column(Integer, default=1)
    payload: Mapped[dict[str, object]] = mapped_column(JSON)
    trace_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TranscriptionChunkModel(Base):
    __tablename__ = "transcription_chunks"
    __table_args__ = (
        Index("ix_tchunks_tid_chunk_index", "transcription_id", "chunk_index", unique=True),
        Index("ix_tchunks_tid_status", "transcription_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    transcription_id: Mapped[str] = mapped_column(ForeignKey("transcriptions.id"), index=True)
    chunk_index: Mapped[int] = mapped_column(Integer)
    status: Mapped[ChunkStatus] = mapped_column(
        Enum(
            ChunkStatus,
            native_enum=False,
            validate_strings=True,
            values_callable=_enum_values,
            length=32,
        ),
        default=ChunkStatus.PENDING,
    )
    core_start_sec: Mapped[float] = mapped_column()
    core_end_sec: Mapped[float] = mapped_column()
    decode_start_sec: Mapped[float] = mapped_column()
    decode_end_sec: Mapped[float] = mapped_column()
    boundary_after: Mapped[str] = mapped_column(String(16))
    chunk_object_key: Mapped[str] = mapped_column(Text())
    transcript_raw: Mapped[str | None] = mapped_column(Text(), nullable=True)
    quality_metadata: Mapped[str | None] = mapped_column(Text(), nullable=True)
    processing_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class TranscriptionPartialRevisionModel(Base):
    __tablename__ = "transcription_partial_revisions"
    __table_args__ = (
        Index("ix_tpartial_revisions_tid_revision", "transcription_id", "revision", unique=True),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    transcription_id: Mapped[str] = mapped_column(ForeignKey("transcriptions.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    assembled_until_chunk: Mapped[int] = mapped_column(Integer, nullable=False, default=-1)
    delta_text: Mapped[str] = mapped_column(Text(), nullable=False, default="")
    full_text: Mapped[str] = mapped_column(Text(), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AsrProviderLimitModel(Base):
    __tablename__ = "asr_provider_limits"

    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    requests_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    tokens_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=500000)
    burst_requests: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class OperationalMetricModel(Base):
    __tablename__ = "operational_metrics"
    __table_args__ = (
        Index("ix_operational_metrics_name_bucket", "metric_name", "bucket_start"),
    )

    metric_name: Mapped[str] = mapped_column(String(128), primary_key=True)
    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    tags_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    tags: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False, default=dict)
    sample_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    sum_value: Mapped[float] = mapped_column(nullable=False, default=0.0)
    min_value: Mapped[float | None] = mapped_column(nullable=True)
    max_value: Mapped[float | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
