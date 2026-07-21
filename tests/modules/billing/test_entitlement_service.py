"""Unit tests for EntitlementService."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.billing.application.entitlement_service import EntitlementService
from sootak.modules.billing.domain.enums import AIFeatureType, PlanTier
from sootak.platform.container.billing_adapters import (
    build_entitlement_service,
)


class TestEntitlementServiceTranscriptionCheck:
    """Test EntitlementService.check_transcription_entitlement() method."""

    @pytest.mark.asyncio
    async def test_check_transcription_entitlement_sufficient_credits(self):
        """Test that transcription is allowed with sufficient credits."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None
        service._require_active_or_grace_subscription = AsyncMock()
        active_subscription = MagicMock()
        active_subscription.is_active.return_value = True
        active_subscription.is_in_grace_period.return_value = False
        service._subscription_repo.get_user_subscription = AsyncMock(return_value=active_subscription)

        with patch.object(service, '_billing_repo') as mock_billing:
            mock_billing.get_or_create_credit_balance = AsyncMock(return_value=MagicMock(
                available_credits=100,
            ))

            with patch.object(service, '_get_user_plan') as mock_get_plan:
                mock_get_plan.return_value = None

                # Should not raise exception
                result = await service.check_transcription_entitlement(
                    user_id="user_123",
                    estimated_duration_sec=300,  # 5 minutes
                )

                assert result['allowed'] is True
                assert result['required_credits'] > 0

    @pytest.mark.asyncio
    async def test_check_transcription_entitlement_insufficient_credits(self):
        """Test that transcription is blocked with insufficient credits."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None
        service._require_active_or_grace_subscription = AsyncMock()
        active_subscription = MagicMock()
        active_subscription.is_active.return_value = True
        active_subscription.is_in_grace_period.return_value = False
        service._subscription_repo.get_user_subscription = AsyncMock(return_value=active_subscription)

        with patch.object(service, '_billing_repo') as mock_billing:
            mock_billing.get_or_create_credit_balance = AsyncMock(return_value=MagicMock(
                available_credits=10,
            ))

            # Should raise exception with 402 status
            with pytest.raises(Exception) as exc_info:
                await service.check_transcription_entitlement(
                    user_id="user_123",
                    estimated_duration_sec=300,
                )

            # Verify error message is in Persian
            assert "اعتبار کافی" in str(exc_info.value) or "insufficient" in str(exc_info.value).lower()

    @pytest.mark.asyncio
    async def test_check_transcription_entitlement_zero_credits(self):
        """Test that transcription is blocked with zero credits."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None
        service._require_active_or_grace_subscription = AsyncMock()
        active_subscription = MagicMock()
        active_subscription.is_active.return_value = True
        active_subscription.is_in_grace_period.return_value = False
        service._subscription_repo.get_user_subscription = AsyncMock(return_value=active_subscription)

        with patch.object(service, '_billing_repo') as mock_billing:
            mock_billing.get_or_create_credit_balance = AsyncMock(return_value=MagicMock(
                available_credits=0,
            ))

            with pytest.raises(Exception):
                await service.check_transcription_entitlement(
                    user_id="user_123",
                    estimated_duration_sec=300,
                )


