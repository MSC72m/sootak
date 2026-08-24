"""
Payment gateway port abstraction for billing module.

This module defines the abstract interface that all payment gateway implementations
must follow. This allows easy addition of new payment providers without changing
the payment service logic, following the Dependency Inversion Principle.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class PaymentInitiationRequest:
    """Request data for initiating a payment."""

    amount: int  # Amount in smallest currency unit (Toman for Iran)
    description: str
    callback_url: str
    transaction_id: str
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class PaymentInitiationResult:
    """Result of payment initiation."""

    success: bool
    transaction_id: str
    gateway_payment_id: str | None  # Gateway's transaction/authority ID
    payment_url: str | None  # URL to redirect user (for web gateways)
    error_message: str | None = None


@dataclass(frozen=True)
class PaymentVerificationRequest:
    """Request data for verifying a payment."""

    gateway_payment_id: str  # Gateway's transaction/authority ID
    amount: int  # Amount to verify (must match original)
    transaction_id: str


@dataclass(frozen=True)
class PaymentVerificationResult:
    """Result of payment verification."""

    verified: bool
    ref_id: str | None  # Gateway's final reference/receipt ID
    error_code: str | None = None
    gateway_response: dict[str, Any] | None = None


@dataclass(frozen=True)
class PaymentCallbackRequest:
    """Request data for handling payment callbacks."""

    callback_data: dict[str, Any]  # Raw callback data from gateway
    transaction_id: str


@dataclass(frozen=True)
class PaymentCallbackResult:
    """Result of callback handling."""

    success: bool
    should_complete_transaction: bool  # Whether transaction should be marked complete
    error_message: str | None = None


@runtime_checkable
class PaymentGatewayPort(Protocol):
    """
    Abstract payment gateway interface.

    All payment gateway implementations must implement this protocol.
    This allows easy addition of new payment providers without changing
    the payment service logic.

    The protocol uses structural subtyping (duck typing), so implementations
    don't need to explicitly inherit from this class - they just need to
    implement the required methods with matching signatures.
    """

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResult:
        """
        Initiate a payment with the gateway.

        Args:
            request: Payment initiation request data

        Returns:
            PaymentInitiationResult with gateway transaction ID and payment URL
        """
        ...

    async def verify_payment(
        self, request: PaymentVerificationRequest
    ) -> PaymentVerificationResult:
        """
        Verify a payment with the gateway.

        Args:
            request: Payment verification request data

        Returns:
            PaymentVerificationResult with verification status
        """
        ...

    async def handle_callback(
        self, request: PaymentCallbackRequest
    ) -> PaymentCallbackResult:
        """
        Handle payment callback from gateway.

        Args:
            request: Callback request data

        Returns:
            PaymentCallbackResult with handling status
        """
        ...

    def get_gateway_name(self) -> str:
        """Get the name of this payment gateway."""
        ...

    def supports_pre_checkout(self) -> bool:
        """Check if this gateway supports pre-checkout queries."""
        ...


@runtime_checkable
class EventPublisherPort(Protocol):
    """Port for publishing billing domain events.

    The billing module constructs domain events (``CreditAdded`` /
    ``CreditDeducted`` / ``LowBalanceDetected`` / ...) and publishes them through
    this port. The concrete adapter (e.g. a Taskiq/queue-backed publisher) lives
    in the app composition root — billing never depends on the broker directly.

    Implementations MUST be side-effect-only: a publish failure should not be
    allowed to corrupt the caller's transaction, so adapters are expected to
    handle their own errors (log/retry) rather than propagate.
    """

    async def publish(self, event: Any) -> None:
        """Publish a single billing domain event."""
        ...


@runtime_checkable
class NotifierPort(Protocol):
    """Port for delivering a user-facing message to a chat/notification address.

    Decouples billing (and its notification worker) from any concrete messaging
    transport (Bale/aiogram). The concrete adapter is wired in the app
    composition root; billing must never import a feature module such as
    ``sootak.modules.clients.bale`` directly (Req 9.1).
    """

    async def send_message(self, *, chat_id: str, text: str) -> None:
        """Deliver ``text`` to the given ``chat_id``."""
        ...


# --------------------------------------------------------------------------- #
# Injected ports extracted in Task 18 (Req 9.1-9.2).
#
# These replace billing's direct reach into ``sootak.common`` / ``sootak.platform``
# and any other feature module. Concrete adapters live at the app composition
# root (``sootak.platform.container.billing_adapters``); billing depends only on
# the protocols below. Every dependency is injected explicitly — services take
# their ports through the composition-root factory and there is no implicit
# default-adapter fallback.
# --------------------------------------------------------------------------- #


@dataclass
class BillingConfig:
    """Settings DTO — the concrete :class:`SettingsPort` contract.

    Billing reads only these typed fields (see the decoupling audit §1.1). A
    dedicated DTO is passed in instead of the app-wide ``Settings`` global so the
    module never calls ``get_settings()`` on its hot path, and so a service holds
    its OWN copy (mutating a service's config no longer mutates the shared,
    lru-cached ``Settings`` singleton). The real app builds this from its
    ``Settings`` at the composition root; tests pass a hand-built instance.
    """

    billing_enabled: bool = True
    billing_welcome_credits: int = 100
    billing_welcome_credits_expire_days: int = 30
    billing_low_balance_threshold: int = 50
    billing_transcription_cost_per_minute: int = 10
    billing_ai_summary_cost: int = 20
    billing_ai_translation_cost: int = 30
    billing_ai_tasks_cost: int = 25
    billing_ai_chapters_cost: int = 30
    billing_subscription_grace_period_days: int = 3
    billing_subscription_credits_expire_days: int = 30
    billing_topup_credits_expire_days: int = 365
    billing_top_up_options: dict[int, int] = field(default_factory=dict)
    zarinpal_merchant_id: str = ""
    zarinpal_sandbox: bool = True
    zarinpal_callback_url: str = ""
    bale_payment_provider_token: str = ""
    # Minutes after which an INITIATED/PENDING transaction is treated as stale by
    # the reconciliation job (see PaymentService.reconcile_pending_payments).
    payment_pending_timeout_min: int = 30

    # FX rate: 1 USD = IRR Toman (e.g., 420000 for 420,000 IRR/USD)
    fx_usd_to_irr: float = 420000.0
    # Payment gateway fee percentage (e.g., 0.02 for 2%)
    payment_gateway_fee_percent: float = 0.0


@runtime_checkable
class SettingsPort(Protocol):
    """Read-only access to the billing configuration fields.

    Structurally satisfied by :class:`BillingConfig` (and by the app-wide
    ``Settings`` object, which exposes the same attributes) so callers may inject
    either. Billing never imports ``sootak.common.config`` directly.
    """

    billing_enabled: bool
    billing_welcome_credits: int
    billing_welcome_credits_expire_days: int
    billing_low_balance_threshold: int
    billing_transcription_cost_per_minute: int
    billing_ai_summary_cost: int
    billing_ai_translation_cost: int
    billing_ai_tasks_cost: int
    billing_ai_chapters_cost: int
    billing_subscription_grace_period_days: int
    billing_topup_credits_expire_days: int
    billing_top_up_options: dict[int, int]
    zarinpal_merchant_id: str
    zarinpal_sandbox: bool
    zarinpal_callback_url: str
    bale_payment_provider_token: str
    payment_pending_timeout_min: int
    fx_usd_to_irr: float
    payment_gateway_fee_percent: float


@runtime_checkable
class ClockPort(Protocol):
    """Abstract source of the current time (tz-aware UTC).

    Replaces direct ``datetime.now(UTC)`` / ``datetime.utcnow()`` calls so
    time-dependent behaviour (credit expiration, timestamps) is deterministic
    under test. Structurally identical to ``sootak.common.clock.ClockPort`` so
    the existing ``SystemClock`` satisfies it without an import.
    """

    def now(self) -> datetime:
        """Return the current time as a timezone-aware UTC ``datetime``."""
        ...


@runtime_checkable
class IdGeneratorPort(Protocol):
    """Abstract prefixed-id generator (replaces ``sootak.common.ids.new_id``)."""

    def new_id(self, prefix: str) -> str:
        """Return a new unique id string for ``prefix``."""
        ...


@runtime_checkable
class RateLimiterPort(Protocol):
    """Windowed request-rate counter (Task 27, BUG-17).

    Billing enforces per-plan request limits without knowing the backend. The
    concrete adapter (Redis-backed, in
    ``sootak.modules.billing.infrastructure.rate_limiter``) owns the
    window/TTL/atomicity mechanics; billing only supplies an ``identity`` plus
    the window size and gets back the post-increment count. This keeps billing
    depending on a protocol rather than reaching into ``sootak.platform`` on its
    hot path (Req 9.1), mirroring the other Task 18/26 injected ports.
    """

    async def hit(self, *, identity: str, window_sec: int) -> int | None:
        """Record one request for ``identity`` in the current window.

        Returns the number of requests counted in the active window (including
        this one), or ``None`` when the backend is disabled/unreachable so the
        caller can fail open instead of blocking traffic.
        """
        ...


@runtime_checkable
class IdentityPort(Protocol):
    """Resolve a billing ``user_id`` to a delivery/notification address.

    Removes the latent ``chat_id = user_id`` assumption: billing asks the host
    app to map its user id to a transport address rather than assuming equality.
    """

    async def resolve_delivery_target(self, user_id: str) -> str:
        """Return the delivery target (e.g. chat id) for ``user_id``."""
        ...


@runtime_checkable
class NotificationCooldownPort(Protocol):
    """Deduplication window for user-facing notifications.

    Must be shared across ALL worker processes — an in-process dict lets each
    of N workers send the same "low balance" warning independently. The concrete
    adapter is Redis-backed and wired at the composition root; implementations
    should fail open (return ``True``) when the backing store is unavailable.
    """

    async def try_acquire(self, key: str, *, ttl_sec: int) -> bool:
        """Atomically claim a cooldown slot.

        Returns ``True`` (and starts the TTL window) if no live window exists
        for ``key``; returns ``False`` if one is already active.
        """
        ...

    async def release(self, key: str) -> None:
        """Drop the cooldown slot for ``key`` (delivery failed; allow retry)."""
        ...


@runtime_checkable
class UnitOfWork(Protocol):
    """Transactional session provider.

    Billing application services already receive their ``AsyncSession`` by
    injection from every call site (never via a module global), so the session
    itself is the unit of work. This protocol documents the contract a host must
    satisfy — commit/rollback are owned by the session the caller passes in.
    """

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


@runtime_checkable
class UsageCostRecorderPort(Protocol):
    """Port for recording immutable usage-cost ledger entries.

    The billing service records cost entries when transcription or AI features
    are settled. The concrete adapter writes to the ``usage_cost_records`` table.
    """

    async def record(
        self,
        *,
        user_id: str,
        idempotency_key: str,
        feature_type: str,
        provider: str,
        model: str,
        reference_id: str | None = None,
        audio_duration_sec: float | None = None,
        asr_request_count: int | None = None,
        asr_retry_count: int | None = None,
        asr_latency_ms: float | None = None,
        estimated_tokens: int | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        storage_bytes: int | None = None,
        storage_retention_days: float | None = None,
        egress_bytes: int | None = None,
        provider_cost: float | None = None,
        provider_currency: str | None = None,
        cost_toman: float | None = None,
        fx_rate: float | None = None,
        credits_charged: int | None = None,
        payment_amount_toman: int | None = None,
        payment_gateway_fee_toman: int | None = None,
        credits_purchased: int | None = None,
        worker_cpu_sec: float | None = None,
        queue_wait_sec: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Record an immutable usage-cost entry (idempotent)."""
        ...
