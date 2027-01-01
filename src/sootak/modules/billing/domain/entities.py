"""Domain entities for billing module."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sootak.modules.billing.domain.enums import (
    CreditSource,
    PaymentMethod,
    PlanTier,
    ReservationState,
    SubscriptionStatus,
    TransactionStatus,
    TransactionType,
)
from sootak.modules.billing.domain.value_objects import Price


class SubscriptionRequiredError(Exception):
    """Raised when preserved credits are frozen without a usable subscription."""

    error_code = "subscription_required"

    def __init__(self, message: str = "An active or grace subscription is required"):
        super().__init__(message)
        self.details = {"required_statuses": ["active", "grace_period"]}


class DowngradeNotAllowedError(Exception):
    """Raised before an active/grace subscriber buys a lower-tier plan."""

    error_code = "downgrade_not_allowed"

    def __init__(self, current_tier: PlanTier, requested_tier: PlanTier):
        super().__init__(
            f"Downgrade from {current_tier.value} to {requested_tier.value} is not allowed"
        )
        self.details = {
            "current_tier": current_tier.value,
            "requested_tier": requested_tier.value,
        }


class InsufficientCreditsError(Exception):
    """Raised when attempting to deduct more credits than available."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "insufficient_credits",
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.error_code = error_code
        self.details = details or {}


@dataclass
class Plan:
    """Subscription plan entity."""

    id: str
    name: str
    name_fa: str
    tier: PlanTier
    credits: int
    price: Price
    validity_period_days: int | None
    features: dict[str, Any]
    is_active: bool = True
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def has_ai_features(self) -> bool:
        """Check if plan includes AI features."""
        return bool(self.features.get("ai_features_enabled", False))

    def get_requests_per_hour(self) -> int:
        """Get requests per hour limit."""
        return int(self.features.get("requests_per_hour", 0))

    def get_concurrent_jobs(self) -> int:
        """Get concurrent jobs limit."""
        return int(self.features.get("concurrent_jobs", 0))

    def has_priority_processing(self) -> bool:
        """Check if plan includes priority processing."""
        return bool(self.features.get("priority_processing", False))


@dataclass
class Subscription:
    """User subscription entity."""

    id: str
    user_id: str
    plan_id: str
    status: SubscriptionStatus
    started_at: datetime
    expires_at: datetime | None
    grace_period_until: datetime | None = None
    canceled_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def is_active(self, now: datetime | None = None) -> bool:
        """Check whether an ACTIVE subscription has not passed its expiry.

        ``now`` is the caller's injected clock reading when available
        (``ClockPort`` at the service layer); it defaults to the wall clock
        for callers without one, preserving existing behavior.
        """
        current = now if now is not None else datetime.now(UTC)
        return self.status == SubscriptionStatus.ACTIVE and (
            self.expires_at is None or current < self.expires_at
        )

    def is_in_grace_period(self, now: datetime | None = None) -> bool:
        """Check if subscription is in grace period (grace-until only)."""
        if self.grace_period_until is None:
            return False
        current = now if now is not None else datetime.now(UTC)
        return current < self.grace_period_until

    def is_active_or_in_grace(self, now: datetime | None = None) -> bool:
        current = now if now is not None else datetime.now(UTC)
        return self.is_active(current) or self.is_in_grace_period(current)

    def should_expire(self, now: datetime | None = None) -> bool:
        """Check if subscription should be expired."""
        if self.expires_at is None:
            return False
        current = now if now is not None else datetime.now(UTC)
        return current >= self.expires_at

    def mark_expired(self) -> None:
        """Mark subscription as expired."""
        self.status = SubscriptionStatus.EXPIRED
        self.updated_at = datetime.now(UTC)

    def enter_grace_period(self, grace_period_until: datetime) -> None:
        """Enter grace period after expiration."""
        self.status = SubscriptionStatus.GRACE_PERIOD
        self.grace_period_until = grace_period_until
        self.updated_at = datetime.now(UTC)

    def cancel(self) -> None:
        """Cancel subscription."""
        self.status = SubscriptionStatus.CANCELED
        self.canceled_at = datetime.now(UTC)
        self.updated_at = datetime.now(UTC)


