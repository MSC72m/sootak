"""Billing application service."""

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.billing.domain.entities import CreditBalance
from sootak.modules.billing.domain.enums import CreditSource, DeductionReason
from sootak.modules.billing.domain.events import (
    CreditAdded,
    CreditDeducted,
    LowBalanceDetected,
)
from sootak.modules.billing.domain.value_objects import CreditAmount
from sootak.modules.billing.infrastructure.repositories import BillingRepository

logger = logging.getLogger(__name__)


class BillingService:
    """Service for billing operations."""
    
    def __init__(self, session: AsyncSession):
        self._session = session
        self._repository = BillingRepository(session)
        self._settings = get_settings()
    
    async def get_credit_balance(self, user_id: str) -> dict[str, Any]:
        """
        Get user's credit balance with minute equivalency.
        
        Returns:
            dict with credits, minutes, and balance details
        """
        balance = await self._repository.get_or_create_credit_balance(user_id)
        
        # Calculate minute equivalency
        cost_per_minute = self._settings.billing_transcription_cost_per_minute
        available_credits = balance.available_credits
        equivalent_minutes = available_credits / cost_per_minute if cost_per_minute > 0 else 0
        
        return {
            "user_id": user_id,
            "total_credits": balance.total_credits,
            "reserved_credits": balance.reserved_credits,
            "available_credits": available_credits,
            "equivalent_minutes": round(equivalent_minutes, 2),
            "last_deduction_at": balance.last_deduction_at,
            "last_addition_at": balance.last_addition_at,
        }
    
    async def add_credits(
        self,
        user_id: str,
        amount: int,
        source: CreditSource,
        transaction_id: str | None = None,
        expiration_days: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> CreditBalance:
        """
        Add credits to user's balance.
        
        Args:
            user_id: User ID
            amount: Credit amount to add
            source: Source of credits
            transaction_id: Related transaction ID
            expiration_days: Days until credits expire (None = never)
            metadata: Optional metadata
        
        Returns:
            Updated credit balance
        """
        # Calculate expiration
        expiration: datetime | None = None
        if expiration_days is not None:
            from datetime import UTC
            expiration = datetime.now(UTC) + timedelta(days=expiration_days)
        
        # Generate idempotency key
        idempotency_key = f"credit_add:{user_id}:{source.value}:{transaction_id or new_id('add')}"
        
        # Add credits
        balance = await self._repository.add_credits(
            user_id=user_id,
            amount=amount,
            source=source,
            transaction_id=transaction_id,
            expiration=expiration,
        )
        
        # Emit domain event
        event = CreditAdded(
            event_id=new_id("evt"),
            user_id=user_id,
            amount=amount,
            source=source,
            transaction_id=transaction_id,
            balance_after=balance.total_credits,
            expires_at=expiration,
        )
        logger.info(
            f"Credits added: user_id={user_id}, amount={amount}, source={source.value}, "
            f"balance={balance.total_credits}"
        )
        
        await self._session.commit()
        return balance
    
    async def deduct_credits(
        self,
        user_id: str,
        amount: int,
        reason: DeductionReason,
        idempotency_key: str,
        reference_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> CreditBalance:
        """
        Deduct credits from user's balance.
        
        Args:
            user_id: User ID
            amount: Credit amount to deduct
            reason: Reason for deduction
            idempotency_key: Idempotency key for deduplication
            reference_id: Related reference ID (e.g., transcription_id)
            metadata: Optional metadata
        
        Returns:
            Updated credit balance
        
        Raises:
            ValueError: If insufficient credits
        """
        # Deduct credits
        balance = await self._repository.deduct_credits(
            user_id=user_id,
            amount=amount,
            reason=reason.value,
            idempotency_key=idempotency_key,
            metadata=metadata,
        )
        
        # Emit domain event
        event = CreditDeducted(
            event_id=new_id("evt"),
            user_id=user_id,
            amount=amount,
            reason=reason,
            reference_id=reference_id,
            balance_after=balance.total_credits,
        )
        logger.info(
            f"Credits deducted: user_id={user_id}, amount={amount}, reason={reason.value}, "
            f"balance={balance.total_credits}"
        )
        
        # Check for low balance
        await self._check_low_balance_internal(user_id, balance)
        
        await self._session.commit()
        return balance
    
    async def get_transaction_history(
        self,
        user_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Get user's credit transaction history."""
        entries = await self._repository.get_credit_ledger(
            user_id=user_id, limit=limit, offset=offset
        )
        
        return [
            {
                "id": entry.id,
                "transaction_type": entry.transaction_type,
                "amount": entry.amount,
                "balance_after": entry.balance_after,
                "source": entry.source.value,
                "reference_id": entry.reference_id,
                "metadata": entry.metadata,
                "created_at": entry.created_at,
            }
            for entry in entries
        ]
    
    async def get_usage_history(
        self,
        user_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Get user's usage history (placeholder - will be implemented with usage events)."""
        # This will be implemented when we create the usage event worker
        return []
    
    async def process_usage_event(self, event: dict[str, Any]) -> None:
        """Process a usage event and deduct credits."""
        user_id = event["user_id"]
        event_type = event["event_type"]
        credits_to_deduct = event["credits_deducted"]
        reference_id = event.get("transcription_id") or event.get("feature_id")
        
        # Determine reason
        if event_type == "transcription":
            reason = DeductionReason.TRANSCRIPTION
        else:
            reason = DeductionReason.AI_FEATURE
        
        # Generate idempotency key
        idempotency_key = f"usage:{event['id']}"
        
        # Deduct credits
        try:
            await self.deduct_credits(
                user_id=user_id,
                amount=credits_to_deduct,
                reason=reason,
                idempotency_key=idempotency_key,
                reference_id=reference_id,
                metadata=event.get("metadata"),
            )
        except ValueError as exc:
            logger.error(f"Failed to deduct credits for usage event: {exc}")
            raise
    
    async def check_low_balance(self, user_id: str) -> dict[str, Any] | None:
        """
        Check if user has low balance and return warning details.
        
        Returns:
            dict with warning details if balance is low, None otherwise
        """
        balance = await self._repository.get_credit_balance(user_id)
        if balance is None:
            return None
        
        threshold = self._settings.billing_low_balance_threshold
        available = balance.available_credits
        
        if available <= threshold:
            cost_per_minute = self._settings.billing_transcription_cost_per_minute
            minutes_remaining = available / cost_per_minute if cost_per_minute > 0 else 0
            
            return {
                "user_id": user_id,
                "current_balance": available,
                "threshold": threshold,
                "minutes_remaining": round(minutes_remaining, 2),
                "is_low": True,
            }
        
        return None
    
    async def _check_low_balance_internal(
        self, user_id: str, balance: CreditBalance
    ) -> None:
        """Internal method to check and emit low balance event."""
        threshold = self._settings.billing_low_balance_threshold
        available = balance.available_credits
        
        if available <= threshold:
            cost_per_minute = self._settings.billing_transcription_cost_per_minute
            minutes_remaining = available / cost_per_minute if cost_per_minute > 0 else 0
            
            event = LowBalanceDetected(
                event_id=new_id("evt"),
                user_id=user_id,
                current_balance=available,
                threshold=threshold,
                equivalent_minutes=minutes_remaining,
            )
            logger.warning(
                f"Low balance detected: user_id={user_id}, balance={available}, "
                f"threshold={threshold}"
            )
            # TODO: Publish event to notification queue
    
    async def grant_welcome_credits(self, user_id: str) -> CreditBalance | None:
        """
        Grant welcome credits to new user.
        
        Returns:
            Updated balance if credits were granted, None if already granted
        """
        # Check if already granted (this should be checked at a higher level)
        welcome_amount = self._settings.billing_welcome_credits
        expiration_days = self._settings.billing_welcome_credits_expire_days
        
        balance = await self.add_credits(
            user_id=user_id,
            amount=welcome_amount,
            source=CreditSource.WELCOME,
            transaction_id=None,
            expiration_days=expiration_days,
            metadata={"welcome_grant": True},
        )
        
        logger.info(f"Welcome credits granted: user_id={user_id}, amount={welcome_amount}")
        return balance
    
    async def calculate_transcription_cost(self, duration_seconds: float) -> int:
        """Calculate cost for transcription based on duration."""
        cost_per_minute = self._settings.billing_transcription_cost_per_minute
        duration_minutes = duration_seconds / 60.0
        return max(1, int(duration_minutes * cost_per_minute))
    
    async def calculate_ai_feature_cost(self, feature_type: str) -> int:
        """Calculate cost for AI feature."""
        costs = {
            "summary": self._settings.billing_ai_summary_cost,
            "translation": self._settings.billing_ai_translation_cost,
            "tasks": self._settings.billing_ai_tasks_cost,
        }
        return costs.get(feature_type, 0)
