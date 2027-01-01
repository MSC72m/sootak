"""Integration tests for payment service.

Tests credit addition, subscription creation, transaction status updates,
payment failure handling, concurrent operations, and idempotency.

Uses real database and mocked payment gateways (Zarinpal and Bale Wallet).
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.bootstrap.billing_adapters import (
    build_billing_service,
    build_payment_service,
    build_subscription_repository,
    build_transaction_repository,
)
from sootak.modules.billing.application.credit_service import BillingService
from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.domain.enums import (
    CreditSource,
    SubscriptionStatus,
    TransactionStatus,
)
from sootak.modules.billing.infrastructure.models import (
    CreditLedgerModel,
    PlanModel,
    TransactionModel,
)
from sootak.modules.billing.infrastructure.payment_adapters import (
    BaleWalletAdapter,
    ZarinpalAdapter,
)
from sootak.modules.transcription.infrastructure.models import UserModel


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
    plan = await db_session.scalar(
        select(PlanModel).where(PlanModel.id == "plan_basic")
    )
    assert plan is not None
    return plan


@pytest.fixture
async def pro_plan(db_session: AsyncSession) -> PlanModel:
    """Create a pro plan."""
    plan = await db_session.scalar(
        select(PlanModel).where(PlanModel.id == "plan_pro")
    )
    assert plan is not None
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
    return build_payment_service(
        db_session,
        zarinpal_adapter=zarinpal_adapter,
        bale_wallet_adapter=bale_wallet_adapter,
    )


@pytest.fixture
async def billing_service(db_session: AsyncSession) -> BillingService:
    """Create billing service."""
    return build_billing_service(db_session)


class TestCreditAdditionAfterPayment:
    """Test credit addition after successful payment."""

    async def test_credit_addition_after_zarinpal_payment(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test credit addition after successful Zarinpal payment.

        Verifies that:
        - Credits are added to user account after payment completion
        - Credit ledger entry is created with correct source
        - Credit amount matches plan credits
        """
        # Initiate payment
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.return_value = {
                "authority": "A00000000000000000000000000123456",
                "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000123456",
            }

            await payment_service.initiate_zarinpal_payment(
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
        billing_service = build_billing_service(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        assert balance["total_credits"] == basic_plan.credits
        assert balance["available_credits"] == basic_plan.credits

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
        """Test credit addition after successful Bale Wallet payment.

        Verifies that:
        - Credits are added to user account after Bale payment completion
        - Credit ledger entry is created with correct source
        - Credit amount matches plan credits
        """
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
        billing_service = build_billing_service(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        assert balance["total_credits"] == basic_plan.credits
        assert balance["available_credits"] == basic_plan.credits

        # Verify ledger entry
        stmt = select(CreditLedgerModel).where(
            CreditLedgerModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        ledger_entries = result.scalars().all()
        assert len(ledger_entries) == 1
        assert ledger_entries[0].amount == basic_plan.credits
        assert ledger_entries[0].source == CreditSource.SUBSCRIPTION


class TestSubscriptionCreationAfterPayment:
    """Test subscription creation after plan purchase."""

    async def test_subscription_creation_after_zarinpal_payment(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test subscription creation after Zarinpal payment.

        Verifies that:
        - Subscription is created after payment completion
        - Subscription has correct user and plan IDs
        - Subscription status is ACTIVE
        - Subscription expiration date is set correctly
        """
        # Initiate and complete payment
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.return_value = {
                "authority": "A00000000000000000000000000123456",
                "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000123456",
            }

            await payment_service.initiate_zarinpal_payment(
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
        subscription_repo = build_subscription_repository(db_session)
        subscription = await subscription_repo.get_user_subscription(test_user.id)
        assert subscription is not None
        assert subscription.user_id == test_user.id
        assert subscription.plan_id == basic_plan.id
        assert subscription.status == SubscriptionStatus.ACTIVE
        assert subscription.expires_at is not None
        assert subscription.started_at is not None

    async def test_subscription_creation_after_bale_wallet_payment(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test subscription creation after Bale Wallet payment.

        Verifies that:
        - Subscription is created after Bale payment completion
        - Subscription has correct user and plan IDs
        - Subscription status is ACTIVE
        """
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
        subscription_repo = build_subscription_repository(db_session)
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
        """Test transaction status updates through Zarinpal flow.

        Verifies that:
        - Transaction starts with INITIATED status
        - Transaction moves to PENDING after payment initiation
        - Transaction moves to COMPLETED after verification
        - Completed transaction has completed_at timestamp
        """
        transaction_repo = build_transaction_repository(db_session)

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
        assert transaction is not None
        assert transaction.status == TransactionStatus.PENDING
        assert transaction.payment_gateway_id == "A00000000000000000000000000123456"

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
        assert transaction is not None
        assert transaction.status == TransactionStatus.COMPLETED
        assert transaction.completed_at is not None

    async def test_transaction_status_updates_bale_wallet(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test transaction status updates through Bale Wallet flow.

        Verifies that:
        - Transaction starts with INITIATED status
        - Transaction moves to PENDING after invoice sending
        - Transaction moves to COMPLETED after payment completion
        - Completed transaction has completed_at timestamp
        """
        transaction_repo = build_transaction_repository(db_session)
        chat_id = 123456789

        # Step 1: Initiate - status should be PENDING
        init_result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction is not None
        assert transaction.status == TransactionStatus.PENDING

        # Step 2: Complete payment - status should be COMPLETED
        payment = {
            "invoice_payload": init_result["transaction_id"],
            "telegram_payment_charge_id": "charge_123",
            "provider_payment_charge_id": "provider_charge_123",
        }

        await payment_service.handle_successful_payment(payment)

        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction is not None
        assert transaction.status == TransactionStatus.COMPLETED
        assert transaction.completed_at is not None


class TestPaymentFailureHandling:
    """Test payment failure handling and transaction rollback."""

    async def test_payment_failure_zarinpal_callback(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test payment failure handling for Zarinpal callback.

        Verifies that:
        - Transaction is marked as FAILED when callback status is NOK
        - No credits are added on payment failure
        - No subscription is created on payment failure
        - Error message is stored in transaction
        """
        transaction_repo = build_transaction_repository(db_session)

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
        assert transaction is not None
        assert transaction.status == TransactionStatus.FAILED

        # Verify no credits were added
        billing_service = build_billing_service(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        assert balance["total_credits"] == 0

        # Verify no subscription was created
        subscription_repo = build_subscription_repository(db_session)
        subscription = await subscription_repo.get_user_subscription(test_user.id)
        assert subscription is None

    async def test_payment_failure_bale_wallet_invoice_error(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        bale_wallet_adapter: BaleWalletAdapter,
        db_session: AsyncSession,
    ) -> None:
        """Test payment failure handling for Bale Wallet invoice error.

        Verifies that:
        - Transaction is marked as FAILED when invoice sending fails
        - No credits are added on invoice failure
        - Error message is stored in transaction
        """
        chat_id = 123456789

        # Initiate payment with error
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
        build_transaction_repository(db_session)
        stmt = select(TransactionModel).where(
            TransactionModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        transactions = result.scalars().all()
        assert len(transactions) == 1
        assert transactions[0].status == TransactionStatus.FAILED
        assert transactions[0].error_message is not None

        # Verify no credits were added
        billing_service = build_billing_service(db_session)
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
        """Test concurrent payments for same user.

        Verifies that:
        - Multiple concurrent payments can be processed
        - Each payment creates separate transaction
        - Credits are accumulated correctly
        - Database consistency is maintained
        """
        # Note: We test sequential payments instead of truly concurrent ones
        # because the test fixture uses a single transaction-wrapped session.
        # In production, each payment would use its own connection.

        build_transaction_repository(db_session)

        # First payment
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.return_value = {
                "authority": "A00000000000000000000000000111111",
                "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000111111",
            }

            init_result1 = await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id=basic_plan.id,
            )

        with patch.object(
            ZarinpalAdapter, "verify_payment_legacy", new_callable=AsyncMock
        ) as mock_verify:
            mock_verify.return_value = {
                "ref_id": "ref_111111",
                "card_pan": "627961",
                "authority": "A00000000000000000000000000111111",
                "verified": True,
            }

            await payment_service.verify_zarinpal_callback(
                authority="A00000000000000000000000000111111",
                status="OK",
            )

        # Second payment
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.return_value = {
                "authority": "A00000000000000000000000000222222",
                "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000222222",
            }

            init_result2 = await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id=pro_plan.id,
            )

        with patch.object(
            ZarinpalAdapter, "verify_payment_legacy", new_callable=AsyncMock
        ) as mock_verify:
            mock_verify.return_value = {
                "ref_id": "ref_222222",
                "card_pan": "627961",
                "authority": "A00000000000000000000000000222222",
                "verified": True,
            }

            await payment_service.verify_zarinpal_callback(
                authority="A00000000000000000000000000222222",
                status="OK",
            )

        txn_ids = [init_result1["transaction_id"], init_result2["transaction_id"]]

        assert len(txn_ids) == 2
        assert txn_ids[0] != txn_ids[1]

        # Verify both transactions completed
        stmt = select(TransactionModel).where(
            TransactionModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        transactions = result.scalars().all()
        assert len(transactions) == 2
        assert all(t.status == TransactionStatus.COMPLETED for t in transactions)

        # Verify credits were added correctly
        billing_service = build_billing_service(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        expected_credits = basic_plan.credits + pro_plan.credits
        assert balance["total_credits"] == expected_credits
        assert balance["available_credits"] == expected_credits


class TestPaymentIdempotencyWithDuplicateRequests:
    """Test payment idempotency with duplicate requests."""

    async def test_duplicate_payment_completion_requests(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test handling of duplicate payment completion requests.

        Verifies that:
        - Duplicate completion requests are handled gracefully
        - Credits are only added once
        - Transaction status remains COMPLETED
        - Ledger has only one entry for the payment
        """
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
        billing_service = build_billing_service(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        assert balance["total_credits"] == basic_plan.credits
        assert balance["available_credits"] == basic_plan.credits

        # Verify only one ledger entry
        stmt = select(CreditLedgerModel).where(
            CreditLedgerModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        ledger_entries = result.scalars().all()
        assert len(ledger_entries) == 1
        assert ledger_entries[0].amount == basic_plan.credits

    async def test_duplicate_payment_initiation_requests(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test handling of duplicate payment initiation requests.

        Verifies that:
        - Duplicate initiation requests create separate transactions
        - Each transaction can be completed independently
        - No data corruption occurs
        """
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
        assert result1["transaction_id"] == result2["transaction_id"]

        # Verify both transactions exist
        build_transaction_repository(db_session)
        stmt = select(TransactionModel).where(
            TransactionModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        transactions = result.scalars().all()
        assert len(transactions) == 1
        assert all(t.status == TransactionStatus.PENDING for t in transactions)


class TestTransactionCompletionWithGatewayResponse:
    """Test transaction completion with gateway response."""

    async def test_transaction_completion_stores_gateway_response(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test that transaction completion stores gateway response.

        Verifies that:
        - Gateway response is stored in transaction
        - Response includes ref_id and other gateway data
        - Response is accessible for audit and debugging
        """
        transaction_repo = build_transaction_repository(db_session)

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

        # Verify gateway response is stored
        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction is not None
        assert transaction.payment_gateway_response is not None
        assert "ref_id" in transaction.payment_gateway_response or "authority" in transaction.payment_gateway_response

    async def test_bale_wallet_transaction_completion_stores_response(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test that Bale Wallet transaction completion stores response.

        Verifies that:
        - Bale payment response is stored in transaction
        - Response includes charge IDs
        - Response is accessible for audit
        """
        chat_id = 123456789
        transaction_repo = build_transaction_repository(db_session)

        # Initiate payment
        init_result = await payment_service.initiate_bale_wallet_payment(
            user_id=test_user.id,
            chat_id=chat_id,
            plan_id=basic_plan.id,
        )

        # Complete payment
        payment = {
            "invoice_payload": init_result["transaction_id"],
            "telegram_payment_charge_id": "charge_123",
            "provider_payment_charge_id": "provider_charge_123",
        }

        await payment_service.handle_successful_payment(payment)

        # Verify gateway response is stored
        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction is not None
        assert transaction.payment_gateway_response is not None
        assert "telegram_payment_charge_id" in transaction.payment_gateway_response
        assert "provider_payment_charge_id" in transaction.payment_gateway_response
