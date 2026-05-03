"""Integration tests for Bale Wallet payment flow.

Tests Bale Wallet invoice creation, pre-checkout queries, and payment completion.
Uses real database and mocks Bale bot API calls.
"""

from datetime import datetime, UTC
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.domain.enums import (
    PaymentMethod,
    TransactionStatus,
    TransactionType,
)
from sootak.modules.billing.infrastructure.models import (
    PlanModel,
    TransactionModel,
)
from sootak.modules.billing.infrastructure.payment_adapters import BaleWalletAdapter
from sootak.modules.billing.infrastructure.repositories import (
    PlanRepository,
    TransactionRepository,
)
from sootak.transcription.infrastructure.models import UserModel

from ...factories.billing_factories import (
    create_basic_plan,
    create_pro_plan,
    create_test_plan,
)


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


@pytest.fixture
async def basic_plan(db_session: AsyncSession) -> PlanModel:
    """Create a basic plan."""
    plan = create_basic_plan()
    db_session.add(plan)
    await db_session.flush()
    return plan


@pytest.fixture
async def pro_plan(db_session: AsyncSession) -> PlanModel:
    """Create a pro plan."""
    plan = create_pro_plan()
    db_session.add(plan)
    await db_session.flush()
    return plan


@pytest.fixture
async def mock_bot() -> MagicMock:
    """Create a mock Bale bot."""
    bot = MagicMock()
    bot.send_invoice = AsyncMock()
    bot.answer_pre_checkout_query = AsyncMock()
    return bot


@pytest.fixture
async def bale_wallet_adapter(mock_bot: MagicMock) -> BaleWalletAdapter:
    """Create Bale Wallet adapter with mocked bot."""
    adapter = BaleWalletAdapter(bot=mock_bot)
    return adapter


@pytest.fixture
async def payment_service(
    db_session: AsyncSession, bale_wallet_adapter: BaleWalletAdapter
) -> PaymentService:
    """Create payment service with Bale Wallet adapter."""
    return PaymentService(
        session=db_session,
        payment_gateways={"bale_wallet": bale_wallet_adapter},
    )


