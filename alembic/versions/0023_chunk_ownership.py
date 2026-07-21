"""replace ambiguous chunk ranges with explicit ownership ranges

Revision ID: 0023_chunk_ownership
Revises: 0022_cleanup_metadata
Create Date: 2026-07-21
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0023_chunk_ownership"
down_revision: str | None = "0022_cleanup_metadata"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "transcription_chunks",
        "start_sec",
        new_column_name="core_start_sec",
    )
    op.alter_column(
        "transcription_chunks",
        "end_sec",
        new_column_name="core_end_sec",
    )
    op.add_column(
        "transcription_chunks",
        sa.Column("decode_start_sec", sa.Float(), nullable=True),
    )
    op.add_column(
        "transcription_chunks",
        sa.Column("decode_end_sec", sa.Float(), nullable=True),
    )
    op.add_column(
        "transcription_chunks",
        sa.Column("boundary_after", sa.String(length=16), nullable=True),
    )
    op.execute(
        """
        UPDATE transcription_chunks
        SET decode_start_sec = core_start_sec,
            decode_end_sec = core_end_sec,
            boundary_after = 'silero_gap'
        """
    )
    op.alter_column("transcription_chunks", "decode_start_sec", nullable=False)
    op.alter_column("transcription_chunks", "decode_end_sec", nullable=False)
    op.alter_column("transcription_chunks", "boundary_after", nullable=False)


def downgrade() -> None:
    op.alter_column(
        "transcription_chunks",
        "core_start_sec",
        new_column_name="start_sec",
    )
    op.alter_column(
        "transcription_chunks",
        "core_end_sec",
        new_column_name="end_sec",
    )
    op.drop_column("transcription_chunks", "boundary_after")
    op.drop_column("transcription_chunks", "decode_end_sec")
    op.drop_column("transcription_chunks", "decode_start_sec")
