"""Add immutable usage-cost ledger for pricing and margin analysis.

Revision ID: 0024_usage_cost
Revises: 0023_chunk_ownership
Create Date: 2026-07-21

This migration adds a durable audit ledger capturing per-operation provider
costs, token usage, storage consumption, and FX conversion. Unlike the
approximate operational_metrics bucket table, usage_cost_records are
immutable (append-only, no updates), keyed by idempotency_key, and capture
the actual invoice-grade inputs needed for tier pricing and margin reporting.

The table captures:
- Transcription: provider/model, audio seconds, ASR request count, retries,
  latency, estimated tokens, storage bytes (from S3 object size).
- AI features: provider/model, input tokens, output tokens, estimated cost.
- Payments: amount paid, gateway fees, credits purchased, currency conversion.

Foreign keys are intentionally NOT enforced (soft references) to avoid
constraining production data - missing references are handled at query time.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0024_usage_cost"
down_revision: str | None = "0023_chunk_ownership"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "usage_cost_records",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False, unique=True),
        sa.Column("user_id", sa.String(length=64), nullable=False, index=True),
        # Feature type: transcription, ai_summary, ai_translation, ai_tasks, ai_chapters, payment, storage
        sa.Column("feature_type", sa.String(length=32), nullable=False),
        # Provider: openai, cohere, azure, silero, local-whisper, etc.
        sa.Column("provider", sa.String(length=64), nullable=False),
        # Model identifier: gpt-4o-mini, whisper-1, Command-R+, etc.
        sa.Column("model", sa.String(length=128), nullable=False),
        # Reference to the job/transaction (transcription_id, run_id, transaction_id)
        sa.Column("reference_id", sa.String(length=128), nullable=True, index=True),
        # Usage quantities
        sa.Column("audio_duration_sec", sa.Float(), nullable=True),
        sa.Column("asr_request_count", sa.Integer(), nullable=True),
        sa.Column("asr_retry_count", sa.Integer(), nullable=True),
        sa.Column("asr_latency_ms", sa.Float(), nullable=True),
        sa.Column("estimated_tokens", sa.Integer(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        # Storage (bytes retained in S3)
        sa.Column("storage_bytes", sa.BigInteger(), nullable=True),
        sa.Column("storage_retention_days", sa.Float(), nullable=True),
        # Network egress (bytes sent to client)
        sa.Column("egress_bytes", sa.BigInteger(), nullable=True),
        # Provider cost in provider's currency
        sa.Column("provider_cost", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("provider_currency", sa.String(length=3), nullable=True),
        # Converted cost in Toman (IRR)
        sa.Column("cost_toman", sa.Numeric(precision=12, scale=2), nullable=True),
        # FX rate used (provider_currency -> IRT)
        sa.Column("fx_rate", sa.Numeric(precision=14, scale=8), nullable=True),
        # Credits charged to user (if any)
        sa.Column("credits_charged", sa.Integer(), nullable=True),
        # Payment details (for payment records)
        sa.Column("payment_amount_toman", sa.Integer(), nullable=True),
        sa.Column("payment_gateway_fee_toman", sa.Integer(), nullable=True),
        sa.Column("credits_purchased", sa.Integer(), nullable=True),
        # Infrastructure cost allocation (worker CPU seconds, queue time)
        sa.Column("worker_cpu_sec", sa.Float(), nullable=True),
        sa.Column("queue_wait_sec", sa.Float(), nullable=True),
        # Metadata
        sa.Column("extra_data", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_usage_cost_user_created", "usage_cost_records", ["user_id", "created_at"])
    op.create_index("ix_usage_cost_feature_created", "usage_cost_records", ["feature_type", "created_at"])
    op.create_index("ix_usage_cost_provider_created", "usage_cost_records", ["provider", "created_at"])

    # Add provider pricing columns to plans (snapshot at purchase time)
    op.add_column("plans", sa.Column("asr_cost_per_minute", sa.Numeric(precision=8, scale=4), nullable=True))
    op.add_column("plans", sa.Column("ai_cost_per_1k_input_tokens", sa.Numeric(precision=8, scale=4), nullable=True))
    op.add_column("plans", sa.Column("ai_cost_per_1k_output_tokens", sa.Numeric(precision=8, scale=4), nullable=True))
    op.add_column("plans", sa.Column("storage_cost_per_gb_day", sa.Numeric(precision=8, scale=4), nullable=True))
    op.add_column("plans", sa.Column("egress_cost_per_gb", sa.Numeric(precision=8, scale=4), nullable=True))

    # Add FX rate configuration table (admin-managed)
    op.create_table(
        "fx_rates",
        sa.Column("currency_code", sa.String(length=3), primary_key=True),
        sa.Column("rate_to_irr", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
        sa.Column("source", sa.String(length=32), nullable=True),  # manual, api, cached
    )
    # Seed default IRR rate (1:1 for Toman)
    op.execute("INSERT INTO fx_rates (currency_code, rate_to_irr, source) VALUES ('IRR', 1.0, 'manual')")


def downgrade() -> None:
    op.drop_table("fx_rates")
    op.drop_column("plans", "egress_cost_per_gb")
    op.drop_column("plans", "storage_cost_per_gb_day")
    op.drop_column("plans", "ai_cost_per_1k_output_tokens")
    op.drop_column("plans", "ai_cost_per_1k_input_tokens")
    op.drop_column("plans", "asr_cost_per_minute")
    op.drop_index("ix_usage_cost_provider_created")
    op.drop_index("ix_usage_cost_feature_created")
    op.drop_index("ix_usage_cost_user_created")
    op.drop_table("usage_cost_records")
