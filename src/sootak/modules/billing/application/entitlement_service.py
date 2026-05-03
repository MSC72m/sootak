"""Entitlement service for checking user permissions and limits."""

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.config import get_settings
from sootak.modules.billing.domain.enums import AIFeatureType, SubscriptionStatus
from sootak.modules.billing.domain.value_objects import CreditAmount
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


class InsufficientCreditsError(EntitlementError):
    """Raised when user has insufficient credits."""
    
    def __init__(self, required: int, available: int, minutes_required: float):
        super().__init__(
            message=f"اعتبار کافی نیست. نیاز: {required} اعتبار (~{minutes_required:.1f} دقیقه)",
            error_code="insufficient_credits",
            details={
                "required_credits": required,
                "available_credits": available,
                "minutes_required": round(minutes_required, 2),
            },
        )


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
    
    def __init__(self, session: AsyncSession):
        self._session = session
        self._billing_repo = BillingRepository(session)
        self._plan_repo = PlanRepository(session)
        self._subscription_repo = SubscriptionRepository(session)
        self._settings = get_settings()
    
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
        # Calculate required credits
        cost_per_minute = self._settings.billing_transcription_cost_per_minute
        duration_minutes = estimated_duration_sec / 60.0
        required_credits = max(1, int(duration_minutes * cost_per_minute))
        
        # Get user's balance
        balance = await self._billing_repo.get_or_create_credit_balance(user_id)
        available_credits = balance.available_credits
        
        # Check sufficient credits
        if available_credits < required_credits:
            raise InsufficientCreditsError(
                required=required_credits,
                available=available_credits,
                minutes_required=duration_minutes,
            )
        
        # Get user's plan for rate limits
        plan = await self._get_user_plan(user_id)
        
        return {
            "allowed": True,
            "required_credits": required_credits,
            "available_credits": available_credits,
            "remaining_credits": available_credits - required_credits,
            "estimated_duration_minutes": round(duration_minutes, 2),
            "plan_tier": plan.tier.value if plan else "none",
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
                required=required_credits,
                available=available_credits,
                minutes_required=minutes_required,
            )
        
        return {
            "allowed": True,
            "feature_type": feature_type.value,
            "required_credits": required_credits,
            "available_credits": available_credits,
            "remaining_credits": available_credits - required_credits,
            "plan_tier": plan.tier.value,
        }
    
    async def check_rate_limits(
        self, user_id: str, operation: str
    ) -> dict[str, Any]:
        """
        Check if user is within rate limits.
        
        Args:
            user_id: User ID
            operation: Operation type (e.g., 'transcription', 'ai_feature')
        
        Returns:
            dict with rate limit details
        
        Raises:
            RateLimitExceededError: If rate limit exceeded
        """
        # Get user's plan
        plan = await self._get_user_plan(user_id)
        
        if plan is None:
            # Default limits for users without plan
            requests_per_hour = 10
        else:
            requests_per_hour = plan.get_requests_per_hour() or 20
        
        # TODO: Implement actual rate limit checking with Redis
        # For now, just return the limits
        return {
            "allowed": True,
            "requests_per_hour": requests_per_hour,
            "operation": operation,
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
    
    async def _get_user_plan(self, user_id: str):
        """Internal method to get user's plan."""
        subscription = await self._subscription_repo.get_user_subscription(user_id)
        if subscription is None:
            return None
        
        plan = await self._plan_repo.get_plan(subscription.plan_id)
        return plan
    
    def _get_feature_name_fa(self, feature_type: AIFeatureType) -> str:
        """Get Persian name for feature type."""
        names = {
            AIFeatureType.SUMMARY: "خلاصه‌سازی",
            AIFeatureType.TRANSLATION: "ترجمه",
            AIFeatureType.TASKS: "استخراج وظایف",
        }
        return names.get(feature_type, feature_type.value)
