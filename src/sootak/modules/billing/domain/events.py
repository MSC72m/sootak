"""Domain events for billing module."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sootak.modules.billing.domain.enums import AIFeatureType, CreditSource, DeductionReason


@dataclass
class DomainEvent:
    """Base class for domain events."""

    event_id: str
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class CreditAdded(DomainEvent):
    """Event emitted when credits are added to a user account."""

    user_id: str = ""
    amount: int = 0
    source: CreditSource | None = None
    transaction_id: str | None = None
    balance_after: int = 0
    expires_at: datetime | None = None


@dataclass
class CreditDeducted(DomainEvent):
    """Event emitted when credits are deducted from a user account."""

    user_id: str = ""
    amount: int = 0
    reason: DeductionReason | None = None
    reference_id: str | None = None
    balance_after: int = 0
    idempotency_key: str | None = None


@dataclass
class SubscriptionCreated(DomainEvent):
    """Event emitted when a new subscription is created."""

    subscription_id: str = ""
    user_id: str = ""
    plan_id: str = ""
    started_at: datetime | None = None
    expires_at: datetime | None = None


@dataclass
class SubscriptionExpired(DomainEvent):
    """Event emitted when a subscription expires."""

    subscription_id: str = ""
    user_id: str = ""
    plan_id: str = ""
    expired_at: datetime | None = None
    entered_grace_period: bool = False
    grace_period_until: datetime | None = None


@dataclass
class TransactionCompleted(DomainEvent):
    """Event emitted when a payment transaction completes successfully."""

    transaction_id: str = ""
    user_id: str = ""
    amount_toman: int = 0
    credits_added: int = 0
    payment_method: str = ""
    plan_id: str | None = None


@dataclass
class LowBalanceDetected(DomainEvent):
    """Event emitted when a user's credit balance falls below threshold."""

    user_id: str = ""
    current_balance: int = 0
    threshold: int = 0
    equivalent_minutes: float = 0.0


@dataclass
class CreditsExpiring(DomainEvent):
    """Event emitted when credits are approaching expiration."""

    user_id: str = ""
    credits_expiring: int = 0
    expires_at: datetime | None = None
    days_until_expiration: int = 0


@dataclass
class UsageEventProcessed(DomainEvent):
    """Event emitted when a usage event is successfully processed."""

    usage_event_id: str = ""
    user_id: str = ""
    event_type: str = ""
    credits_deducted: int = 0
    transcription_id: str | None = None
    feature_type: AIFeatureType | None = None


@dataclass
class PaymentInitiated(DomainEvent):
    """Event emitted when a payment is initiated."""

    transaction_id: str = ""
    user_id: str = ""
    amount_toman: int = 0
    payment_method: str = ""
    plan_id: str | None = None


@dataclass
class PaymentFailed(DomainEvent):
    """Event emitted when a payment fails."""

    transaction_id: str = ""
    user_id: str = ""
    amount_toman: int = 0
    payment_method: str = ""
    error_message: str = ""


@dataclass
class WelcomeCreditsGranted(DomainEvent):
    """Event emitted when welcome credits are granted to a new user."""

    user_id: str = ""
    credits_granted: int = 0
    expires_at: datetime | None = None
