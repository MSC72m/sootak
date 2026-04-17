"""add asr provider limits table

Revision ID: 0005_asr_provider_limits
Revises: 0004_upload_session_nullable
Create Date: 2026-04-17 22:00:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0005_asr_provider_limits"
down_revision: str | None = "0004_upload_session_nullable"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "asr_provider_limits",
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("requests_per_minute", sa.Integer(), nullable=False, server_default="500"),
        sa.Column("tokens_per_minute", sa.Integer(), nullable=False, server_default="500000"),
        sa.Column("burst_requests", sa.Integer(), nullable=False, server_default="20"),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("provider"),
    )


def downgrade() -> None:
    op.drop_table("asr_provider_limits")
