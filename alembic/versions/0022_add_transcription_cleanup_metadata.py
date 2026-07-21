"""add transcription cleanup and chunk quality metadata

Revision ID: 0022_cleanup_metadata
Revises: 0021_canonicalize_plan_catalog
Create Date: 2026-07-21
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0022_cleanup_metadata"
down_revision: str | None = "0021_canonicalize_plan_catalog"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transcriptions",
        sa.Column("cleaned_complete_text", sa.Text(), nullable=True),
    )
    op.add_column(
        "transcriptions",
        sa.Column("cleanup_status", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "transcriptions",
        sa.Column("cleanup_metadata", sa.Text(), nullable=True),
    )
    op.add_column(
        "transcription_chunks",
        sa.Column("quality_metadata", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("transcription_chunks", "quality_metadata")
    op.drop_column("transcriptions", "cleanup_metadata")
    op.drop_column("transcriptions", "cleanup_status")
    op.drop_column("transcriptions", "cleaned_complete_text")
