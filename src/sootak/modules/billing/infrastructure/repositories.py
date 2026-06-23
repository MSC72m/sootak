"""Repositories for billing module."""

from datetime import UTC, datetime, timedelta
import logging
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.ids import new_id
from sootak.modules.billing.domain.entities import (
    CreditBalance,
    CreditExpiration,
    CreditLedgerEntry,
    Plan,
    Subscription,
    Transaction,
)
from sootak.modules.billing.domain.enums import (
    CreditSource,
    PaymentMethod,
    PlanTier,
    SubscriptionStatus,
    TransactionStatus,
    TransactionType,
)
from sootak.modules.billing.domain.value_objects import Price
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditExpirationModel,
    CreditLedgerModel,
    PlanModel,
    SubscriptionModel,
    TransactionModel,
)


logger = logging.getLogger(__name__)


class BillingRepository:
    """Repository for credit balance and ledger operations."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_credit_balance(self, user_id: str) -> CreditBalance | None:
        """Get credit balance for a user."""
        row = await self._session.get(CreditBalanceModel, user_id)
        if row is None:
            return None
        return _credit_balance_to_entity(row)

    async def create_credit_balance(self, user_id: str) -> CreditBalance:
        """Create a new credit balance for a user."""
        row = CreditBalanceModel(
            user_id=user_id,
            total_credits=0,
            reserved_credits=0,
        )
        self._session.add(row)
        await self._session.flush()
        return _credit_balance_to_entity(row)

    async def get_or_create_credit_balance(self, user_id: str) -> CreditBalance:
        """Get or create credit balance for a user."""
        balance = await self.get_credit_balance(user_id)
        if balance is None:
            balance = await self.create_credit_balance(user_id)
        return balance

    async def add_credits(
        self,
        user_id: str,
        amount: int,
        source: CreditSource,
        transaction_id: str | None,
        expiration: datetime | None,
        idempotency_key: str | None = None,
    ) -> CreditBalance:
        """Add credits to user balance with expiration tracking."""
        # Idempotency check
        if idempotency_key and await self.event_already_processed(idempotency_key):
            balance = await self.get_credit_balance(user_id)
            if balance is None:
                raise ValueError(f"User {user_id} has no credit balance")
            return balance

        # Get or create balance
        balance = await self.get_credit_balance(user_id)
        if balance is None:
            balance = await self.create_credit_balance(user_id)

        # Update balance
        balance.add(amount)

        # Update database
        stmt = (
            update(CreditBalanceModel)
            .where(CreditBalanceModel.user_id == user_id)
            .values(
                total_credits=balance.total_credits,
                last_addition_at=balance.last_addition_at,
                updated_at=datetime.now(UTC),
            )
        )
        await self._session.execute(stmt)

        # Create ledger entry
        ledger_id = new_id("cld")
        effective_idempotency_key = idempotency_key or transaction_id or new_id("idem")
        ledger = CreditLedgerModel(
            id=ledger_id,
            user_id=user_id,
            transaction_type="addition",
            amount=amount,
            balance_after=balance.total_credits,
            source=source.value,
            reference_id=transaction_id,
            idempotency_key=effective_idempotency_key,
            metadata={"expiration": expiration.isoformat() if expiration else None},
        )
        self._session.add(ledger)

        # Create expiration tracking if applicable
        if expiration:
            exp_id = new_id("exp")
            expiration_row = CreditExpirationModel(
                id=exp_id,
                user_id=user_id,
                credits=amount,
                expires_at=expiration,
                source=source.value,
                source_id=transaction_id,
            )
            self._session.add(expiration_row)

        await self._session.commit()
        return balance

    async def deduct_credits(
        self,
        user_id: str,
        amount: int,
        reason: str,
        idempotency_key: str,
        metadata: dict[str, Any] | None = None,
    ) -> CreditBalance:
        """Deduct credits from user balance with FIFO expiration."""
        # Check idempotency
        if await self.event_already_processed(idempotency_key):
            logger.info(f"Event {idempotency_key} already processed, skipping deduction")
            balance = await self.get_credit_balance(user_id)
            if balance is None:
                raise ValueError(f"User {user_id} has no credit balance")
            return balance

        # Get balance
        balance = await self.get_credit_balance(user_id)
        if balance is None:
            raise ValueError(f"User {user_id} has no credit balance")

        # Deduct from balance
        balance.deduct(amount)

        # Process FIFO expiration
        await self._deduct_from_expirations(user_id, amount)

        # Update balance
        stmt = (
            update(CreditBalanceModel)
            .where(CreditBalanceModel.user_id == user_id)
            .values(
                total_credits=balance.total_credits,
                last_deduction_at=balance.last_deduction_at,
                updated_at=datetime.now(UTC),
            )
        )
        await self._session.execute(stmt)

        # Create ledger entry
        ledger_id = new_id("cld")
        ledger = CreditLedgerModel(
            id=ledger_id,
            user_id=user_id,
            transaction_type="deduction",
            amount=amount,
            balance_after=balance.total_credits,
            source=reason,
            reference_id=metadata.get("transcription_id") if metadata else None,
            idempotency_key=idempotency_key,
            extra_data=metadata,
        )
        self._session.add(ledger)

        await self._session.commit()
        return balance

    async def _deduct_from_expirations(self, user_id: str, amount: int) -> None:
        """Deduct credits from expiration buckets in FIFO order."""
        # Get unexpired credits ordered by expiration date (FIFO)
        stmt = (
            select(CreditExpirationModel)
            .where(
                and_(
                    CreditExpirationModel.user_id == user_id,
                    not CreditExpirationModel.is_expired,
                    CreditExpirationModel.credits > 0,
                )
            )
            .order_by(CreditExpirationModel.expires_at.asc())
        )
        result = await self._session.execute(stmt)
        expirations = result.scalars().all()

        remaining = amount
        for exp_row in expirations:
            if remaining <= 0:
                break

            deducted = min(remaining, exp_row.credits)
            exp_row.credits -= deducted
            remaining -= deducted

            if exp_row.credits == 0:
                exp_row.is_expired = True

        await self._session.flush()

    async def get_credit_ledger(
        self,
        user_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> list[CreditLedgerEntry]:
        """Get credit ledger entries for a user."""
        stmt = (
            select(CreditLedgerModel)
            .where(CreditLedgerModel.user_id == user_id)
            .order_by(CreditLedgerModel.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_credit_ledger_to_entity(row) for row in rows]

    async def get_credit_expirations(self, user_id: str) -> list[CreditExpiration]:
        """Get unexpired credit expirations for a user."""
        stmt = (
            select(CreditExpirationModel)
            .where(
                and_(
                    CreditExpirationModel.user_id == user_id,
                    not CreditExpirationModel.is_expired,
                )
            )
            .order_by(CreditExpirationModel.expires_at.asc())
        )
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_credit_expiration_to_entity(row) for row in rows]

    async def event_already_processed(self, idempotency_key: str) -> bool:
        """Check if an event has already been processed."""
        stmt = select(CreditLedgerModel).where(
            CreditLedgerModel.idempotency_key == idempotency_key
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none() is not None


class PlanRepository:
    """Repository for subscription plan operations."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_plan(self, plan_id: str) -> Plan | None:
        """Get a plan by ID."""
        row = await self._session.get(PlanModel, plan_id)
        if row is None:
            return None
        return _plan_to_entity(row)

    async def get_all_active_plans(self) -> list[Plan]:
        """Get all active plans."""
        stmt = select(PlanModel).where(PlanModel.is_active).order_by(PlanModel.credits)
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_plan_to_entity(row) for row in rows]

    async def create_plan(self, plan: Plan) -> Plan:
        """Create a new plan (admin only)."""
        row = PlanModel(
            id=plan.id,
            name=plan.name,
            name_fa=plan.name_fa,
            tier=plan.tier.value,
            credits=plan.credits,
            price_toman=plan.price.amount,
            validity_period_days=plan.validity_period_days,
            features=plan.features,
            is_active=plan.is_active,
        )
        self._session.add(row)
        await self._session.commit()
        await self._session.refresh(row)
        return _plan_to_entity(row)

    async def update_plan(self, plan_id: str, updates: dict[str, Any]) -> Plan | None:
        """Update a plan (admin only)."""
        row = await self._session.get(PlanModel, plan_id)
        if row is None:
            return None

        for key, value in updates.items():
            if hasattr(row, key):
                setattr(row, key, value)

        row.updated_at = datetime.now(UTC)
        await self._session.commit()
        await self._session.refresh(row)
        return _plan_to_entity(row)


