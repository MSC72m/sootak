"""Composition-root adapters for the billing module's injected ports.

These concrete implementations satisfy :class:`EventPublisherPort` and
:class:`NotifierPort` (declared in ``sootak.modules.billing.domain.ports``).
They live *outside* the billing package so billing never depends on the queue
broker or a concrete messaging transport (Bale/aiogram) — that dependency
inversion is the whole point of the ports (Req 5, Req 9).

- :class:`QueueEventPublisher` receives billing domain events and, for a
  ``LowBalanceDetected``, enqueues an actual low-balance notification onto the
  billing notification queue.
- :class:`BaleNotifierAdapter` delivers a message to a Bale chat, wrapping the
  Bale feature module so billing itself never imports it.
"""

from __future__ import annotations

from functools import lru_cache
import logging
from typing import TYPE_CHECKING

from sootak.common.clock import SystemClock
from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.billing.domain.events import LowBalanceDetected
from sootak.modules.billing.domain.ports import BillingConfig


if TYPE_CHECKING:
    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from sootak.common.config import Settings
    from sootak.modules.billing.application.credit_service import BillingService
    from sootak.modules.billing.application.entitlement_service import EntitlementService
    from sootak.modules.billing.application.payment_service import PaymentService
    from sootak.modules.billing.domain.events import DomainEvent
    from sootak.modules.billing.domain.ports import (
        EventPublisherPort,
        PaymentGatewayPort,
        UsageCostRecorderPort,
    )
    from sootak.modules.billing.infrastructure.repositories import (
        BillingRepository,
        PlanRepository,
        SubscriptionRepository,
        TransactionRepository,
    )
    from sootak.modules.clients.base.adapter import BasePlatformAdapterService
    from sootak.platform.queue.publisher import QueuePublisher
    from sootak.platform.redis.client import RedisClient


logger = logging.getLogger(__name__)


def build_billing_config(settings: Settings) -> BillingConfig:
    """Build the billing :class:`BillingConfig` DTO from the app-wide settings.

    This is the composition-root adapter for ``SettingsPort``: it translates the
    host application's ``Settings`` object into the frozen DTO billing depends on,
    so the module never reads the global config itself. Inject the returned value
    as ``config=...`` when constructing billing services/workers.
    """
    return BillingConfig(
        billing_enabled=settings.billing_enabled,
        billing_welcome_credits=settings.billing_welcome_credits,
        billing_welcome_credits_expire_days=settings.billing_welcome_credits_expire_days,
        billing_low_balance_threshold=settings.billing_low_balance_threshold,
        billing_transcription_cost_per_minute=settings.billing_transcription_cost_per_minute,
        billing_ai_summary_cost=settings.billing_ai_summary_cost,
        billing_ai_translation_cost=settings.billing_ai_translation_cost,
        billing_ai_tasks_cost=settings.billing_ai_tasks_cost,
        billing_ai_chapters_cost=settings.billing_ai_chapters_cost,
        billing_subscription_grace_period_days=settings.billing_subscription_grace_period_days,
        billing_subscription_credits_expire_days=settings.billing_subscription_credits_expire_days,
        billing_topup_credits_expire_days=settings.billing_topup_credits_expire_days,
        billing_top_up_options=dict(settings.billing_top_up_options),
        zarinpal_merchant_id=settings.zarinpal_merchant_id,
        zarinpal_sandbox=settings.zarinpal_sandbox,
        zarinpal_callback_url=settings.zarinpal_callback_url,
        bale_payment_provider_token=settings.bale_payment_provider_token,
        payment_pending_timeout_min=settings.payment_pending_timeout_min,
        fx_usd_to_irr=settings.fx_usd_to_irr,
        payment_gateway_fee_percent=settings.payment_gateway_fee_percent,
    )


class BaleIdentityAdapter:
    """IdentityPort adapter for the Bale deployment.

    Maps a billing ``user_id`` to a Bale chat id. In the current single-transport
    deployment the billing user id already *is* the chat id, so this returns it
    unchanged; a multi-transport host would inject a directory-backed resolver.
    """

    async def resolve_delivery_target(self, user_id: str) -> str:
        return user_id


