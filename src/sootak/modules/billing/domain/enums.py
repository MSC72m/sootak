"""Domain enums for billing module."""

from enum import StrEnum


class TransactionStatus(StrEnum):
    """Status of a payment transaction."""

    INITIATED = "initiated"
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    REFUNDED = "refunded"


class TransactionType(StrEnum):
    """Type of transaction."""

    SUBSCRIPTION = "subscription"
    TOP_UP = "top_up"


class PaymentMethod(StrEnum):
    """Payment method used for transaction."""

    ZARINPAL = "zarinpal"
    BALE_WALLET = "bale_wallet"


class PlanTier(StrEnum):
    """Subscription plan tier."""

    BASIC = "basic"
    PRO = "pro"
    ENTERPRISE = "enterprise"


class SubscriptionStatus(StrEnum):
    """Status of a subscription."""

    ACTIVE = "active"
    EXPIRED = "expired"
    GRACE_PERIOD = "grace_period"
    CANCELED = "canceled"


class CreditSource(StrEnum):
    """Source of credit addition (or deduction reason stored in same column)."""

    SUBSCRIPTION = "subscription"
    TOP_UP = "top_up"
    WELCOME = "welcome"
    REFUND = "refund"
    TRANSCRIPTION = "transcription"
    AI_FEATURE = "ai_feature"


class DeductionReason(StrEnum):
    """Reason for credit deduction."""

    TRANSCRIPTION = "transcription"
    AI_FEATURE = "ai_feature"


class AIFeatureType(StrEnum):
    """Type of AI feature."""

    SUMMARY = "summary"
    TRANSLATION = "translation"
    TASKS = "tasks"