class SubscriptionRepository:
    """Repository for subscription operations."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_user_subscription(self, user_id: str) -> Subscription | None:
        """Get active subscription for a user."""
        stmt = (
            select(SubscriptionModel)
            .where(
                and_(
                    SubscriptionModel.user_id == user_id,
                    or_(
                        SubscriptionModel.status == SubscriptionStatus.ACTIVE.value,
                        SubscriptionModel.status == SubscriptionStatus.GRACE_PERIOD.value,
                    ),
                )
            )
            .order_by(SubscriptionModel.created_at.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            return None
        return _subscription_to_entity(row)

    async def create_subscription(self, subscription: Subscription) -> Subscription:
        """Create a new subscription."""
        row = SubscriptionModel(
            id=subscription.id,
            user_id=subscription.user_id,
            plan_id=subscription.plan_id,
            status=subscription.status.value,
            started_at=subscription.started_at,
            expires_at=subscription.expires_at,
            grace_period_until=subscription.grace_period_until,
        )
        self._session.add(row)
        await self._session.commit()
        await self._session.refresh(row)
        return _subscription_to_entity(row)

    async def update_subscription(
        self, subscription_id: str, updates: dict[str, Any]
    ) -> Subscription | None:
        """Update a subscription."""
        row = await self._session.get(SubscriptionModel, subscription_id)
        if row is None:
            return None

        for key, value in updates.items():
            if hasattr(row, key):
                if key == "status" and isinstance(value, SubscriptionStatus):
                    setattr(row, key, value.value)
                else:
                    setattr(row, key, value)

        row.updated_at = datetime.now(UTC)
        await self._session.commit()
        await self._session.refresh(row)
        return _subscription_to_entity(row)

    async def get_expiring_subscriptions(self, days_until_expiry: int) -> list[Subscription]:
        """Get subscriptions expiring within specified days."""
        cutoff = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        target = cutoff + timedelta(days=days_until_expiry)

        stmt = (
            select(SubscriptionModel)
            .where(
                and_(
                    SubscriptionModel.status == SubscriptionStatus.ACTIVE.value,
                    SubscriptionModel.expires_at.isnot(None),
                    SubscriptionModel.expires_at <= target,
                    SubscriptionModel.expires_at >= cutoff,
                )
            )
            .order_by(SubscriptionModel.expires_at)
        )
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_subscription_to_entity(row) for row in rows]

    async def get_grace_period_subscriptions(self) -> list[Subscription]:
        """Get subscriptions in grace period."""
        stmt = select(SubscriptionModel).where(
            SubscriptionModel.status == SubscriptionStatus.GRACE_PERIOD.value
        )
        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_subscription_to_entity(row) for row in rows]


class TransactionRepository:
    """Repository for payment transaction operations."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def create_transaction(self, transaction: Transaction) -> Transaction:
        """Create a new transaction."""
        row = TransactionModel(
            id=transaction.id,
            user_id=transaction.user_id,
            type=transaction.type.value,
            plan_id=transaction.plan_id,
            amount_toman=transaction.amount_toman,
            credits_added=transaction.credits_added,
            payment_method=transaction.payment_method.value,
            status=transaction.status.value,
            payment_gateway_id=transaction.payment_gateway_id,
        )
        self._session.add(row)
        await self._session.commit()
        await self._session.refresh(row)
        return _transaction_to_entity(row)

    async def get_transaction(self, transaction_id: str) -> Transaction | None:
        """Get a transaction by ID."""
        row = await self._session.get(TransactionModel, transaction_id)
        if row is None:
            return None
        return _transaction_to_entity(row)

    async def get_transaction_by_gateway_id(self, gateway_id: str) -> Transaction | None:
        """Get a transaction by payment gateway ID."""
        stmt = select(TransactionModel).where(
            TransactionModel.payment_gateway_id == gateway_id
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            return None
        return _transaction_to_entity(row)

    async def update_transaction(
        self, transaction_id: str, updates: dict[str, Any]
    ) -> Transaction | None:
        """Update a transaction."""
        row = await self._session.get(TransactionModel, transaction_id)
        if row is None:
            return None

        for key, value in updates.items():
            if hasattr(row, key):
                if key == "status" and isinstance(value, TransactionStatus):
                    setattr(row, key, value.value)
                else:
                    setattr(row, key, value)

        row.updated_at = datetime.now(UTC)
        await self._session.commit()
        await self._session.refresh(row)
        return _transaction_to_entity(row)

    async def get_user_transactions(
        self,
        user_id: str,
        status: TransactionStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Transaction]:
        """Get transactions for a user with optional filtering."""
        stmt = select(TransactionModel).where(TransactionModel.user_id == user_id)

        if status:
            stmt = stmt.where(TransactionModel.status == status.value)

        stmt = stmt.order_by(TransactionModel.created_at.desc()).limit(limit).offset(offset)

        result = await self._session.execute(stmt)
        rows = result.scalars().all()
        return [_transaction_to_entity(row) for row in rows]


# Entity conversion functions


def _credit_balance_to_entity(row: CreditBalanceModel) -> CreditBalance:
    """Convert CreditBalanceModel to CreditBalance entity."""
    return CreditBalance(
        user_id=row.user_id,
        total_credits=row.total_credits,
        reserved_credits=row.reserved_credits,
        last_deduction_at=row.last_deduction_at,
        last_addition_at=row.last_addition_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _credit_ledger_to_entity(row: CreditLedgerModel) -> CreditLedgerEntry:
    """Convert CreditLedgerModel to CreditLedgerEntry entity."""
    return CreditLedgerEntry(
        id=row.id,
        user_id=row.user_id,
        transaction_type=row.transaction_type,
        amount=row.amount,
        balance_after=row.balance_after,
        source=CreditSource(row.source),
        reference_id=row.reference_id,
        idempotency_key=row.idempotency_key,
        metadata=row.metadata,
        created_at=row.created_at,
    )


def _credit_expiration_to_entity(row: CreditExpirationModel) -> CreditExpiration:
    """Convert CreditExpirationModel to CreditExpiration entity."""
    return CreditExpiration(
        id=row.id,
        user_id=row.user_id,
        credits=row.credits,
        expires_at=row.expires_at,
        source=CreditSource(row.source),
        source_id=row.source_id,
        is_expired=row.is_expired,
        created_at=row.created_at,
    )


def _plan_to_entity(row: PlanModel) -> Plan:
    """Convert PlanModel to Plan entity."""
    return Plan(
        id=row.id,
        name=row.name,
        name_fa=row.name_fa,
        tier=PlanTier(row.tier),
        credits=row.credits,
        price=Price(amount=row.price_toman, currency_code="IRT"),
        validity_period_days=row.validity_period_days,
        features=row.features,
        is_active=row.is_active,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _subscription_to_entity(row: SubscriptionModel) -> Subscription:
    """Convert SubscriptionModel to Subscription entity."""
    return Subscription(
        id=row.id,
        user_id=row.user_id,
        plan_id=row.plan_id,
        status=SubscriptionStatus(row.status),
        started_at=row.started_at,
        expires_at=row.expires_at,
        grace_period_until=row.grace_period_until,
        canceled_at=row.canceled_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _transaction_to_entity(row: TransactionModel) -> Transaction:
    """Convert TransactionModel to Transaction entity."""
    return Transaction(
        id=row.id,
        user_id=row.user_id,
        type=TransactionType(row.type),
        amount_toman=row.amount_toman,
        credits_added=row.credits_added,
        payment_method=PaymentMethod(row.payment_method),
        status=TransactionStatus(row.status),
        plan_id=row.plan_id,
        payment_gateway_id=row.payment_gateway_id,
        payment_gateway_response=row.payment_gateway_response,
        error_message=row.error_message,
        completed_at=row.completed_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
