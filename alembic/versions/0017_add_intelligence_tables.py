"""add intelligence tables

Revision ID: 0017_add_intelligence_tables
Revises: 0016_seed_default_plans
Create Date: 2026-06-22
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0017_add_intelligence_tables"
down_revision: str | None = "0016_seed_default_plans"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_chats",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("platform_chat_id", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("platform", "platform_chat_id", name="uq_platform_chats_platform_chat"),
    )
    op.create_index("ix_platform_chats_user", "platform_chats", ["user_id"])

    op.create_table(
        "intelligence_runs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("chat_id", sa.String(length=64), nullable=True),
        sa.Column("transcription_id", sa.String(length=64), nullable=False),
        sa.Column("output_type", sa.String(length=32), nullable=False),
        sa.Column("mode", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("credits_estimated", sa.Integer(), server_default="0", nullable=False),
        sa.Column("credits_charged", sa.Integer(), nullable=True),
        sa.Column("billing_event_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("billed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["chat_id"], ["platform_chats.id"]),
        sa.ForeignKeyConstraint(["transcription_id"], ["transcriptions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "transcription_id",
            "output_type",
            "mode",
            name="uq_intelligence_runs_logical_output",
        ),
    )
    op.create_index("ix_intelligence_runs_idempotency", "intelligence_runs", ["idempotency_key"])
    op.create_index("ix_intelligence_runs_status_created", "intelligence_runs", ["status", "created_at"])
    op.create_index(
        "ix_intelligence_runs_transcription",
        "intelligence_runs",
        ["transcription_id", "output_type", "mode"],
    )

    op.create_table(
        "intelligence_outputs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("chat_id", sa.String(length=64), nullable=True),
        sa.Column("transcription_id", sa.String(length=64), nullable=False),
        sa.Column("output_type", sa.String(length=32), nullable=False),
        sa.Column("mode", sa.String(length=64), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["chat_id"], ["platform_chats.id"]),
        sa.ForeignKeyConstraint(["run_id"], ["intelligence_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["transcription_id"], ["transcriptions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", name="uq_intelligence_outputs_run"),
    )
    op.create_index(
        "ix_intelligence_outputs_transcription",
        "intelligence_outputs",
        ["transcription_id", "output_type", "mode"],
    )
    op.create_index("ix_intelligence_outputs_user_created", "intelligence_outputs", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_table("intelligence_outputs")
    op.drop_table("intelligence_runs")
    op.drop_table("platform_chats")
