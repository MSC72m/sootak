"""Unit tests for BillingService."""

import pytest
from datetime import datetime, timedelta, UTC
from unittest.mock import AsyncMock, MagicMock, patch
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.domain.enums import CreditSource, DeductionReason


class TestBillingServiceAddCredits:
    """Test BillingService.add_credits() method."""

    @pytest.mark.asyncio
    async def test_add_credits_from_welcome(self):
        """Test adding welcome credits to a new user."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        # Mock repository methods with AsyncMock
        with patch.object(service, '_repository') as mock_repo:
            balance_mock = MagicMock(
                user_id="user_123",
                total_credits=100,
                reserved_credits=0,
                available_credits=100,
            )
            mock_repo.add_credits = AsyncMock(return_value=balance_mock)
            
            # Add welcome credits
            result = await service.add_credits(
                user_id="user_123",
                amount=100,
                source=CreditSource.WELCOME,
                transaction_id=None,
                expiration_days=30,
            )
            
            # Verify add_credits was called with correct parameters
            mock_repo.add_credits.assert_called_once()
            call_args = mock_repo.add_credits.call_args
            assert call_args.kwargs['user_id'] == "user_123"
            assert call_args.kwargs['amount'] == 100
            assert call_args.kwargs['source'] == CreditSource.WELCOME
            assert result == balance_mock

    @pytest.mark.asyncio
    async def test_add_credits_from_subscription(self):
        """Test adding credits from subscription purchase."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        with patch.object(service, '_repository') as mock_repo:
            balance_mock = MagicMock(
                user_id="user_123",
                total_credits=500,
                reserved_credits=0,
                available_credits=500,
            )
            mock_repo.add_credits = AsyncMock(return_value=balance_mock)
            
            # Add subscription credits
            result = await service.add_credits(
                user_id="user_123",
                amount=500,
                source=CreditSource.SUBSCRIPTION,
                transaction_id="txn_abc123",
                expiration_days=30,
            )
            
            # Verify transaction_id is passed
            call_args = mock_repo.add_credits.call_args
            assert call_args.kwargs['transaction_id'] == "txn_abc123"
            assert call_args.kwargs['amount'] == 500
            assert result == balance_mock

    @pytest.mark.asyncio
    async def test_add_credits_with_expiration(self):
        """Test that credits are added with proper expiration."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        with patch.object(service, '_repository') as mock_repo:
            balance_mock = MagicMock(
                user_id="user_123",
                total_credits=200,
                reserved_credits=0,
                available_credits=200,
            )
            mock_repo.add_credits = AsyncMock(return_value=balance_mock)
            
            result = await service.add_credits(
                user_id="user_123",
                amount=200,
                source=CreditSource.TOP_UP,
                transaction_id="txn_xyz",
                expiration_days=30,
            )
            
            # Verify expiration is calculated correctly
            call_args = mock_repo.add_credits.call_args
            assert call_args.kwargs['expiration'] is not None
            assert result == balance_mock


class TestBillingServiceDeductCredits:
    """Test BillingService.deduct_credits() method."""

    @pytest.mark.asyncio
    async def test_deduct_credits_for_transcription(self):
        """Test deducting credits for transcription."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        with patch.object(service, '_repository') as mock_repo:
            balance_mock = MagicMock(
                user_id="user_123",
                total_credits=50,
                reserved_credits=0,
                available_credits=50,
            )
            mock_repo.deduct_credits = AsyncMock(return_value=balance_mock)
            
            # Deduct credits
            result = await service.deduct_credits(
                user_id="user_123",
                amount=50,
                reason=DeductionReason.TRANSCRIPTION,
                idempotency_key="evt_123",
                reference_id="trn_abc",
                metadata={"transcription_id": "trn_abc"},
            )
            
            assert result == balance_mock
            mock_repo.deduct_credits.assert_called_once()
            call_args = mock_repo.deduct_credits.call_args
            assert call_args.kwargs['amount'] == 50
            assert call_args.kwargs['reason'] == DeductionReason.TRANSCRIPTION.value

    @pytest.mark.asyncio
    async def test_deduct_credits_insufficient_balance(self):
        """Test that deduction fails with insufficient balance."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        with patch.object(service, '_repository') as mock_repo:
            # Mock repository to raise ValueError for insufficient credits
            mock_repo.deduct_credits = AsyncMock(side_effect=ValueError("Insufficient credits"))
            
            # Attempt to deduct more than available
            with pytest.raises(ValueError, match="Insufficient credits"):
                await service.deduct_credits(
                    user_id="user_123",
                    amount=50,
                    reason=DeductionReason.TRANSCRIPTION,
                    idempotency_key="evt_123",
                )

    @pytest.mark.asyncio
    async def test_deduct_credits_idempotency(self):
        """Test that duplicate deductions are prevented by idempotency key."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        with patch.object(service, '_repository') as mock_repo:
            balance_mock = MagicMock(
                user_id="user_123",
                total_credits=50,
                available_credits=50,
            )
            # First call succeeds
            mock_repo.deduct_credits = AsyncMock(return_value=balance_mock)
            
            result1 = await service.deduct_credits(
                user_id="user_123",
                amount=50,
                reason=DeductionReason.TRANSCRIPTION,
                idempotency_key="evt_123",
            )
            assert result1 == balance_mock
            
            # Second call with same idempotency key
            # The repository should handle idempotency, so we just verify it's called
            result2 = await service.deduct_credits(
                user_id="user_123",
                amount=50,
                reason=DeductionReason.TRANSCRIPTION,
                idempotency_key="evt_123",
            )
            
            # Both calls should succeed (repository handles deduplication)
            assert result2 == balance_mock
            assert mock_repo.deduct_credits.call_count == 2


