"""add canceled_at to transcriptions

Revision ID: 0007_transcription_canceled_at
Revises: 0006_operational_metrics
Create Date: 2026-04-22 10:30:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0007_transcription_canceled_at"
down_revision: str | None = "0006_operational_metrics"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transcriptions",
        sa.Column("canceled_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("transcriptions", "canceled_at")
