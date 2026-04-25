"""add transcription partial revisions

Revision ID: 0009_partial_revisions
Revises: 0008_chunk_processing_started_at
Create Date: 2026-04-25 17:30:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0009_partial_revisions"
down_revision: str | None = "0008_chunk_processing_started_at"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "transcription_partial_revisions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("transcription_id", sa.String(length=64), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("assembled_until_chunk", sa.Integer(), nullable=False, server_default=sa.text("-1")),
        sa.Column("delta_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("full_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["transcription_id"], ["transcriptions.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_tpartial_revisions_tid_revision",
        "transcription_partial_revisions",
        ["transcription_id", "revision"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_tpartial_revisions_tid_revision", table_name="transcription_partial_revisions")
    op.drop_table("transcription_partial_revisions")
