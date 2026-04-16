"""initial schema

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-04-12 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("preferred_language", sa.String(length=16), nullable=True),
        sa.Column("output_style", sa.String(length=32), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "idempotency_records",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("scope_key", sa.String(length=255), nullable=False),
        sa.Column("result_ref", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_idempotency_scope_key",
        "idempotency_records",
        ["scope", "scope_key"],
        unique=True,
    )

    op.create_table(
        "transcriptions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("source_channel", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("audio_object_key", sa.Text(), nullable=False),
        sa.Column("chunk_total", sa.Integer(), nullable=False),
        sa.Column("chunk_done", sa.Integer(), nullable=False),
        sa.Column("chunk_failed", sa.Integer(), nullable=False),
        sa.Column("assembled_until_chunk", sa.Integer(), nullable=False),
        sa.Column("partial_revision", sa.Integer(), nullable=False),
        sa.Column("partial_text", sa.Text(), nullable=False),
        sa.Column("raw_complete_text", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status in ('uploading','queued','processing','partial_available','completed','failed','canceled')",
            name="ck_transcriptions_status",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_transcriptions_status_created", "transcriptions", ["status", "created_at"], unique=False)
    op.create_index("ix_transcriptions_updated", "transcriptions", ["updated_at"], unique=False)
    op.create_index("ix_transcriptions_user_created", "transcriptions", ["user_id", "created_at"], unique=False)
    op.create_index(op.f("ix_transcriptions_user_id"), "transcriptions", ["user_id"], unique=False)

    op.create_table(
        "transcription_events",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("transcription_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("event_version", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["transcription_id"], ["transcriptions.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_transcription_events_tid_created", "transcription_events", ["transcription_id", "created_at"], unique=False)
    op.create_index("ix_transcription_events_type_created", "transcription_events", ["event_type", "created_at"], unique=False)
    op.create_index(op.f("ix_transcription_events_transcription_id"), "transcription_events", ["transcription_id"], unique=False)

    op.create_table(
        "transcription_chunks",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("transcription_id", sa.String(length=64), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("start_sec", sa.Float(), nullable=False),
        sa.Column("end_sec", sa.Float(), nullable=False),
        sa.Column("chunk_object_key", sa.Text(), nullable=False),
        sa.Column("transcript_raw", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status in ('pending','processing','done','failed','canceled')",
            name="ck_transcription_chunks_status",
        ),
        sa.ForeignKeyConstraint(["transcription_id"], ["transcriptions.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_tchunks_tid_chunk_index", "transcription_chunks", ["transcription_id", "chunk_index"], unique=True)
    op.create_index("ix_tchunks_tid_status", "transcription_chunks", ["transcription_id", "status"], unique=False)
    op.create_index(op.f("ix_transcription_chunks_transcription_id"), "transcription_chunks", ["transcription_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_transcription_chunks_transcription_id"), table_name="transcription_chunks")
    op.drop_index("ix_tchunks_tid_status", table_name="transcription_chunks")
    op.drop_index("ix_tchunks_tid_chunk_index", table_name="transcription_chunks")
    op.drop_table("transcription_chunks")

    op.drop_index(op.f("ix_transcription_events_transcription_id"), table_name="transcription_events")
    op.drop_index("ix_transcription_events_type_created", table_name="transcription_events")
    op.drop_index("ix_transcription_events_tid_created", table_name="transcription_events")
    op.drop_table("transcription_events")

    op.drop_index(op.f("ix_transcriptions_user_id"), table_name="transcriptions")
    op.drop_index("ix_transcriptions_user_created", table_name="transcriptions")
    op.drop_index("ix_transcriptions_updated", table_name="transcriptions")
    op.drop_index("ix_transcriptions_status_created", table_name="transcriptions")
    op.drop_table("transcriptions")

    op.drop_index("ix_idempotency_scope_key", table_name="idempotency_records")
    op.drop_table("idempotency_records")

    op.drop_table("users")
