"""Domain enums for billing module."""

from enum import Enum


class TransactionStatus(str, Enum):
    """Status of a payment transaction."""

    INITIATED = "initiated"
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    REFUNDED = "refunded"


class TransactionType(str, Enum):
    """Type of transaction."""

    SUBSCRIPTION = "subscription"
    TOP_UP = "top_up"


class PaymentMethod(str, Enum):
    """Payment method used for transaction."""

    ZARINPAL = "zarinpal"
    BALE_WALLET = "bale_wallet"


class PlanTier(str, Enum):
    """Subscription plan tier."""

    BASIC = "basic"
    PRO = "pro"
    ENTERPRISE = "enterprise"


class SubscriptionStatus(str, Enum):
    """Status of a subscription."""

    ACTIVE = "active"
    EXPIRED = "expired"
    GRACE_PERIOD = "grace_period"
    CANCELED = "canceled"


class CreditSource(str, Enum):
    """Source of credit addition."""

    SUBSCRIPTION = "subscription"
    TOP_UP = "top_up"
    WELCOME = "welcome"
    REFUND = "refund"


class DeductionReason(str, Enum):
    """Reason for credit deduction."""

    TRANSCRIPTION = "transcription"
    AI_FEATURE = "ai_feature"


class AIFeatureType(str, Enum):
    """Type of AI feature."""

    SUMMARY = "summary"
    TRANSLATION = "translation"
    TASKS = "tasks"