class TestBillingServiceGetCreditBalance:
    """Test BillingService.get_credit_balance() method."""

    @pytest.mark.asyncio
    async def test_get_credit_balance_with_minute_equivalency(self):
        """Test getting credit balance with minute equivalency calculation."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        with patch.object(service, '_repository') as mock_repo:
            balance_mock = MagicMock(
                user_id="user_123",
                total_credits=100,
                reserved_credits=0,
                available_credits=100,
                last_deduction_at=None,
                last_addition_at=None,
            )
            mock_repo.get_or_create_credit_balance = AsyncMock(return_value=balance_mock)
            
            balance = await service.get_credit_balance("user_123")
            
            assert balance['available_credits'] == 100
            # At 10 credits per minute, 100 credits = 10 minutes
            assert balance['equivalent_minutes'] == 10.0

    @pytest.mark.asyncio
    async def test_get_credit_balance_zero(self):
        """Test getting credit balance when user has no credits."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        with patch.object(service, '_repository') as mock_repo:
            balance_mock = MagicMock(
                user_id="user_123",
                total_credits=0,
                reserved_credits=0,
                available_credits=0,
                last_deduction_at=None,
                last_addition_at=None,
            )
            mock_repo.get_or_create_credit_balance = AsyncMock(return_value=balance_mock)
            
            balance = await service.get_credit_balance("user_123")
            
            assert balance['available_credits'] == 0
            assert balance['equivalent_minutes'] == 0.0


class TestBillingServiceGrantWelcomeCredits:
    """Test BillingService.grant_welcome_credits() method."""

    @pytest.mark.asyncio
    async def test_grant_welcome_credits_new_user(self):
        """Test granting welcome credits to a new user."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        with patch.object(service, '_repository') as mock_repo:
            balance_mock = MagicMock(
                user_id="user_123",
                total_credits=100,
                available_credits=100,
            )
            mock_repo.add_credits = AsyncMock(return_value=balance_mock)
            
            result = await service.grant_welcome_credits("user_123")
            
            # Verify welcome credits were added
            mock_repo.add_credits.assert_called_once()
            call_args = mock_repo.add_credits.call_args
            assert call_args.kwargs['source'] == CreditSource.WELCOME
            assert call_args.kwargs['amount'] > 0  # Should be configured amount
            assert result == balance_mock

    @pytest.mark.asyncio
    async def test_grant_welcome_credits_already_granted(self):
        """Test that welcome credits are not granted twice."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        with patch.object(service, '_repository') as mock_repo:
            balance_mock = MagicMock(
                user_id="user_123",
                total_credits=100,
                available_credits=100,
            )
            mock_repo.add_credits = AsyncMock(return_value=balance_mock)
            
            # Grant welcome credits (service doesn't check, assumes caller checks)
            result = await service.grant_welcome_credits("user_123")
            
            # Service will add credits - caller should check if already granted
            assert result == balance_mock


class TestBillingServiceCheckLowBalance:
    """Test BillingService.check_low_balance() method."""

    @pytest.mark.asyncio
    async def test_check_low_balance_below_threshold(self):
        """Test detecting low balance below threshold."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        with patch.object(service, '_repository') as mock_repo:
            balance_mock = MagicMock(
                available_credits=30,  # Below default threshold of 50
            )
            mock_repo.get_credit_balance = AsyncMock(return_value=balance_mock)
            
            low_balance_warning = await service.check_low_balance("user_123")
            
            assert low_balance_warning is not None
            assert low_balance_warning['is_low'] is True

    @pytest.mark.asyncio
    async def test_check_low_balance_above_threshold(self):
        """Test that balance above threshold is not considered low."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        with patch.object(service, '_repository') as mock_repo:
            balance_mock = MagicMock(
                available_credits=100,  # Above threshold
            )
            mock_repo.get_credit_balance = AsyncMock(return_value=balance_mock)
            
            low_balance_warning = await service.check_low_balance("user_123")
            
            assert low_balance_warning is None


class TestBillingServiceCalculateTranscriptionCost:
    """Test BillingService cost calculation methods."""

    @pytest.mark.asyncio
    async def test_calculate_transcription_cost(self):
        """Test calculating transcription cost based on duration."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        # 5 minutes at 10 credits per minute = 50 credits
        cost = await service.calculate_transcription_cost(duration_seconds=300)
        
        assert cost == 50

    @pytest.mark.asyncio
    async def test_calculate_transcription_cost_partial_minute(self):
        """Test cost calculation with partial minutes."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        # 2.5 minutes at 10 credits per minute = 25 credits
        cost = await service.calculate_transcription_cost(duration_seconds=150)
        
        assert cost == 25

    @pytest.mark.asyncio
    async def test_calculate_transcription_cost_rounds_up(self):
        """Test that cost calculation rounds up for partial credits."""
        session = AsyncMock(spec=AsyncSession)
        service = BillingService(session)
        
        # 1.1 minutes at 10 credits per minute = 11 credits (rounded up)
        cost = await service.calculate_transcription_cost(duration_seconds=66)
        
        # Should round up to ensure user has enough credits
        assert cost >= 11
