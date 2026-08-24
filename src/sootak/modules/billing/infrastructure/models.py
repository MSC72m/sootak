"""SQLAlchemy models for billing module."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sootak.modules.billing.infrastructure.base import BillingBase


def _enum_values(enum_cls: Any) -> list[str]:
    """Extract enum values for SQLAlchemy Enum type."""
    return [str(member.value) for member in enum_cls]


class PlanModel(BillingBase):
    """SQLAlchemy model for subscription plans."""

    __tablename__ = "plans"
    __table_args__ = (
        Index("idx_plans_tier", "tier"),
        Index("idx_plans_active", "is_active"),
        CheckConstraint("tier IN ('basic', 'pro', 'enterprise')", name="plans_tier_check"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    name_fa: Mapped[str] = mapped_column(Text, nullable=False)
    tier: Mapped[str] = mapped_column(Text, nullable=False)
    credits: Mapped[int] = mapped_column(Integer, nullable=False)
    price_toman: Mapped[int] = mapped_column(Integer, nullable=False)
    validity_period_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # Provider cost benchmarks (snapshot at plan creation, for margin calculation)
    asr_cost_per_minute: Mapped[float | None] = mapped_column(Numeric(precision=8, scale=4), nullable=True)
    ai_cost_per_1k_input_tokens: Mapped[float | None] = mapped_column(Numeric(precision=8, scale=4), nullable=True)
    ai_cost_per_1k_output_tokens: Mapped[float | None] = mapped_column(Numeric(precision=8, scale=4), nullable=True)
    storage_cost_per_gb_day: Mapped[float | None] = mapped_column(Numeric(precision=8, scale=4), nullable=True)
    egress_cost_per_gb: Mapped[float | None] = mapped_column(Numeric(precision=8, scale=4), nullable=True)


class SubscriptionModel(BillingBase):
    """SQLAlchemy model for user subscriptions."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        Index("idx_subscriptions_user", "user_id", "status"),
        Index(
            "idx_subscriptions_expires",
            "expires_at",
            postgresql_where="expires_at IS NOT NULL",
        ),
        Index(
            "idx_subscriptions_grace",
            "grace_period_until",
            postgresql_where="grace_period_until IS NOT NULL",
        ),
        CheckConstraint(
            "status IN ('active', 'expired', 'grace_period', 'canceled')",
            name="subscriptions_status_check",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id"), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    grace_period_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class CreditBalanceModel(BillingBase):
    """SQLAlchemy model for user credit balances."""

    __tablename__ = "credit_balances"
    __table_args__ = (
        Index("idx_credit_balances_updated", "updated_at"),
        CheckConstraint("total_credits >= 0", name="credit_balances_total_check"),
        CheckConstraint("reserved_credits >= 0", name="credit_balances_reserved_check"),
        # Invariant: available credits (total - reserved) may never go negative.
        CheckConstraint(
            "total_credits - reserved_credits >= 0",
            name="credit_balances_available_check",
        ),
    )

    user_id: Mapped[str] = mapped_column(
        Text, primary_key=True
    )
    total_credits: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    reserved_credits: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # Optimistic-concurrency guard: bumped on every balance mutation.
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_deduction_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_addition_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class CreditLedgerModel(BillingBase):
    """SQLAlchemy model for credit ledger (append-only audit log)."""

    __tablename__ = "credit_ledger"
    __table_args__ = (
        Index("idx_credit_ledger_idempotency", "idempotency_key", unique=True),
        Index("idx_credit_ledger_user_created", "user_id", "created_at"),
        Index("idx_credit_ledger_reference", "reference_id"),
        CheckConstraint(
            "transaction_type IN ('addition', 'deduction')",
            name="credit_ledger_type_check",
        ),
        CheckConstraint("amount > 0", name="credit_ledger_amount_check"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    transaction_type: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    reference_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    extra_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True, name="metadata")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class CreditExpirationModel(BillingBase):
    """SQLAlchemy model for credit expiration tracking (FIFO)."""

    __tablename__ = "credit_expirations"
    __table_args__ = (
        Index(
            "idx_credit_expirations_user_expires",
            "user_id",
            "expires_at",
            postgresql_where="NOT is_expired",
        ),
        Index(
            "idx_credit_expirations_expires",
            "expires_at",
            postgresql_where="NOT is_expired",
        ),
        CheckConstraint("credits > 0", name="credit_expirations_credits_check"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    credits: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_expired: Mapped[bool] = mapped_column(Boolean, server_default="false")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class CreditReservationModel(BillingBase):
    """SQLAlchemy model for pre-paid credit reservations (reserve/settle/release)."""

    __tablename__ = "credit_reservations"
    __table_args__ = (
        # Idempotency: a reservation id maps to exactly one reservation row.
        Index("idx_credit_reservations_idempotency", "idempotency_key", unique=True),
        Index("idx_credit_reservations_user", "user_id", "created_at"),
        Index("idx_credit_reservations_reference", "reference_id"),
        CheckConstraint("amount_reserved > 0", name="credit_reservations_amount_check"),
        CheckConstraint(
            "state IN ('held', 'settled', 'released')",
            name="credit_reservations_state_check",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    amount_reserved: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default="held")
    reference_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TransactionModel(BillingBase):
    """SQLAlchemy model for payment transactions."""

    __tablename__ = "transactions"
    __table_args__ = (
        Index("idx_transactions_user_created", "user_id", "created_at"),
        Index("idx_transactions_status", "status", "created_at"),
        Index("idx_transactions_gateway_id", "payment_gateway_id"),
        Index("idx_transactions_ref_id", "ref_id"),
        # Backstop against the initiate TOCTOU: at most ONE live subscription
        # checkout per (user, plan). Two concurrent initiates would otherwise
        # create two payable invoices; paying both double-charges the user.
        Index(
            "uq_transactions_active_plan_purchase",
            "user_id",
            "plan_id",
            unique=True,
            postgresql_where=text("type = 'subscription' AND status IN ('initiated', 'pending')"),
        ),
        CheckConstraint("type IN ('subscription', 'top_up')", name="transactions_type_check"),
        CheckConstraint(
            "payment_method IN ('zarinpal', 'bale_wallet')",
            name="transactions_payment_method_check",
        ),
        CheckConstraint(
            "status IN ('initiated', 'pending', 'completed', 'failed', 'refunded')",
            name="transactions_status_check",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    plan_id: Mapped[str | None] = mapped_column(ForeignKey("plans.id"), nullable=True)
    amount_toman: Mapped[int] = mapped_column(Integer, nullable=False)
    credits_added: Mapped[int] = mapped_column(Integer, nullable=False)
    payment_method: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    payment_gateway_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Gateway-issued receipt/reference id (e.g. Zarinpal verify ref_id). Persisted
    # as a first-class column for receipts/reconciliation (BUG-14, Req 6.5) rather
    # than surviving only inside the payment_gateway_response JSON blob.
    ref_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    payment_gateway_response: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AuthTokenModel(BillingBase):
    """SQLAlchemy model for authentication tokens."""

    __tablename__ = "auth_tokens"
    __table_args__ = (
        Index("idx_auth_tokens_hash", "token_hash", unique=True),
        Index("idx_auth_tokens_user", "user_id", "expires_at"),
        Index("idx_auth_tokens_expires", "expires_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class UsageEventModel(BillingBase):
    """SQLAlchemy model for usage events."""

    __tablename__ = "usage_events"
    __table_args__ = (
        Index("idx_usage_events_processed", "processed", "created_at"),
        Index("idx_usage_events_user", "user_id", "created_at"),
        Index("idx_usage_events_transcription", "transcription_id"),
        CheckConstraint(
            "event_type IN ('transcription', 'ai_feature')",
            name="usage_events_type_check",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    transcription_id: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    duration_sec: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    feature_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    credits_deducted: Mapped[int] = mapped_column(Integer, nullable=False)
    processed: Mapped[bool] = mapped_column(Boolean, server_default="false")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UsageCostRecordModel(BillingBase):
    """SQLAlchemy model for immutable usage-cost ledger.

    Append-only audit trail capturing per-operation provider costs, token
    usage, storage, and FX conversion for pricing and margin analysis.
    Unlike operational_metrics (approximate buckets), this table is
    idempotent-keyed, immutable, and captures invoice-grade inputs.
    """

    __tablename__ = "usage_cost_records"
    __table_args__ = (
        Index("ix_usage_cost_user_created", "user_id", "created_at"),
        Index("ix_usage_cost_feature_created", "feature_type", "created_at"),
        Index("ix_usage_cost_provider_created", "provider", "created_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    user_id: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    # Feature type: transcription, ai_summary, ai_translation, ai_tasks, ai_chapters, payment, storage
    feature_type: Mapped[str] = mapped_column(Text, nullable=False)
    # Provider: openai, cohere, azure, silero, local-whisper, etc.
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    # Model identifier: gpt-4o-mini, whisper-1, Command-R+, etc.
    model: Mapped[str] = mapped_column(Text, nullable=False)
    # Reference to the job/transaction (transcription_id, run_id, transaction_id)
    reference_id: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)

    # Usage quantities
    audio_duration_sec: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    asr_request_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    asr_retry_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    asr_latency_ms: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    estimated_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Storage (bytes retained in S3)
    storage_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    storage_retention_days: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    # Network egress (bytes sent to client)
    egress_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    # Provider cost in provider's currency
    provider_cost: Mapped[float | None] = mapped_column(Numeric(precision=12, scale=6), nullable=True)
    provider_currency: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Converted cost in Toman (IRR)
    cost_toman: Mapped[float | None] = mapped_column(Numeric(precision=12, scale=2), nullable=True)
    # FX rate used (provider_currency -> IRT)
    fx_rate: Mapped[float | None] = mapped_column(Numeric(precision=14, scale=8), nullable=True)

    # Credits charged to user (if any)
    credits_charged: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Payment details (for payment records)
    payment_amount_toman: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payment_gateway_fee_toman: Mapped[int | None] = mapped_column(Integer, nullable=True)
    credits_purchased: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Infrastructure cost allocation (worker CPU seconds, queue time)
    worker_cpu_sec: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    queue_wait_sec: Mapped[float | None] = mapped_column(Numeric, nullable=True)

    # Metadata
    extra_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FxRateModel(BillingBase):
    """SQLAlchemy model for FX rates (admin-managed, cached)."""

    __tablename__ = "fx_rates"

    currency_code: Mapped[str] = mapped_column(Text, primary_key=True)
    rate_to_irr: Mapped[float] = mapped_column(Numeric(precision=14, scale=2), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    source: Mapped[str | None] = mapped_column(Text, nullable=True)  # manual, api, cached
