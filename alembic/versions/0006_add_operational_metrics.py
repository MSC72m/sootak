"""add operational metrics table

Revision ID: 0006_operational_metrics
Revises: 0005_asr_provider_limits
Create Date: 2026-04-17 23:10:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0006_operational_metrics"
down_revision: str | None = "0005_asr_provider_limits"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "operational_metrics",
        sa.Column("metric_name", sa.String(length=128), nullable=False),
        sa.Column("bucket_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tags_hash", sa.String(length=64), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("sample_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("sum_value", sa.Float(), nullable=False, server_default="0"),
        sa.Column("min_value", sa.Float(), nullable=True),
        sa.Column("max_value", sa.Float(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("metric_name", "bucket_start", "tags_hash"),
    )
    op.create_index(
        "ix_operational_metrics_name_bucket",
        "operational_metrics",
        ["metric_name", "bucket_start"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_operational_metrics_name_bucket", table_name="operational_metrics")
    op.drop_table("operational_metrics")
