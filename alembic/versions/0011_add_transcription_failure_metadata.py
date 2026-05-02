"""add transcription failure metadata

Revision ID: 0011_add_transcription_failure_metadata
Revises: 0010_widen_multipart_upload_id
Create Date: 2026-05-02
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0011_add_transcription_failure_metadata"
down_revision: str | None = "0010_widen_multipart_upload_id"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transcriptions",
        sa.Column("failure_cause", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "transcriptions",
        sa.Column("failure_message", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("transcriptions", "failure_message")
    op.drop_column("transcriptions", "failure_cause")
