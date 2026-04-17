"""make upload session transcription nullable

Revision ID: 0004_upload_session_nullable
Revises: 0003_upload_sessions
Create Date: 2026-04-17 20:00:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0004_upload_session_nullable"
down_revision: str | None = "0003_upload_sessions"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "upload_sessions",
        "transcription_id",
        existing_type=sa.String(length=64),
        nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "upload_sessions",
        "transcription_id",
        existing_type=sa.String(length=64),
        nullable=False,
    )
