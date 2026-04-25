"""add processing_started_at to transcription_chunks

Revision ID: 0008_chunk_processing_started_at
Revises: 0007_transcription_canceled_at
Create Date: 2026-04-25 20:20:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0008_chunk_processing_started_at"
down_revision: str | None = "0007_transcription_canceled_at"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transcription_chunks",
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("transcription_chunks", "processing_started_at")