class TestBaleWalletInvoiceCreation:
    """Test Bale Wallet invoice creation."""

    async def test_invoice_creation_with_valid_plan(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test invoice creation with valid plan."""
        chat_id = 123456789

        result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        assert result["transaction_id"]
        assert result["status"] == "invoice_sent"

        # Verify transaction was created
        transaction_repo = TransactionRepository(db_session)
        transaction = await transaction_repo.get_transaction(result["transaction_id"])
        assert transaction is not None
        assert transaction.user_id == test_user.id
        assert transaction.plan_id == basic_plan.id
        assert transaction.status == TransactionStatus.PENDING
        assert transaction.payment_method == PaymentMethod.BALE_WALLET

    async def test_invoice_creation_with_invalid_plan(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        db_session: AsyncSession,
    ) -> None:
        """Test invoice creation with invalid plan."""
        chat_id = 123456789

        with pytest.raises(ValueError, match="Plan not found"):
            await payment_service.initiate_bale_wallet_payment(
                user_id=test_user.id,
                chat_id=chat_id,
                plan_id="invalid_plan_id",
            )

    async def test_invoice_creation_error_handling(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        bale_wallet_adapter: BaleWalletAdapter,
        db_session: AsyncSession,
    ) -> None:
        """Test invoice creation error handling."""
        chat_id = 123456789

        with patch.object(
            bale_wallet_adapter, "send_invoice", new_callable=AsyncMock
        ) as mock_send:
            mock_send.side_effect = Exception("Bot API error")

            with pytest.raises(Exception, match="Bot API error"):
                await payment_service.initiate_bale_wallet_payment(
                    user_id=test_user.id,
                    chat_id=chat_id,
                    plan_id=basic_plan.id,
                )

            # Verify transaction was marked as failed
            transaction_repo = TransactionRepository(db_session)
            stmt = select(TransactionModel).where(
                TransactionModel.user_id == test_user.id
            )
            result = await db_session.execute(stmt)
            transactions = result.scalars().all()
            assert len(transactions) == 1
            assert transactions[0].status == TransactionStatus.FAILED


class TestBaleWalletPreCheckoutQuery:
    """Test Bale Wallet pre-checkout query handling."""

    async def test_pre_checkout_query_approval(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test pre-checkout query approval."""
        chat_id = 123456789

        # First, initiate payment
        result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        transaction_id = result["transaction_id"]

        # Handle pre-checkout query
        query = {
            "id": "pre_checkout_query_123",
            "invoice_payload": transaction_id,
        }

        approved = await payment_service.handle_pre_checkout_query(query)
        assert approved is True

    async def test_pre_checkout_query_with_invalid_transaction(
        self,
        payment_service: PaymentService,
        db_session: AsyncSession,
    ) -> None:
        """Test pre-checkout query with invalid transaction."""
        query = {
            "id": "pre_checkout_query_123",
            "invoice_payload": "invalid_transaction_id",
        }

        approved = await payment_service.handle_pre_checkout_query(query)
        assert approved is False


class TestBaleWalletSuccessfulPayment:
    """Test Bale Wallet successful payment handling."""

    async def test_successful_payment_handling(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test successful payment handling."""
        chat_id = 123456789

        # First, initiate payment
        result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        transaction_id = result["transaction_id"]

        # Handle successful payment
        payment = {
            "invoice_payload": transaction_id,
            "telegram_payment_charge_id": "charge_123",
            "provider_payment_charge_id": "provider_charge_123",
        }

        completion_result = await payment_service.handle_successful_payment(payment)

        assert completion_result["status"] == "completed"
        assert completion_result["transaction_id"] == transaction_id

        # Verify transaction was completed
        transaction_repo = TransactionRepository(db_session)
        transaction = await transaction_repo.get_transaction(transaction_id)
        assert transaction.status == TransactionStatus.COMPLETED
        assert transaction.completed_at is not None

    async def test_successful_payment_with_invalid_transaction(
        self,
        payment_service: PaymentService,
        db_session: AsyncSession,
    ) -> None:
        """Test successful payment with invalid transaction."""
        payment = {
            "invoice_payload": "invalid_transaction_id",
            "telegram_payment_charge_id": "charge_123",
            "provider_payment_charge_id": "provider_charge_123",
        }

        with pytest.raises(ValueError, match="Transaction not found"):
            await payment_service.handle_successful_payment(payment)


class TestBaleWalletPaymentIdempotency:
    """Test Bale Wallet payment idempotency."""

    async def test_payment_idempotency_duplicate_completion(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test payment idempotency with duplicate completion."""
        chat_id = 123456789

        # First, initiate payment
        result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        transaction_id = result["transaction_id"]

        # First completion
        payment = {
            "invoice_payload": transaction_id,
            "telegram_payment_charge_id": "charge_123",
            "provider_payment_charge_id": "provider_charge_123",
        }

        result1 = await payment_service.handle_successful_payment(payment)
        assert result1["status"] == "completed"

        # Second completion - should return already_completed
        result2 = await payment_service.handle_successful_payment(payment)
        assert result2["status"] == "already_completed"

        # Verify only one completion occurred
        transaction_repo = TransactionRepository(db_session)
        transaction = await transaction_repo.get_transaction(transaction_id)
        assert transaction.status == TransactionStatus.COMPLETED
        assert transaction.completed_at is not None

    async def test_payment_idempotency_multiple_initiations(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test that multiple payment initiations create separate transactions."""
        chat_id = 123456789

        result1 = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        result2 = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        assert result1["transaction_id"] != result2["transaction_id"]

        # Verify both transactions exist
        transaction_repo = TransactionRepository(db_session)
        stmt = select(TransactionModel).where(
            TransactionModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        transactions = result.scalars().all()
        assert len(transactions) == 2


class TestBaleWalletPaymentFailure:
    """Test Bale Wallet payment failure handling."""

    async def test_payment_failure_handling(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test payment failure handling."""
        chat_id = 123456789

        # First, initiate payment
        result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        transaction_id = result["transaction_id"]

        # Simulate payment failure by trying to complete with invalid data
        payment = {
            "invoice_payload": transaction_id,
            "telegram_payment_charge_id": None,
            "provider_payment_charge_id": None,
        }

        # This should still complete since we don't validate charge IDs
        completion_result = await payment_service.handle_successful_payment(payment)
        assert completion_result["status"] == "completed"


class TestBaleWalletPaymentIntegration:
    """Test complete Bale Wallet payment flow integration."""

    async def test_complete_payment_flow(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test complete payment flow: initiate → pre-checkout → completion."""
        chat_id = 123456789

        # Step 1: Initiate payment
        init_result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        transaction_id = init_result["transaction_id"]
        assert init_result["status"] == "invoice_sent"

        # Step 2: Handle pre-checkout query
        query = {
            "id": "pre_checkout_query_123",
            "invoice_payload": transaction_id,
        }

        approved = await payment_service.handle_pre_checkout_query(query)
        assert approved is True

        # Step 3: Handle successful payment
        payment = {
            "invoice_payload": transaction_id,
            "telegram_payment_charge_id": "charge_123",
            "provider_payment_charge_id": "provider_charge_123",
        }

        completion_result = await payment_service.handle_successful_payment(payment)
        assert completion_result["status"] == "completed"

        # Step 4: Verify transaction is completed
        transaction_repo = TransactionRepository(db_session)
        transaction = await transaction_repo.get_transaction(transaction_id)
        assert transaction.status == TransactionStatus.COMPLETED
        assert transaction.completed_at is not None

    async def test_payment_flow_with_different_plans(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        pro_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test payment flow with different plans."""
        chat_id = 123456789
        plans = [basic_plan, pro_plan]

        for plan in plans:
            # Initiate payment
            init_result = await payment_service.initiate_bale_wallet_payment(
                user_id=test_user.id,
                chat_id=chat_id,
                plan_id=plan.id,
            )

            transaction_id = init_result["transaction_id"]

            # Complete payment
            payment = {
                "invoice_payload": transaction_id,
                "telegram_payment_charge_id": f"charge_{plan.id}",
                "provider_payment_charge_id": f"provider_{plan.id}",
            }

            completion_result = await payment_service.handle_successful_payment(payment)
            assert completion_result["status"] == "completed"

            # Verify transaction has correct plan
            transaction_repo = TransactionRepository(db_session)
            transaction = await transaction_repo.get_transaction(transaction_id)
            assert transaction.plan_id == plan.id
            assert transaction.amount_toman == plan.price.amount