class TestEntitlementServiceAIFeatureCheck:
    """Test EntitlementService.check_ai_feature_entitlement() method."""

    @pytest.mark.asyncio
    async def test_check_ai_feature_entitlement_pro_plan(self):
        """Test that AI features are allowed for Pro plan users."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None
        service._require_active_or_grace_subscription = AsyncMock()
        active_subscription = MagicMock()
        active_subscription.is_active.return_value = True
        active_subscription.is_in_grace_period.return_value = False
        service._subscription_repo.get_user_subscription = AsyncMock(return_value=active_subscription)

        with patch.object(service, '_get_user_plan') as mock_get_plan:
            mock_plan = MagicMock(
                tier=PlanTier.PRO,
                features={"ai_summary": True, "ai_translation": True},
            )
            mock_plan.has_ai_features.return_value = True
            mock_get_plan.return_value = mock_plan

            with patch.object(service, '_billing_repo') as mock_billing:
                mock_billing.get_or_create_credit_balance = AsyncMock(return_value=MagicMock(
                    available_credits=100,
                ))

                # Should not raise exception
                result = await service.check_ai_feature_entitlement(
                    user_id="user_123",
                    feature_type=AIFeatureType.SUMMARY,
                )

                assert result['allowed'] is True

    @pytest.mark.asyncio
    async def test_check_ai_feature_entitlement_basic_plan(self):
        """Test that AI features are blocked for Basic plan users."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None
        service._require_active_or_grace_subscription = AsyncMock()
        active_subscription = MagicMock()
        active_subscription.is_active.return_value = True
        active_subscription.is_in_grace_period.return_value = False
        service._subscription_repo.get_user_subscription = AsyncMock(return_value=active_subscription)

        with patch.object(service, '_get_user_plan') as mock_get_plan:
            mock_plan = MagicMock(
                tier=PlanTier.BASIC,
                features={"ai_summary": False, "ai_translation": False},
            )
            mock_plan.has_ai_features.return_value = False
            mock_get_plan.return_value = mock_plan

            # Should raise exception
            with pytest.raises(Exception) as exc_info:
                await service.check_ai_feature_entitlement(
                    user_id="user_123",
                    feature_type=AIFeatureType.SUMMARY,
                )

            # Verify error suggests upgrade
            error_msg = str(exc_info.value).lower()
            assert "upgrade" in error_msg or "ارتقا" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_check_ai_feature_entitlement_enterprise_plan(self):
        """Test that all AI features are allowed for Enterprise plan."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None
        service._require_active_or_grace_subscription = AsyncMock()
        active_subscription = MagicMock()
        active_subscription.is_active.return_value = True
        active_subscription.is_in_grace_period.return_value = False
        service._subscription_repo.get_user_subscription = AsyncMock(return_value=active_subscription)

        with patch.object(service, '_get_user_plan') as mock_get_plan:
            mock_plan = MagicMock(
                tier=PlanTier.ENTERPRISE,
                features={"ai_summary": True, "ai_translation": True, "ai_tasks": True},
            )
            mock_plan.has_ai_features.return_value = True
            mock_get_plan.return_value = mock_plan

            with patch.object(service, '_billing_repo') as mock_billing:
                mock_billing.get_or_create_credit_balance = AsyncMock(return_value=MagicMock(
                    available_credits=100,
                ))

                # All features should be allowed
                for feature in [AIFeatureType.SUMMARY, AIFeatureType.TRANSLATION, AIFeatureType.TASKS]:
                    result = await service.check_ai_feature_entitlement(
                        user_id="user_123",
                        feature_type=feature,
                    )
                    assert result['allowed'] is True


class TestEntitlementServiceRateLimits:
    """Test EntitlementService.check_rate_limits() method."""

    @pytest.mark.asyncio
    async def test_check_rate_limits_within_limit(self):
        """Test that operations within rate limit are allowed."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None
        service._require_active_or_grace_subscription = AsyncMock()
        active_subscription = MagicMock()
        active_subscription.is_active.return_value = True
        active_subscription.is_in_grace_period.return_value = False
        service._subscription_repo.get_user_subscription = AsyncMock(return_value=active_subscription)

        with patch.object(service, '_get_user_plan') as mock_get_plan:
            mock_plan = MagicMock()
            mock_plan.get_requests_per_hour.return_value = 20
            mock_get_plan.return_value = mock_plan

            # Should not raise exception
            result = await service.check_rate_limits(
                user_id="user_123",
                operation="transcription",
            )

            assert result['allowed'] is True
            assert result['requests_per_hour'] == 20

    @pytest.mark.asyncio
    async def test_check_rate_limits_no_plan(self):
        """Test rate limits for users without a plan."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None
        service._require_active_or_grace_subscription = AsyncMock()
        active_subscription = MagicMock()
        active_subscription.is_active.return_value = True
        active_subscription.is_in_grace_period.return_value = False
        service._subscription_repo.get_user_subscription = AsyncMock(return_value=active_subscription)

        with patch.object(service, '_get_user_plan') as mock_get_plan:
            mock_get_plan.return_value = None

            # Should use default limits
            result = await service.check_rate_limits(
                user_id="user_123",
                operation="transcription",
            )

            assert result['allowed'] is True
            assert result['requests_per_hour'] == 10  # Default limit

    @pytest.mark.asyncio
    async def test_check_rate_limits_returns_operation(self):
        """Test that rate limit check returns the operation type."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None
        service._require_active_or_grace_subscription = AsyncMock()
        active_subscription = MagicMock()
        active_subscription.is_active.return_value = True
        active_subscription.is_in_grace_period.return_value = False
        service._subscription_repo.get_user_subscription = AsyncMock(return_value=active_subscription)

        with patch.object(service, '_get_user_plan') as mock_get_plan:
            mock_get_plan.return_value = None

            result = await service.check_rate_limits(
                user_id="user_123",
                operation="ai_feature",
            )

            assert result['operation'] == "ai_feature"


