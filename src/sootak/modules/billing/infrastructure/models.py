"""SQLAlchemy models for billing module."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sootak.platform.db.base import Base


def _enum_values(enum_cls: Any) -> list[str]:
    """Extract enum values for SQLAlchemy Enum type."""
    return [str(member.value) for member in enum_cls]


class PlanModel(Base):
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


class SubscriptionModel(Base):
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
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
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


class CreditBalanceModel(Base):
    """SQLAlchemy model for user credit balances."""

    __tablename__ = "credit_balances"
    __table_args__ = (
        Index("idx_credit_balances_updated", "updated_at"),
        CheckConstraint("total_credits >= 0", name="credit_balances_total_check"),
        CheckConstraint("reserved_credits >= 0", name="credit_balances_reserved_check"),
    )

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    total_credits: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    reserved_credits: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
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


class CreditLedgerModel(Base):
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
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    transaction_type: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    reference_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    extra_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class CreditExpirationModel(Base):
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
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    credits: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_expired: Mapped[bool] = mapped_column(Boolean, server_default="false")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class TransactionModel(Base):
    """SQLAlchemy model for payment transactions."""

    __tablename__ = "transactions"
    __table_args__ = (
        Index("idx_transactions_user_created", "user_id", "created_at"),
        Index("idx_transactions_status", "status", "created_at"),
        Index("idx_transactions_gateway_id", "payment_gateway_id"),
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
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    plan_id: Mapped[str | None] = mapped_column(ForeignKey("plans.id"), nullable=True)
    amount_toman: Mapped[int] = mapped_column(Integer, nullable=False)
    credits_added: Mapped[int] = mapped_column(Integer, nullable=False)
    payment_method: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    payment_gateway_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    payment_gateway_response: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AuthTokenModel(Base):
    """SQLAlchemy model for authentication tokens."""

    __tablename__ = "auth_tokens"
    __table_args__ = (
        Index("idx_auth_tokens_hash", "token_hash", unique=True),
        Index("idx_auth_tokens_user", "user_id", "expires_at"),
        Index("idx_auth_tokens_expires", "expires_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class UsageEventModel(Base):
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
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    transcription_id: Mapped[str | None] = mapped_column(
        ForeignKey("transcriptions.id", ondelete="SET NULL"), nullable=True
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
