"""Billing module — credit-based subscription, payment and entitlement management.

This package is a **self-contained, reusable module** (spec Req 9). Consumers
must depend only on the curated public surface re-exported here; the internal
layout (``application`` / ``domain`` / ``infrastructure`` / ``workers``) is not
part of the contract and may change.

The module reaches every external dependency (config, clock, ids, session/uow,
event publisher, notifier, identity, payment gateway) through **injected ports**
(see :mod:`sootak.modules.billing.domain.ports`). To use it in another project:

1. Implement the ports you need (``SettingsPort`` / ``ClockPort`` /
   ``IdGeneratorPort`` / ``EventPublisherPort`` / ``NotifierPort`` /
   ``IdentityPort`` / ``PaymentGatewayPort``). Concrete adapters live in the host
   composition root, never inside billing.
2. Create the billing schema from the module's own migration namespace
   (``sootak/modules/billing/migrations``) or ``BillingBase.metadata``.
3. Construct :class:`BillingService` / :class:`PaymentService` /
   :class:`EntitlementService` with your adapters — every dependency is injected
   explicitly (there are no implicit default-adapter fallbacks). In this repo the
   wiring lives in :mod:`sootak.app.bootstrap.billing_adapters`.

See ``docs/billing/reuse-guide.md`` and ``src/sootak/modules/billing/MODULE.md``.
"""

# --- Application services (primary entrypoints) ---
from sootak.modules.billing.application.credit_service import BillingService
from sootak.modules.billing.application.entitlement_service import (
    EntitlementError,
    EntitlementService,
    FeatureNotAvailableError,
    RateLimitExceededError,
)
from sootak.modules.billing.application.payment_service import PaymentService

# --- Domain entities / value objects exposed to callers ---
from sootak.modules.billing.domain.entities import (
    CreditBalance,
    CreditExpiration,
    CreditLedgerEntry,
    CreditReservation,
    InsufficientCreditsError,
    Plan,
    Subscription,
    Transaction,
)

# --- Domain enums ---
from sootak.modules.billing.domain.enums import (
    AIFeatureType,
    CreditSource,
    DeductionReason,
    PaymentMethod,
    PlanTier,
    ReservationState,
    SubscriptionStatus,
    TransactionStatus,
    TransactionType,
)

# --- Domain events ---
from sootak.modules.billing.domain.events import (
    CreditAdded,
    CreditDeducted,
    CreditsExpiring,
    DomainEvent,
    LowBalanceDetected,
    PaymentFailed,
    PaymentInitiated,
    SubscriptionCreated,
    SubscriptionExpired,
    TransactionCompleted,
    UsageEventProcessed,
    WelcomeCreditsGranted,
)

# --- Ports (the injection contract callers must satisfy) + payment DTOs ---
from sootak.modules.billing.domain.ports import (
    BillingConfig,
    ClockPort,
    EventPublisherPort,
    IdGeneratorPort,
    IdentityPort,
    NotifierPort,
    PaymentCallbackRequest,
    PaymentCallbackResult,
    PaymentGatewayPort,
    PaymentInitiationRequest,
    PaymentInitiationResult,
    PaymentVerificationRequest,
    PaymentVerificationResult,
    SettingsPort,
    UnitOfWork,
)
from sootak.modules.billing.domain.value_objects import (
    CreditAmount,
    ExpirationPolicy,
    Price,
)

# --- Migration namespace: the module's own declarative base / metadata ---
from sootak.modules.billing.infrastructure.base import BILLING_METADATA, BillingBase

# --- Payment gateway error (structured, catchable by callers) ---
from sootak.modules.billing.infrastructure.payment_gateway import PaymentGatewayError


__all__ = [  # noqa: RUF022  (grouped by role for readability, not alphabetical)
    # Migration namespace / schema
    "BILLING_METADATA",
    "BillingBase",
    # Services
    "BillingService",
    "PaymentService",
    "EntitlementService",
    # Entities
    "CreditBalance",
    "CreditExpiration",
    "CreditLedgerEntry",
    "CreditReservation",
    "Plan",
    "Subscription",
    "Transaction",
    # Value objects
    "Price",
    "CreditAmount",
    "ExpirationPolicy",
    # Enums
    "AIFeatureType",
    "CreditSource",
    "DeductionReason",
    "PaymentMethod",
    "PlanTier",
    "ReservationState",
    "SubscriptionStatus",
    "TransactionStatus",
    "TransactionType",
    # Events
    "DomainEvent",
    "CreditAdded",
    "CreditDeducted",
    "CreditsExpiring",
    "LowBalanceDetected",
    "PaymentFailed",
    "PaymentInitiated",
    "SubscriptionCreated",
    "SubscriptionExpired",
    "TransactionCompleted",
    "UsageEventProcessed",
    "WelcomeCreditsGranted",
    # Ports
    "SettingsPort",
    "ClockPort",
    "IdGeneratorPort",
    "IdentityPort",
    "UnitOfWork",
    "EventPublisherPort",
    "NotifierPort",
    "PaymentGatewayPort",
    # Config DTO
    "BillingConfig",
    # Payment DTOs
    "PaymentInitiationRequest",
    "PaymentInitiationResult",
    "PaymentVerificationRequest",
    "PaymentVerificationResult",
    "PaymentCallbackRequest",
    "PaymentCallbackResult",
    # Errors
    "InsufficientCreditsError",
    "EntitlementError",
    "FeatureNotAvailableError",
    "RateLimitExceededError",
    "PaymentGatewayError",
]