class QueueEventPublisher:
    """EventPublisherPort adapter that forwards billing events to the queue.

    ``CreditAdded`` / ``CreditDeducted`` are logged (a downstream analytics
    consumer can be added later); a ``LowBalanceDetected`` is turned into a
    queued low-balance notification for the notification worker to deliver.
    """

    def __init__(self, publisher: QueuePublisher) -> None:
        self._publisher = publisher

    async def publish(self, event: DomainEvent) -> None:
        if isinstance(event, LowBalanceDetected):
            await self._publisher.publish_billing_notification(
                {
                    "type": "low_balance",
                    "user_id": event.user_id,
                    "current_balance": event.current_balance,
                    "threshold": event.threshold,
                    "minutes_remaining": event.equivalent_minutes,
                }
            )
            logger.info(
                "Enqueued low-balance notification: user_id=%s, balance=%s",
                event.user_id,
                event.current_balance,
            )
            return

        # Other events are observable but have no queued side effect yet.
        logger.debug("Billing event published: %s", type(event).__name__)


class BaleNotifierAdapter:
    """NotifierPort adapter that delivers messages via the Bale transport."""

    def __init__(self, adapter: BasePlatformAdapterService) -> None:
        self._adapter = adapter

    async def send_message(self, *, chat_id: str, text: str) -> None:
        await self._adapter.delivery.send_message(chat_id=chat_id, text=text, markup=None)


class RedisNotificationCooldown:
    """NotificationCooldownPort backed by Redis (SET NX EX).

    Shared across every worker process, so a "low balance" warning reaches a
    user at most once per window no matter which worker consumes the event.
    Fails open: if Redis is unavailable/unenabled, the claim succeeds so
    notifications are never suppressed by an infrastructure outage.
    """

    _PREFIX = "billing:notify-cooldown:"

    def __init__(self, client: RedisClient) -> None:
        self._client = client

    async def try_acquire(self, key: str, *, ttl_sec: int) -> bool:
        from sootak.platform.redis.client import RedisUnavailableError

        try:
            result = await self._client.set(
                key=f"{self._PREFIX}{key}",
                value="1",
                ex=max(1, ttl_sec),
                nx=True,
            )
        except RedisUnavailableError:
            # Explicit fail-open policy: an outage must never suppress alerts.
            return True
        if result is None:
            # Redis disabled -> fail open.
            return True
        return bool(result)

    async def release(self, key: str) -> None:
        from sootak.platform.redis.client import RedisUnavailableError

        try:
            await self._client.delete(key=f"{self._PREFIX}{key}")
        except RedisUnavailableError:
            logger.warning("notification cooldown release failed; continuing")


class NewIdGenerator:
    """IdGeneratorPort adapter backed by the app-wide ``new_id`` helper.

    Keeps billing's persisted id shapes identical to the rest of the app while
    letting the module depend only on the injected :class:`IdGeneratorPort`.
    """

    def new_id(self, prefix: str) -> str:
        return new_id(prefix)


# --------------------------------------------------------------------------- #
# Composition-root factory (Task 26).
#
# This is the SINGLE place that assembles fully-wired billing services from a
# session plus the app settings/clock/id-generator/publisher. Billing service
# constructors take every dependency explicitly (no default-adapter fallbacks);
# every call site in the app builds its services through the helpers below.
# --------------------------------------------------------------------------- #


@lru_cache(maxsize=1)
def billing_clock() -> SystemClock:
    """Shared :class:`ClockPort` adapter (real UTC)."""
    return SystemClock()


@lru_cache(maxsize=1)
def billing_id_generator() -> NewIdGenerator:
    """Shared :class:`IdGeneratorPort` adapter."""
    return NewIdGenerator()


@lru_cache(maxsize=1)
def billing_identity() -> BaleIdentityAdapter:
    """Shared :class:`IdentityPort` adapter for the Bale deployment."""
    return BaleIdentityAdapter()


@lru_cache(maxsize=1)
def billing_notification_cooldown() -> RedisNotificationCooldown:
    """Shared :class:`NotificationCooldownPort` adapter (Redis-backed)."""
    from sootak.platform.redis.client import RedisClient

    return RedisNotificationCooldown(client=RedisClient())


def billing_config(settings: Settings | None = None) -> BillingConfig:
    """Build the billing :class:`BillingConfig` from app settings.

    Uses the app-wide ``Settings`` singleton when none is supplied. This is the
    composition root, so touching ``get_settings`` here is intentional — billing
    itself never does.
    """
    return build_billing_config(settings if settings is not None else get_settings())


def build_billing_service(
    session: AsyncSession,
    *,
    settings: Settings | None = None,
    event_publisher: EventPublisherPort | None = None,
    usage_cost_recorder: UsageCostRecorderPort | None = None,
) -> BillingService:
    """Build a fully-wired :class:`BillingService` from a session."""
    from sootak.modules.billing.application.credit_service import BillingService

    return BillingService(
        session,
        event_publisher=event_publisher,
        usage_cost_recorder=usage_cost_recorder,
        config=billing_config(settings),
        clock=billing_clock(),
        id_generator=billing_id_generator(),
    )


