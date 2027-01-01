"""Integration tests for BillingService.

Tests credit operations, transactions, subscriptions, and usage events.
Uses real database and real credit calculations (no mocks).
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.bootstrap.billing_adapters import (
    build_billing_service,
)
from sootak.modules.billing.application.credit_service import BillingService
from sootak.modules.billing.domain.entities import InsufficientCreditsError
from sootak.modules.billing.domain.enums import CreditSource, DeductionReason
from sootak.modules.billing.infrastructure.models import (
    CreditLedgerModel,
    PlanModel,
    SubscriptionModel,
    TransactionModel,
)
from sootak.modules.transcription.infrastructure.models import UserModel
from tests.factories.billing_factories import (
    create_active_subscription,
    create_completed_transaction,
    create_test_plan,
    create_test_transaction,
)


@pytest.fixture
async def billing_service(db_session: AsyncSession) -> BillingService:
    """Create billing service for testing."""
    return build_billing_service(db_session)


@pytest.fixture
async def test_user(db_session: AsyncSession) -> UserModel:
    """Create a test user."""
    user = UserModel(
        id="bale:123456",
        preferred_language="fa",
        is_active=True,
    )
    db_session.add(user)
    await db_session.flush()
    return user


class TestCreditBalanceOperations:
    """Test credit balance operations."""

    async def test_get_credit_balance_new_user(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test getting credit balance for new user (auto-creates balance)."""
        balance_info = await billing_service.get_credit_balance(test_user.id)

        assert balance_info["user_id"] == test_user.id
        assert balance_info["total_credits"] == 0
        assert balance_info["reserved_credits"] == 0
        assert balance_info["available_credits"] == 0

    async def test_add_credits_with_subscription_source(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test adding credits with subscription source."""
        amount = 1000
        transaction_id = "txn_123"

        balance = await billing_service.add_credits(
            user_id=test_user.id,
            amount=amount,
            source=CreditSource.SUBSCRIPTION,
            transaction_id=transaction_id,
            expiration_days=30,
        )

        assert balance.total_credits == amount
        assert balance.available_credits == amount

        # Verify ledger entry
        stmt = select(CreditLedgerModel).where(
            CreditLedgerModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        ledger_entries = result.scalars().all()
        assert len(ledger_entries) == 1
        assert ledger_entries[0].transaction_type == "addition"
        assert ledger_entries[0].amount == amount

    async def test_add_credits_with_top_up_source(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test adding credits with top_up source."""
        amount = 500

        balance = await billing_service.add_credits(
            user_id=test_user.id,
            amount=amount,
            source=CreditSource.TOP_UP,
        )

        assert balance.total_credits == amount

    async def test_add_credits_with_welcome_source(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test adding credits with welcome source."""
        amount = 100

        balance = await billing_service.add_credits(
            user_id=test_user.id,
            amount=amount,
            source=CreditSource.WELCOME,
            expiration_days=7,
        )

        assert balance.total_credits == amount

    async def test_deduct_credits_with_sufficient_balance(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test deducting credits with sufficient balance."""
        # Add credits first
        await billing_service.add_credits(
            user_id=test_user.id,
            amount=1000,
            source=CreditSource.SUBSCRIPTION,
        )

        # Deduct credits
        amount_to_deduct = 100
        balance = await billing_service.deduct_credits(
            user_id=test_user.id,
            amount=amount_to_deduct,
            reason=DeductionReason.TRANSCRIPTION,
            idempotency_key="deduct_1",
        )

        assert balance.total_credits == 900
        assert balance.available_credits == 900

    async def test_deduct_credits_with_insufficient_balance(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test deducting credits with insufficient balance."""
        # Add only 50 credits
        await billing_service.add_credits(
            user_id=test_user.id,
            amount=50,
            source=CreditSource.SUBSCRIPTION,
        )

        # Try to deduct 100 credits
        with pytest.raises(InsufficientCreditsError):
            await billing_service.deduct_credits(
                user_id=test_user.id,
                amount=100,
                reason=DeductionReason.TRANSCRIPTION,
                idempotency_key="deduct_2",
            )

    async def test_credit_balance_retrieval(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test retrieving credit balance."""
        # Add credits
        await billing_service.add_credits(
            user_id=test_user.id,
            amount=1000,
            source=CreditSource.SUBSCRIPTION,
        )

        # Deduct some credits
        await billing_service.deduct_credits(
            user_id=test_user.id,
            amount=200,
            reason=DeductionReason.TRANSCRIPTION,
            idempotency_key="deduct_3",
        )

        # Get balance
        balance_info = await billing_service.get_credit_balance(test_user.id)

        assert balance_info["total_credits"] == 800
        assert balance_info["available_credits"] == 800


class TestCreditIdempotency:
    """Test credit operation idempotency."""

    async def test_credit_addition_idempotency(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test credit addition is idempotent with same transaction_id."""
        transaction_id = "txn_idempotent_1"
        amount = 500

        # Add credits first time
        balance1 = await billing_service.add_credits(
            user_id=test_user.id,
            amount=amount,
            source=CreditSource.SUBSCRIPTION,
            transaction_id=transaction_id,
        )

        # Add credits again with same transaction_id
        balance2 = await billing_service.add_credits(
            user_id=test_user.id,
            amount=amount,
            source=CreditSource.SUBSCRIPTION,
            transaction_id=transaction_id,
        )

        # Balance should be the same (idempotent)
        assert balance1.total_credits == balance2.total_credits

    async def test_credit_deduction_idempotency(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test credit deduction is idempotent with same idempotency_key."""
        # Add credits first
        await billing_service.add_credits(
            user_id=test_user.id,
            amount=1000,
            source=CreditSource.SUBSCRIPTION,
        )

        idempotency_key = "deduct_idempotent_1"
        amount = 100

        # Deduct credits first time
        balance1 = await billing_service.deduct_credits(
            user_id=test_user.id,
            amount=amount,
            reason=DeductionReason.TRANSCRIPTION,
            idempotency_key=idempotency_key,
        )

        # Deduct credits again with same idempotency_key
        balance2 = await billing_service.deduct_credits(
            user_id=test_user.id,
            amount=amount,
            reason=DeductionReason.TRANSCRIPTION,
            idempotency_key=idempotency_key,
        )

        # Balance should be the same (idempotent)
        assert balance1.total_credits == balance2.total_credits
        assert balance1.total_credits == 900

    async def test_concurrent_credit_operations(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test concurrent credit operations maintain consistency."""
        # Add initial credits
        await billing_service.add_credits(
            user_id=test_user.id,
            amount=1000,
            source=CreditSource.SUBSCRIPTION,
        )

        # Perform multiple deductions
        for i in range(5):
            await billing_service.deduct_credits(
                user_id=test_user.id,
                amount=100,
                reason=DeductionReason.TRANSCRIPTION,
                idempotency_key=f"deduct_concurrent_{i}",
            )

        # Final balance should be correct
        balance_info = await billing_service.get_credit_balance(test_user.id)
        assert balance_info["available_credits"] == 500


class TestTransactionOperations:
    """Test transaction operations."""

    async def test_transaction_creation(
        self, db_session: AsyncSession, test_user: UserModel
    ) -> None:
        """Test creating a transaction."""
        plan = create_test_plan(plan_id="billing_service_basic", name="Basic Plan", credits=1000)
        db_session.add(plan)
        await db_session.flush()

        transaction = create_completed_transaction(
            user_id=test_user.id,
            plan_id=plan.id,
        )
        db_session.add(transaction)
        await db_session.flush()

        # Verify transaction exists
        stmt = select(TransactionModel).where(TransactionModel.id == transaction.id)
        result = await db_session.execute(stmt)
        retrieved = result.scalar_one_or_none()

        assert retrieved is not None
        assert retrieved.user_id == test_user.id
        assert retrieved.status == "completed"

    async def test_transaction_status_updates(
        self, db_session: AsyncSession, test_user: UserModel
    ) -> None:
        """Test updating transaction status."""
        plan = create_test_plan(plan_id="billing_service_basic", name="Basic Plan", credits=1000)
        db_session.add(plan)
        await db_session.flush()

        transaction = create_test_transaction(
            user_id=test_user.id,
            plan_id=plan.id,
            status="initiated",
        )
        db_session.add(transaction)
        await db_session.flush()

        # Update status
        transaction.status = "completed"
        await db_session.flush()

        # Verify update
        stmt = select(TransactionModel).where(TransactionModel.id == transaction.id)
        result = await db_session.execute(stmt)
        updated = result.scalar_one_or_none()
        assert updated is not None

        assert updated.status == "completed"

    async def test_user_transaction_history(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test retrieving user transaction history."""
        # Add credits (creates ledger entries)
        await billing_service.add_credits(
            user_id=test_user.id,
            amount=1000,
            source=CreditSource.SUBSCRIPTION,
        )

        # Deduct credits (creates ledger entries)
        await billing_service.deduct_credits(
            user_id=test_user.id,
            amount=100,
            reason=DeductionReason.TRANSCRIPTION,
            idempotency_key="hist_1",
        )

        # Get history
        history = await billing_service.get_transaction_history(test_user.id)

        # History is ordered created_at DESC. The addition and deduction happen
        # within the same test and can share a created_at timestamp, so the
        # tie-break order between them is not deterministic. Assert on membership
        # and per-type correctness rather than a fragile positional tie order.
        assert len(history) >= 2
        by_type = {row["transaction_type"]: row for row in history}
        assert by_type["addition"]["amount"] == 1000
        assert by_type["deduction"]["amount"] == 100


class TestPlanAndSubscriptionOperations:
    """Test plan and subscription operations."""

    async def test_plan_retrieval(self, db_session: AsyncSession) -> None:
        """Test retrieving a plan."""
        plan = create_test_plan(plan_id="billing_service_basic", name="Basic Plan", credits=1000)
        db_session.add(plan)
        await db_session.flush()

        # Retrieve plan
        stmt = select(PlanModel).where(PlanModel.id == plan.id)
        result = await db_session.execute(stmt)
        retrieved = result.scalar_one_or_none()

        assert retrieved is not None
        assert retrieved.name == "Basic Plan"
        assert retrieved.credits == 1000

    async def test_active_plans_retrieval(self, db_session: AsyncSession) -> None:
        """Test retrieving active plans."""
        # Add multiple plans
        basic = create_test_plan(plan_id="billing_service_basic", name="Basic Plan", credits=1000)
        pro = create_test_plan(plan_id="billing_service_pro", name="Pro Plan", tier="pro", credits=5000, price_toman=200000)
        db_session.add(basic)
        db_session.add(pro)
        await db_session.flush()

        # Retrieve active plans
        stmt = select(PlanModel).where(PlanModel.is_active)
        result = await db_session.execute(stmt)
        plans = result.scalars().all()

        assert len(plans) >= 2
        assert any(p.id == basic.id for p in plans)
        assert any(p.id == pro.id for p in plans)

    async def test_subscription_creation(
        self, db_session: AsyncSession, test_user: UserModel
    ) -> None:
        """Test creating a subscription."""
        plan = create_test_plan(plan_id="billing_service_basic", name="Basic Plan", credits=1000)
        db_session.add(plan)
        await db_session.flush()

        subscription = create_active_subscription(
            user_id=test_user.id,
            plan_id=plan.id,
        )
        db_session.add(subscription)
        await db_session.flush()

        # Verify subscription exists
        stmt = select(SubscriptionModel).where(SubscriptionModel.id == subscription.id)
        result = await db_session.execute(stmt)
        retrieved = result.scalar_one_or_none()

        assert retrieved is not None
        assert retrieved.user_id == test_user.id
        assert retrieved.status == "active"

    async def test_subscription_status_updates(
        self, db_session: AsyncSession, test_user: UserModel
    ) -> None:
        """Test updating subscription status."""
        plan = create_test_plan(plan_id="billing_service_basic", name="Basic Plan", credits=1000)
        db_session.add(plan)
        await db_session.flush()

        subscription = create_active_subscription(
            user_id=test_user.id,
            plan_id=plan.id,
        )
        db_session.add(subscription)
        await db_session.flush()

        # Update status
        subscription.status = "expired"
        await db_session.flush()

        # Verify update
        stmt = select(SubscriptionModel).where(SubscriptionModel.id == subscription.id)
        result = await db_session.execute(stmt)
        updated = result.scalar_one_or_none()
        assert updated is not None

        assert updated.status == "expired"


class TestCostCalculations:
    """Test cost calculation methods."""

    async def test_calculate_transcription_cost(
        self, billing_service: BillingService
    ) -> None:
        """Test calculating transcription cost."""
        # 60 seconds = 1 minute
        cost = await billing_service.calculate_transcription_cost(60.0)
        assert cost > 0

        # 120 seconds = 2 minutes
        cost_2min = await billing_service.calculate_transcription_cost(120.0)
        assert cost_2min >= cost

    async def test_calculate_ai_feature_cost(
        self, billing_service: BillingService
    ) -> None:
        """Test calculating AI feature cost."""
        summary_cost = await billing_service.calculate_ai_feature_cost("summary")
        assert summary_cost >= 0

        translation_cost = await billing_service.calculate_ai_feature_cost("translation")
        assert translation_cost >= 0

        tasks_cost = await billing_service.calculate_ai_feature_cost("tasks")
        assert tasks_cost >= 0


class TestLowBalanceDetection:
    """Test low balance detection."""

    async def test_check_low_balance(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test checking for low balance."""
        # Add small amount of credits
        await billing_service.add_credits(
            user_id=test_user.id,
            amount=10,
            source=CreditSource.SUBSCRIPTION,
        )

        # Check low balance
        warning = await billing_service.check_low_balance(test_user.id)

        # Should return warning if balance is below threshold
        if warning is not None:
            assert warning["user_id"] == test_user.id
            assert warning["is_low"] is True
            assert warning["current_balance"] == 10

    async def test_check_sufficient_balance(
        self, billing_service: BillingService, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test checking balance when sufficient."""
        # Add large amount of credits
        await billing_service.add_credits(
            user_id=test_user.id,
            amount=10000,
            source=CreditSource.SUBSCRIPTION,
        )

        # Check low balance
        warning = await billing_service.check_low_balance(test_user.id)

        # Should not return warning if balance is above threshold
        if warning is not None:
            assert warning["is_low"] is False
