"""Integration tests for payment service integration.

Tests credit addition, subscription creation, and transaction status updates
through the complete payment flow.
"""

from datetime import datetime, UTC, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.domain.enums import (
    CreditSource,
    PaymentMethod,
    SubscriptionStatus,
    TransactionStatus,
    TransactionType,
)
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditLedgerModel,
    PlanModel,
    SubscriptionModel,
    TransactionModel,
)
from sootak.modules.billing.infrastructure.payment_adapters import (
    ZarinpalAdapter,
    BaleWalletAdapter,
)
from sootak.modules.billing.infrastructure.repositories import (
    PlanRepository,
    SubscriptionRepository,
    TransactionRepository,
)
from sootak.transcription.infrastructure.models import UserModel

from ...factories.billing_factories import (
    create_basic_plan,
    create_pro_plan,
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
async def zarinpal_adapter() -> ZarinpalAdapter:
    """Create Zarinpal adapter."""
    return ZarinpalAdapter()


@pytest.fixture
async def mock_bot() -> MagicMock:
    """Create a mock Bale bot."""
    bot = MagicMock()
    bot.send_invoice = AsyncMock()
    bot.answer_pre_checkout_query = AsyncMock()
    return bot


@pytest.fixture
async def bale_wallet_adapter(mock_bot: MagicMock) -> BaleWalletAdapter:
    """Create Bale Wallet adapter."""
    return BaleWalletAdapter(bot=mock_bot)


@pytest.fixture
async def payment_service(
    db_session: AsyncSession,
    zarinpal_adapter: ZarinpalAdapter,
    bale_wallet_adapter: BaleWalletAdapter,
) -> PaymentService:
    """Create payment service with both adapters."""
    return PaymentService(
        session=db_session,
        payment_gateways={
            "zarinpal": zarinpal_adapter,
            "bale_wallet": bale_wallet_adapter,
        },
    )


@pytest.fixture
async def billing_service(db_session: AsyncSession) -> BillingService:
    """Create billing service."""
    return BillingService(db_session)


class TestCreditAdditionAfterPayment:
    """Test credit addition after successful payment."""

    async def test_credit_addition_after_zarinpal_payment(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test credit addition after successful Zarinpal payment."""
        # Initiate payment
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.return_value = {
                "authority": "A00000000000000000000000000123456",
                "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000123456",
            }

            init_result = await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id=basic_plan.id,
            )

        # Verify callback and complete payment
        with patch.object(
            ZarinpalAdapter, "verify_payment_legacy", new_callable=AsyncMock
        ) as mock_verify:
            mock_verify.return_value = {
                "ref_id": "123456789",
                "card_pan": "627961",
                "authority": "A00000000000000000000000000123456",
                "verified": True,
            }

            await payment_service.verify_zarinpal_callback(
                authority="A00000000000000000000000000123456",
                status="OK",
            )

        # Verify credits were added
        billing_service = BillingService(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        assert balance["total_credits"] == basic_plan.credits

        # Verify ledger entry
        stmt = select(CreditLedgerModel).where(
            CreditLedgerModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        ledger_entries = result.scalars().all()
        assert len(ledger_entries) == 1
        assert ledger_entries[0].amount == basic_plan.credits
        assert ledger_entries[0].source == CreditSource.SUBSCRIPTION

    async def test_credit_addition_after_bale_wallet_payment(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test credit addition after successful Bale Wallet payment."""
        chat_id = 123456789

        # Initiate payment
        init_result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        transaction_id = init_result["transaction_id"]

        # Complete payment
        payment = {
            "invoice_payload": transaction_id,
            "telegram_payment_charge_id": "charge_123",
            "provider_payment_charge_id": "provider_charge_123",
        }

        await payment_service.handle_successful_payment(payment)

        # Verify credits were added
        billing_service = BillingService(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        assert balance["total_credits"] == basic_plan.credits

        # Verify ledger entry
        stmt = select(CreditLedgerModel).where(
            CreditLedgerModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        ledger_entries = result.scalars().all()
        assert len(ledger_entries) == 1
        assert ledger_entries[0].amount == basic_plan.credits


class TestSubscriptionCreationAfterPayment:
    """Test subscription creation after plan purchase."""

    async def test_subscription_creation_after_zarinpal_payment(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test subscription creation after Zarinpal payment."""
        # Initiate and complete payment
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.return_value = {
                "authority": "A00000000000000000000000000123456",
                "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000123456",
            }

            init_result = await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id=basic_plan.id,
            )

        with patch.object(
            ZarinpalAdapter, "verify_payment_legacy", new_callable=AsyncMock
        ) as mock_verify:
            mock_verify.return_value = {
                "ref_id": "123456789",
                "card_pan": "627961",
                "authority": "A00000000000000000000000000123456",
                "verified": True,
            }

            await payment_service.verify_zarinpal_callback(
                authority="A00000000000000000000000000123456",
                status="OK",
            )

        # Verify subscription was created
        subscription_repo = SubscriptionRepository(db_session)
        subscription = await subscription_repo.get_user_subscription(test_user.id)
        assert subscription is not None
        assert subscription.user_id == test_user.id
        assert subscription.plan_id == basic_plan.id
        assert subscription.status == SubscriptionStatus.ACTIVE
        assert subscription.expires_at is not None

    async def test_subscription_creation_after_bale_wallet_payment(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test subscription creation after Bale Wallet payment."""
        chat_id = 123456789

        # Initiate and complete payment
        init_result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        payment = {
            "invoice_payload": init_result["transaction_id"],
            "telegram_payment_charge_id": "charge_123",
            "provider_payment_charge_id": "provider_charge_123",
        }

        await payment_service.handle_successful_payment(payment)

        # Verify subscription was created
        subscription_repo = SubscriptionRepository(db_session)
        subscription = await subscription_repo.get_user_subscription(test_user.id)
        assert subscription is not None
        assert subscription.user_id == test_user.id
        assert subscription.plan_id == basic_plan.id
        assert subscription.status == SubscriptionStatus.ACTIVE


class TestTransactionStatusUpdates:
    """Test transaction status updates through payment flow."""

    async def test_transaction_status_updates_zarinpal(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test transaction status updates through Zarinpal flow."""
        transaction_repo = TransactionRepository(db_session)

        # Step 1: Initiate - status should be PENDING
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.return_value = {
                "authority": "A00000000000000000000000000123456",
                "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000123456",
            }

            init_result = await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id=basic_plan.id,
            )

        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction.status == TransactionStatus.PENDING

        # Step 2: Verify callback - status should be COMPLETED
        with patch.object(
            ZarinpalAdapter, "verify_payment_legacy", new_callable=AsyncMock
        ) as mock_verify:
            mock_verify.return_value = {
                "ref_id": "123456789",
                "card_pan": "627961",
                "authority": "A00000000000000000000000000123456",
                "verified": True,
            }

            await payment_service.verify_zarinpal_callback(
                authority="A00000000000000000000000000123456",
                status="OK",
            )

        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction.status == TransactionStatus.COMPLETED
        assert transaction.completed_at is not None

    async def test_transaction_status_updates_bale_wallet(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test transaction status updates through Bale Wallet flow."""
        transaction_repo = TransactionRepository(db_session)
        chat_id = 123456789

        # Step 1: Initiate - status should be PENDING
        init_result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction.status == TransactionStatus.PENDING

        # Step 2: Complete payment - status should be COMPLETED
        payment = {
            "invoice_payload": init_result["transaction_id"],
            "telegram_payment_charge_id": "charge_123",
            "provider_payment_charge_id": "provider_charge_123",
        }

        await payment_service.handle_successful_payment(payment)

        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction.status == TransactionStatus.COMPLETED
        assert transaction.completed_at is not None


class TestPaymentFailureHandling:
    """Test payment failure handling and transaction rollback."""

    async def test_payment_failure_zarinpal(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test payment failure handling for Zarinpal."""
        transaction_repo = TransactionRepository(db_session)

        # Initiate payment
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.return_value = {
                "authority": "A00000000000000000000000000123456",
                "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000123456",
            }

            init_result = await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id=basic_plan.id,
            )

        # Verify callback with failed status
        result = await payment_service.verify_zarinpal_callback(
            authority="A00000000000000000000000000123456",
            status="NOK",
        )

        assert result["verified"] is False

        # Verify transaction is marked as failed
        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction.status == TransactionStatus.FAILED

        # Verify no credits were added
        billing_service = BillingService(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        assert balance["total_credits"] == 0

    async def test_payment_failure_bale_wallet(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        bale_wallet_adapter: BaleWalletAdapter,
        db_session: AsyncSession,
    ) -> None:
        """Test payment failure handling for Bale Wallet."""
        chat_id = 123456789

        # Initiate payment
        with patch.object(
            bale_wallet_adapter, "send_invoice", new_callable=AsyncMock
        ) as mock_send:
            mock_send.side_effect = Exception("Bot API error")

            with pytest.raises(Exception):
                await payment_service.initiate_bale_wallet_payment(
                    user_id=test_user.id,
                    chat_id=chat_id,
                    plan_id=basic_plan.id,
                )

        # Verify transaction is marked as failed
        transaction_repo = TransactionRepository(db_session)
        stmt = select(TransactionModel).where(
            TransactionModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        transactions = result.scalars().all()
        assert len(transactions) == 1
        assert transactions[0].status == TransactionStatus.FAILED

        # Verify no credits were added
        billing_service = BillingService(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        assert balance["total_credits"] == 0


class TestConcurrentPaymentOperations:
    """Test concurrent payment operations."""

    async def test_concurrent_payments_same_user(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        pro_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test concurrent payments for same user."""
        import asyncio

        async def initiate_and_complete_payment(plan: PlanModel, authority: str):
            with patch.object(
                ZarinpalAdapter, "request_payment", new_callable=AsyncMock
            ) as mock_request:
                mock_request.return_value = {
                    "authority": authority,
                    "payment_url": f"https://sandbox.zarinpal.com/pg/StartPay/{authority}",
                }

                init_result = await payment_service.initiate_zarinpal_payment(
                    user_id=test_user.id,
                    plan_id=plan.id,
                )

            with patch.object(
                ZarinpalAdapter, "verify_payment_legacy", new_callable=AsyncMock
            ) as mock_verify:
                mock_verify.return_value = {
                    "ref_id": f"ref_{authority}",
                    "card_pan": "627961",
                    "authority": authority,
                    "verified": True,
                }

                await payment_service.verify_zarinpal_callback(
                    authority=authority,
                    status="OK",
                )

            return init_result["transaction_id"]

        # Run concurrent payments
        txn_ids = await asyncio.gather(
            initiate_and_complete_payment(basic_plan, "A00000000000000000000000000111111"),
            initiate_and_complete_payment(pro_plan, "A00000000000000000000000000222222"),
        )

        assert len(txn_ids) == 2
        assert txn_ids[0] != txn_ids[1]

        # Verify both transactions completed
        transaction_repo = TransactionRepository(db_session)
        stmt = select(TransactionModel).where(
            TransactionModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        transactions = result.scalars().all()
        assert len(transactions) == 2
        assert all(t.status == TransactionStatus.COMPLETED for t in transactions)

        # Verify credits were added correctly
        billing_service = BillingService(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        expected_credits = basic_plan.credits + pro_plan.credits
        assert balance["total_credits"] == expected_credits


class TestPaymentIdempotencyWithDuplicateRequests:
    """Test payment idempotency with duplicate requests."""

    async def test_duplicate_payment_initiation_requests(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test handling of duplicate payment initiation requests."""
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.return_value = {
                "authority": "A00000000000000000000000000123456",
                "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000123456",
            }

            # First request
            result1 = await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id=basic_plan.id,
            )

            # Second request (duplicate)
            result2 = await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id=basic_plan.id,
            )

        # Both should succeed but create different transactions
        assert result1["transaction_id"] != result2["transaction_id"]

        # Verify both transactions exist
        transaction_repo = TransactionRepository(db_session)
        stmt = select(TransactionModel).where(
            TransactionModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        transactions = result.scalars().all()
        assert len(transactions) == 2

    async def test_duplicate_payment_completion_requests(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test handling of duplicate payment completion requests."""
        chat_id = 123456789

        # Initiate payment
        init_result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        transaction_id = init_result["transaction_id"]

        payment = {
            "invoice_payload": transaction_id,
            "telegram_payment_charge_id": "charge_123",
            "provider_payment_charge_id": "provider_charge_123",
        }

        # First completion
        result1 = await payment_service.handle_successful_payment(payment)
        assert result1["status"] == "completed"

        # Second completion (duplicate)
        result2 = await payment_service.handle_successful_payment(payment)
        assert result2["status"] == "already_completed"

        # Verify credits were only added once
        billing_service = BillingService(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        assert balance["total_credits"] == basic_plan.credits

        # Verify only one ledger entry
        stmt = select(CreditLedgerModel).where(
            CreditLedgerModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        ledger_entries = result.scalars().all()
        assert len(ledger_entries) == 1