def build_entitlement_service(
    session: AsyncSession,
    *,
    settings: Settings | None = None,
) -> EntitlementService:
    """Build a fully-wired :class:`EntitlementService` from a session.

    Injects a Redis-backed :class:`RateLimiterPort` (BUG-17 / Task 27) so the
    service enforces per-plan request budgets. The limiter shares the app clock
    and degrades gracefully (fail-open) when Redis is disabled/unreachable.
    """
    from sootak.modules.billing.application.entitlement_service import (
        EntitlementService,
    )
    from sootak.modules.billing.infrastructure.rate_limiter import RedisRateLimiter

    return EntitlementService(
        session,
        config=billing_config(settings),
        clock=billing_clock(),
        id_generator=billing_id_generator(),
        rate_limiter=RedisRateLimiter(clock=billing_clock()),
    )


@lru_cache(maxsize=1)
def _shared_zarinpal_http_client() -> httpx.AsyncClient:
    """Process-wide HTTP client for the Zarinpal gateway adapter.

    The adapter constructs a private ``httpx.AsyncClient`` pool; building a
    fresh ADAPTER per request leaked one pool per call. Only the transport is
    shared — the adapter itself is rebuilt per request so it always reads
    current settings (merchant id, sandbox flag).
    """
    import httpx

    return httpx.AsyncClient(timeout=30.0)


def _shared_zarinpal_adapter() -> "PaymentGatewayPort":
    from sootak.modules.billing.infrastructure.payment_adapters import ZarinpalAdapter

    return ZarinpalAdapter(http_client=_shared_zarinpal_http_client())


def build_payment_service(
    session: AsyncSession,
    *,
    settings: Settings | None = None,
    event_publisher: EventPublisherPort | None = None,
    zarinpal_adapter: PaymentGatewayPort | None = None,
    bale_wallet_adapter: PaymentGatewayPort | None = None,
    gateways: dict[str, PaymentGatewayPort] | None = None,
) -> PaymentService:
    """Build a fully-wired :class:`PaymentService` with explicit gateways.

    Provide ``gateways`` to inject an exact gateway registry (used by tests and
    hosts that fully control the set). Otherwise the Zarinpal gateway is always
    wired (shared process-wide instance unless one is injected) and the
    Bale-wallet gateway is added only when a concrete adapter is provided (it
    needs a live bot transport). There is no implicit fallback inside the
    service itself.
    """
    from sootak.modules.billing.application.payment_service import PaymentService

    if gateways is not None:
        registry: dict[str, PaymentGatewayPort] = dict(gateways)
    else:
        zarinpal = (
            zarinpal_adapter if zarinpal_adapter is not None else _shared_zarinpal_adapter()
        )
        registry = {zarinpal.get_gateway_name(): zarinpal}
        if bale_wallet_adapter is not None:
            registry[bale_wallet_adapter.get_gateway_name()] = bale_wallet_adapter

    return PaymentService(
        session,
        registry,
        config=billing_config(settings),
        clock=billing_clock(),
        id_generator=billing_id_generator(),
        event_publisher=event_publisher,
        usage_cost_recorder=build_usage_cost_repository(session),
    )


def build_plan_repository(session: AsyncSession) -> PlanRepository:
    """Build a :class:`PlanRepository` with the shared clock."""
    from sootak.modules.billing.infrastructure.repositories import PlanRepository

    return PlanRepository(session, clock=billing_clock())


def build_transaction_repository(session: AsyncSession) -> TransactionRepository:
    """Build a :class:`TransactionRepository` with the shared clock."""
    from sootak.modules.billing.infrastructure.repositories import TransactionRepository

    return TransactionRepository(session, clock=billing_clock())


def build_subscription_repository(session: AsyncSession) -> SubscriptionRepository:
    """Build a :class:`SubscriptionRepository` with the shared clock."""
    from sootak.modules.billing.infrastructure.repositories import (
        SubscriptionRepository,
    )

    return SubscriptionRepository(session, clock=billing_clock())


def build_billing_repository(session: AsyncSession) -> BillingRepository:
    """Build a :class:`BillingRepository` with the shared clock + id generator."""
    from sootak.modules.billing.infrastructure.repositories import BillingRepository

    return BillingRepository(
        session, clock=billing_clock(), id_generator=billing_id_generator()
    )


def build_usage_cost_repository(session: AsyncSession):
    """Build a :class:`UsageCostRepository` with the shared id generator."""
    from sootak.modules.billing.infrastructure.repositories import UsageCostRepository

    return UsageCostRepository(session, id_generator=billing_id_generator())