class TestEntitlementServiceGracePeriod:
    """Test EntitlementService.is_in_grace_period() method."""

    @pytest.mark.asyncio
    async def test_is_in_grace_period_active_subscription(self):
        """Test that active subscriptions are not in grace period."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None

        with patch.object(service, '_subscription_repo') as mock_sub_repo:
            from datetime import UTC, datetime, timedelta
            mock_subscription = MagicMock(
                status="active",
                expires_at=datetime.now(UTC) + timedelta(days=10),
            )
            mock_subscription.is_in_grace_period.return_value = False
            mock_sub_repo.get_user_subscription = AsyncMock(return_value=mock_subscription)

            is_grace = await service.is_in_grace_period("user_123")

            assert is_grace is False

    @pytest.mark.asyncio
    async def test_is_in_grace_period_expired_within_grace(self):
        """Test that recently expired subscriptions are in grace period."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None

        with patch.object(service, '_subscription_repo') as mock_sub_repo:
            from datetime import UTC, datetime, timedelta
            mock_subscription = MagicMock(
                status="grace_period",
                expires_at=datetime.now(UTC) - timedelta(days=1),
                grace_period_ends_at=datetime.now(UTC) + timedelta(days=2),
            )
            mock_subscription.is_in_grace_period.return_value = True
            mock_sub_repo.get_user_subscription = AsyncMock(return_value=mock_subscription)

            is_grace = await service.is_in_grace_period("user_123")

            assert is_grace is True

    @pytest.mark.asyncio
    async def test_is_in_grace_period_expired_past_grace(self):
        """Test that subscriptions past grace period are not in grace."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None

        with patch.object(service, '_subscription_repo') as mock_sub_repo:
            from datetime import UTC, datetime, timedelta
            mock_subscription = MagicMock(
                status="expired",
                expires_at=datetime.now(UTC) - timedelta(days=10),
                grace_period_ends_at=datetime.now(UTC) - timedelta(days=5),
            )
            mock_subscription.is_in_grace_period.return_value = False
            mock_sub_repo.get_user_subscription = AsyncMock(return_value=mock_subscription)

            is_grace = await service.is_in_grace_period("user_123")

            assert is_grace is False


class TestEntitlementServiceGetUserPlan:
    """Test EntitlementService.get_user_plan() method."""

    @pytest.mark.asyncio
    async def test_get_user_plan_basic(self):
        """Test getting Basic plan details."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None
        service._require_active_or_grace_subscription = AsyncMock()
        active_subscription = MagicMock()
        active_subscription.is_active.return_value = True
        active_subscription.is_in_grace_period.return_value = False
        service._subscription_repo.get_user_subscription = AsyncMock(return_value=active_subscription)

        with patch.object(service, '_get_user_plan') as mock_get_plan:
            mock_plan = MagicMock(
                id="plan_basic",
                name="Basic",
                name_fa="پایه",
                tier=PlanTier.BASIC,
                credits=500,
                features={"ai_summary": False},
            )
            mock_plan.price.amount = 50000
            mock_get_plan.return_value = mock_plan

            with patch.object(service, '_subscription_repo') as mock_sub_repo:
                mock_subscription = MagicMock(
                    status=MagicMock(value="active"),
                    expires_at=None,
                )
                mock_sub_repo.get_user_subscription = AsyncMock(return_value=mock_subscription)

                plan = await service.get_user_plan("user_123")

                assert plan['tier'] == PlanTier.BASIC.value
                assert plan['credits'] == 500
                assert plan['features']["ai_summary"] is False

    @pytest.mark.asyncio
    async def test_get_user_plan_no_subscription(self):
        """Test getting plan for user without subscription."""
        session = AsyncMock(spec=AsyncSession)
        service = build_entitlement_service(session)
        service._rate_limiter = None
        service._require_active_or_grace_subscription = AsyncMock()
        active_subscription = MagicMock()
        active_subscription.is_active.return_value = True
        active_subscription.is_in_grace_period.return_value = False
        service._subscription_repo.get_user_subscription = AsyncMock(return_value=active_subscription)

        with patch.object(service, '_get_user_plan') as mock_get_plan:
            mock_get_plan.return_value = None

            plan = await service.get_user_plan("user_123")

            # Should return None for users without subscription
            assert plan is None