@dataclass
class CreditBalance:
    """User credit balance entity."""

    user_id: str
    total_credits: int
    reserved_credits: int = 0
    version: int = 0
    last_deduction_at: datetime | None = None
    last_addition_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def available_credits(self) -> int:
        """Calculate available credits."""
        return self.total_credits - self.reserved_credits

    def can_deduct(self, amount: int) -> bool:
        """Check if sufficient credits are available for deduction."""
        return self.available_credits >= amount

    def deduct(self, amount: int) -> None:
        """Deduct credits from balance.

        Args:
            amount: Number of credits to deduct

        Raises:
            InsufficientCreditsError: If insufficient credits available
        """
        if not self.can_deduct(amount):
            raise InsufficientCreditsError(
                f"Insufficient credits: available={self.available_credits}, required={amount}",
                details={
                    "available_credits": self.available_credits,
                    "required_credits": amount,
                },
            )
        self.total_credits -= amount
        self.last_deduction_at = datetime.now(UTC)
        self.updated_at = datetime.now(UTC)

    def add(self, amount: int) -> None:
        """Add credits to balance.

        Args:
            amount: Number of credits to add
        """
        if amount <= 0:
            raise ValueError(f"Amount must be positive: {amount}")
        self.total_credits += amount
        self.last_addition_at = datetime.now(UTC)
        self.updated_at = datetime.now(UTC)

    def reserve(self, amount: int) -> None:
        """Reserve credits for pending operations.

        Args:
            amount: Number of credits to reserve

        Raises:
            InsufficientCreditsError: If insufficient credits available
        """
        if self.available_credits < amount:
            raise InsufficientCreditsError(
                f"Insufficient credits to reserve: available={self.available_credits}, "
                f"required={amount}"
            )
        self.reserved_credits += amount
        self.updated_at = datetime.now(UTC)

    def release(self, amount: int) -> None:
        """Release reserved credits.

        Args:
            amount: Number of credits to release
        """
        if amount > self.reserved_credits:
            raise ValueError(
                f"Cannot release more than reserved: reserved={self.reserved_credits}, "
                f"release={amount}"
            )
        self.reserved_credits -= amount
        self.updated_at = datetime.now(UTC)


@dataclass
class Transaction:
    """Payment transaction entity."""

    id: str
    user_id: str
    type: TransactionType
    amount_toman: int
    credits_added: int
    payment_method: PaymentMethod
    status: TransactionStatus
    plan_id: str | None = None
    payment_gateway_id: str | None = None
    ref_id: str | None = None
    payment_gateway_response: dict[str, Any] | None = None
    error_message: str | None = None
    completed_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def mark_completed(self, gateway_response: dict[str, Any]) -> None:
        """Mark transaction as completed.

        Args:
            gateway_response: Response from payment gateway
        """
        self.status = TransactionStatus.COMPLETED
        self.payment_gateway_response = gateway_response
        self.completed_at = datetime.now(UTC)
        self.updated_at = datetime.now(UTC)

    def mark_failed(self, error: str) -> None:
        """Mark transaction as failed.

        Args:
            error: Error message
        """
        self.status = TransactionStatus.FAILED
        self.error_message = error
        self.updated_at = datetime.now(UTC)

    def mark_pending(self, gateway_id: str) -> None:
        """Mark transaction as pending.

        Args:
            gateway_id: Payment gateway transaction ID
        """
        self.status = TransactionStatus.PENDING
        self.payment_gateway_id = gateway_id
        self.updated_at = datetime.now(UTC)

    def mark_refunded(self) -> None:
        """Mark transaction as refunded."""
        self.status = TransactionStatus.REFUNDED
        self.updated_at = datetime.now(UTC)

    def is_completed(self) -> bool:
        """Check if transaction is completed."""
        return self.status == TransactionStatus.COMPLETED

    def is_pending(self) -> bool:
        """Check if transaction is pending."""
        return self.status == TransactionStatus.PENDING


@dataclass
class CreditLedgerEntry:
    """Immutable credit ledger entry for audit trail."""

    id: str
    user_id: str
    transaction_type: str  # 'addition' or 'deduction'
    amount: int
    balance_after: int
    source: CreditSource
    reference_id: str | None
    idempotency_key: str
    metadata: dict[str, Any] | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        """Validate ledger entry is immutable."""
        # Make this instance immutable by freezing it
        object.__setattr__(self, "__frozen", True)

    def __setattr__(self, name: str, value: Any) -> None:
        """Prevent modification of ledger entries."""
        if hasattr(self, "__frozen") and getattr(self, "__frozen"):
            raise AttributeError("CreditLedgerEntry is immutable")
        super().__setattr__(name, value)


@dataclass
class CreditExpiration:
    """Credit expiration tracking for FIFO deduction."""

    id: str
    user_id: str
    credits: int
    expires_at: datetime
    source: CreditSource
    source_id: str | None = None
    is_expired: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def deduct(self, amount: int) -> int:
        """Deduct credits from this expiration bucket.

        Args:
            amount: Number of credits to deduct

        Returns:
            Number of credits actually deducted (may be less than requested)
        """
        if self.is_expired or self.credits <= 0:
            return 0

        deducted = min(amount, self.credits)
        self.credits -= deducted

        if self.credits == 0:
            self.is_expired = True

        return deducted

    def should_expire(self) -> bool:
        """Check if this expiration bucket should be marked as expired."""
        return datetime.now(UTC) >= self.expires_at

    def mark_expired(self) -> None:
        """Mark this expiration bucket as expired."""
        self.is_expired = True


@dataclass
class CreditReservation:
    """Pre-paid credit reservation held against available balance.

    Records the reserved amount and lifecycle state so that
    reserve -> settle -> release transitions are idempotent by reservation id.
    """

    id: str
    user_id: str
    amount_reserved: int
    state: ReservationState = ReservationState.HELD
    reference_id: str | None = None
    idempotency_key: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def is_held(self) -> bool:
        """Whether the reservation is still holding credits (open)."""
        return self.state == ReservationState.HELD
