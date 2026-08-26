"""Entitlement service for checking user permissions and limits."""

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.billing.domain.entities import (
    InsufficientCreditsError,
    SubscriptionRequiredError,
)
from sootak.modules.billing.domain.enums import AIFeatureType
from sootak.modules.billing.domain.ports import (
    ClockPort,
    IdGeneratorPort,
    RateLimiterPort,
    SettingsPort,
)
from sootak.modules.billing.infrastructure.models import CreditExpirationModel
from sootak.modules.billing.infrastructure.repositories import (
    BillingRepository,
    PlanRepository,
    SubscriptionRepository,
)


logger = logging.getLogger(__name__)


class EntitlementError(Exception):
    """Base exception for entitlement errors."""

    def __init__(self, message: str, error_code: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.error_code = error_code
        self.details = details or {}


class FeatureNotAvailableError(EntitlementError):
    """Raised when feature is not available in user's plan."""

    def __init__(self, feature: str, required_plan: str):
        super().__init__(
            message=f"این ویژگی در پلن شما فعال نیست. برای استفاده از {feature}، به پلن {required_plan} ارتقا دهید.",
            error_code="feature_not_available",
            details={
                "feature": feature,
                "required_plan": required_plan,
            },
        )


class RateLimitExceededError(EntitlementError):
    """Raised when rate limit is exceeded."""

    def __init__(self, limit: int, period: str):
        super().__init__(
            message=f"محدودیت استفاده: حداکثر {limit} درخواست در {period}",
            error_code="rate_limit_exceeded",
            details={
                "limit": limit,
                "period": period,
            },
        )


class EntitlementService:
    """Service for checking user entitlements and permissions."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        config: SettingsPort,
        clock: ClockPort,
        id_generator: IdGeneratorPort,
        rate_limiter: RateLimiterPort | None = None,
    ):
        self._session = session
        self._billing_repo = BillingRepository(session, clock=clock, id_generator=id_generator)
        self._plan_repo = PlanRepository(session, clock=clock)
        self._subscription_repo = SubscriptionRepository(session, clock=clock)
        self._settings: SettingsPort = config
        self._clock = clock
        self._rate_limiter = rate_limiter

    async def check_transcription_entitlement(
        self, user_id: str, estimated_duration_sec: float
    ) -> dict[str, Any]:
        """
        Check if user can create a transcription.

        Args:
            user_id: User ID
            estimated_duration_sec: Estimated audio duration in seconds

        Returns:
            dict with entitlement details

        Raises:
            InsufficientCreditsError: If user has insufficient credits
        """
        # Calculate required credits before deciding whether the narrowly scoped
        # welcome-credit path can apply.
        cost_per_minute = self._settings.billing_transcription_cost_per_minute
        duration_minutes = estimated_duration_sec / 60.0
        required_credits = max(1, int(duration_minutes * cost_per_minute))

        # Get user's balance. Reservation remains independently atomic in the
        # billing repository; this is an entitlement pre-check only.
        balance = await self._billing_repo.get_or_create_credit_balance(user_id)
        available_credits = balance.available_credits
        subscription = await self._subscription_repo.get_user_subscription(user_id)
        active_or_grace = subscription is not None and (
            subscription.is_active() or subscription.is_in_grace_period()
        )
        if not active_or_grace:
            welcome_can_cover = await self._has_spendable_welcome_credits(
                user_id, required_credits, available_credits
            )
            if not welcome_can_cover and await self._balance_is_welcome_only(
                user_id, available_credits
            ):
                # Pure-trial user whose free credit simply doesn't cover this
                # file: that's an INSUFFICIENT CREDITS problem (402), not a
                # paywall problem — previously every long-audio trial hit a
                # misleading «اشتراک لازم است» dead-end.
                raise InsufficientCreditsError(
                    f"اعتبار کافی نیست. نیاز: {required_credits} اعتبار (~{duration_minutes:.1f} دقیقه)",
                    details={
                        "required_credits": required_credits,
                        "available_credits": available_credits,
                        "minutes_required": round(duration_minutes, 2),
                    },
                )
            if not active_or_grace and not welcome_can_cover:
                raise SubscriptionRequiredError("An active or grace subscription is required")
            # Welcome covers it -> allowed to proceed below.

        # Check sufficient credits
        if available_credits < required_credits:
            raise InsufficientCreditsError(
                f"اعتبار کافی نیست. نیاز: {required_credits} اعتبار (~{duration_minutes:.1f} دقیقه)",
                details={
                    "required_credits": required_credits,
                    "available_credits": available_credits,
                    "minutes_required": round(duration_minutes, 2),
                },
            )

        # Get user's plan for rate limits
        plan = await self._get_user_plan(user_id)

        # Enforce the per-plan hourly request budget (previously defined but
        # never called — the advertised plan limit simply did not exist).
        rate_limit = await self.check_rate_limits(user_id, "transcription")

        return {
            "allowed": True,
            "required_credits": required_credits,
            "available_credits": available_credits,
            "remaining_credits": available_credits - required_credits,
            "estimated_duration_minutes": round(duration_minutes, 2),
            "plan_tier": plan.tier.value if plan else "none",
            "rate_limit_remaining": rate_limit.get("remaining"),
        }

    async def check_ai_feature_entitlement(
        self, user_id: str, feature_type: AIFeatureType
    ) -> dict[str, Any]:
        """
        Check if user can use an AI feature.

        Args:
            user_id: User ID
            feature_type: Type of AI feature

        Returns:
            dict with entitlement details

        Raises:
            FeatureNotAvailableError: If feature not available in plan
            InsufficientCreditsError: If user has insufficient credits
        """
        # A balance is preserved but frozen unless an active/grace subscription exists.
        await self._require_active_or_grace_subscription(user_id)
        # Get user's plan
        plan = await self._get_user_plan(user_id)

        # Check if plan has AI features
        if plan is None or not plan.has_ai_features():
            raise FeatureNotAvailableError(
                feature=self._get_feature_name_fa(feature_type),
                required_plan="حرفه‌ای (Pro)",
            )

        # Calculate required credits
        feature_costs = {
            AIFeatureType.SUMMARY: self._settings.billing_ai_summary_cost,
            AIFeatureType.TRANSLATION: self._settings.billing_ai_translation_cost,
            AIFeatureType.TASKS: self._settings.billing_ai_tasks_cost,
        }
        required_credits = feature_costs.get(feature_type, 0)

        # Get user's balance
        balance = await self._billing_repo.get_or_create_credit_balance(user_id)
        available_credits = balance.available_credits

        # Check sufficient credits
        if available_credits < required_credits:
            cost_per_minute = self._settings.billing_transcription_cost_per_minute
            minutes_required = required_credits / cost_per_minute if cost_per_minute > 0 else 0
            raise InsufficientCreditsError(
                f"اعتبار کافی نیست. نیاز: {required_credits} اعتبار (~{minutes_required:.1f} دقیقه)",
                details={
                    "required_credits": required_credits,
                    "available_credits": available_credits,
                    "minutes_required": round(minutes_required, 2),
                },
            )

        # Enforce the per-plan hourly request budget (previously never enforced).
        rate_limit = await self.check_rate_limits(user_id, f"ai_feature:{feature_type.value}")

        return {
            "allowed": True,
            "feature_type": feature_type.value,
            "required_credits": required_credits,
            "available_credits": available_credits,
            "remaining_credits": available_credits - required_credits,
            "plan_tier": plan.tier.value,
            "rate_limit_remaining": rate_limit.get("remaining"),
        }

    async def check_rate_limits(self, user_id: str, operation: str) -> dict[str, Any]:
        """
        Check if user is within rate limits.

        Enforces a per-plan request budget (``requests_per_hour`` from the plan,
        or a conservative default for users without a plan) using the injected
        :class:`RateLimiterPort` (a Redis-backed fixed-window counter). Each call
        counts as one request in the current hourly window; once the plan's limit
        is exceeded a :class:`RateLimitExceededError` is raised.

        Args:
            user_id: User ID
            operation: Operation type (e.g., 'transcription', 'ai_feature')

        Returns:
            dict with rate limit details

        Raises:
            RateLimitExceededError: If rate limit exceeded
        """
        # Resolve the effective limit from the user's plan/config (never hardcoded
        # per user): fall back to a low anonymous default for no-plan users.
        plan = await self._get_user_plan(user_id)
        if plan is None:
            requests_per_hour = 10
        else:
            requests_per_hour = plan.get_requests_per_hour() or 20

        window_sec = 3600
        remaining: int | None = None

        # Fail open when no limiter is wired or the backend is unavailable: a
        # cache outage must not hard-block billing traffic.
        if self._rate_limiter is not None:
            count = await self._rate_limiter.hit(
                identity=f"{operation}:{user_id}", window_sec=window_sec
            )
            if count is not None:
                if count > requests_per_hour:
                    logger.info(
                        "rate limit exceeded",
                        extra={
                            "user_id": user_id,
                            "operation": operation,
                            "count": count,
                            "limit": requests_per_hour,
                        },
                    )
                    raise RateLimitExceededError(limit=requests_per_hour, period="ساعت")
                remaining = max(0, requests_per_hour - count)

        return {
            "allowed": True,
            "requests_per_hour": requests_per_hour,
            "operation": operation,
            "remaining": remaining,
        }

    async def get_user_plan(self, user_id: str) -> dict[str, Any] | None:
        """Get user's current plan details."""
        plan = await self._get_user_plan(user_id)
        if plan is None:
            return None

        subscription = await self._subscription_repo.get_user_subscription(user_id)

        return {
            "plan_id": plan.id,
            "name": plan.name,
            "name_fa": plan.name_fa,
            "tier": plan.tier.value,
            "credits": plan.credits,
            "price_toman": plan.price.amount,
            "features": plan.features,
            "subscription_status": subscription.status.value if subscription else None,
            "expires_at": subscription.expires_at if subscription else None,
        }

    async def is_in_grace_period(self, user_id: str) -> bool:
        """Check if user's subscription is in grace period."""
        subscription = await self._subscription_repo.get_user_subscription(user_id)
        if subscription is None:
            return False
        return subscription.is_in_grace_period()

    async def _require_active_or_grace_subscription(self, user_id: str) -> None:
        subscription = await self._subscription_repo.get_user_subscription(user_id)
        if subscription is None or not (
            subscription.is_active() or subscription.is_in_grace_period()
        ):
            raise SubscriptionRequiredError("An active or grace subscription is required")

    async def _has_spendable_welcome_credits(
        self, user_id: str, required_credits: int, available_credits: int
    ) -> bool:
        """Whether unexpired welcome buckets can cover this transcription.

        ``available_credits`` accounts for active reservations; the source
        buckets establish that this no-subscription spend is welcome-only.
        """
        welcome_credits = await self._sum_live_welcome_credits(user_id)
        # A trial is valid only while the entire spendable balance is welcome
        # credit. This keeps the later atomic reservation/settlement source-
        # agnostic without ever allowing a mixed paid+welcome balance to spend
        # frozen paid credits after a subscription ends.
        return (
            int(welcome_credits or 0) == available_credits
            and available_credits >= required_credits
        )

    async def _balance_is_welcome_only(self, user_id: str, available_credits: int) -> bool:
        """Whether the whole spendable balance is unexpired welcome credit."""
        if available_credits <= 0:
            return True
        return int(await self._sum_live_welcome_credits(user_id)) == available_credits

    async def _sum_live_welcome_credits(self, user_id: str) -> int:
        return int(
            await self._session.scalar(
                select(func.coalesce(func.sum(CreditExpirationModel.credits), 0)).where(
                    CreditExpirationModel.user_id == user_id,
                    CreditExpirationModel.source == "welcome",
                    CreditExpirationModel.is_expired.is_(False),
                    CreditExpirationModel.expires_at > self._clock.now(),
                )
            )
            or 0
        )

    async def _get_user_plan(self, user_id: str):
        """Internal method to get user's plan."""
        subscription = await self._subscription_repo.get_user_subscription(user_id)
        if subscription is None:
            return None

        return await self._plan_repo.get_plan(subscription.plan_id)

    def _get_feature_name_fa(self, feature_type: AIFeatureType) -> str:
        """Get Persian name for feature type."""
        names = {
            AIFeatureType.SUMMARY: "خلاصه‌سازی",
            AIFeatureType.TRANSLATION: "ترجمه",
            AIFeatureType.TASKS: "استخراج وظایف",
        }
        return names.get(feature_type, feature_type.value)
