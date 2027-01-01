"""Integration tests for payment service integration.

Tests credit addition, subscription creation, and transaction status updates
through the complete payment flow.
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
        """Test credit addition after successful Zarinpal payment."""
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
        billing_service = build_billing_service(db_session)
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
        """Test transaction status updates through Zarinpal flow."""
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
        """Test transaction status updates through Bale Wallet flow."""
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

    async def test_payment_failure_zarinpal(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test payment failure handling for Zarinpal."""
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
        build_transaction_repository(db_session)
        stmt = select(TransactionModel).where(
            TransactionModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        transactions = result.scalars().all()
        assert len(transactions) == 1
        assert transactions[0].status == TransactionStatus.FAILED

        # Verify no credits were added
        billing_service = build_billing_service(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        assert balance["total_credits"] == 0


class TestConcurrentPaymentOperations:
    """Test concurrent payment operations."""

    async def test_concurrent_payments_same_user(
        self,
        migrated_postgres_dsn: str,
    ) -> None:
        """Two concurrent Zarinpal settlements for one user, each on its OWN session.

        Rewritten off the shared-session anti-pattern: a single ``AsyncSession``
        cannot be driven concurrently (``asyncio.gather`` over one session raises
        ``IllegalStateChangeError``). Mirroring the green harness concurrency
        tests (``test_callback_concurrency.py``), each gathered callback builds an
        independent session + ``PaymentService`` on its own connection, and only
        the un-owned Zarinpal HTTP transport is faked (fixture-backed). The
        billing repository serializes the shared balance row under
        ``SELECT ... FOR UPDATE``, so both settlements credit the user exactly
        once and the totals sum correctly.
        """
        import asyncio
        import uuid

        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from sootak.modules.billing.domain.entities import Transaction
        from sootak.modules.billing.domain.enums import (
            PaymentMethod,
            TransactionType,
        )
        from tests.integration.payment.test_zarinpal_fake_offline import (
            FakeZarinpalTransport,
            _adapter,
            _load,
        )

        engine = create_async_engine(migrated_postgres_dsn, pool_size=5, max_overflow=5)
        maker = async_sessionmaker(
            bind=engine, class_=AsyncSession, expire_on_commit=False
        )
        user_id = f"bale:{uuid.uuid4().hex[:12]}"
        amount_toman, credits = 1000, 100
        authorities = ["S" + "1" * 35, "S" + "2" * 35]

        def _verify_payload(ref_id: int) -> dict:
            payload = _load("verify_success_code_100.json")
            payload["data"] = {**payload["data"], "ref_id": ref_id}
            return payload

        async def _seed_pending(authority: str, txn_id: str) -> None:
            async with maker() as session:
                repo = build_transaction_repository(session)
                await repo.create_transaction(
                    Transaction(
                        id=txn_id,
                        user_id=user_id,
                        type=TransactionType.TOP_UP,
                        amount_toman=amount_toman,
                        credits_added=credits,
                        payment_method=PaymentMethod.ZARINPAL,
                        status=TransactionStatus.PENDING,
                    )
                )
                await repo.update_transaction(
                    transaction_id=txn_id, updates={"payment_gateway_id": authority}
                )
                await session.commit()

        async def _settle(authority: str, ref_id: int) -> dict:
            async with maker() as session:
                transport = FakeZarinpalTransport(
                    verify_queue=[(_verify_payload(ref_id), 200)]
                )
                service = build_payment_service(
                    session=session, zarinpal_adapter=_adapter(transport)
                )
                return await service.verify_zarinpal_callback(
                    authority=authority, status="OK"
                )

        try:
            async with maker() as session:
                session.add(
                    UserModel(id=user_id, preferred_language="fa", is_active=True)
                )
                await session.commit()

            txn_ids = [f"txn_{uuid.uuid4().hex[:12]}" for _ in authorities]
            await asyncio.gather(
                _seed_pending(authorities[0], txn_ids[0]),
                _seed_pending(authorities[1], txn_ids[1]),
            )

            results = await asyncio.gather(
                _settle(authorities[0], 275350001),
                _settle(authorities[1], 275350002),
            )

            assert all(r["status"] == "completed" for r in results), results
            assert all(r["verified"] for r in results), results

            async with maker() as session:
                stmt = select(TransactionModel).where(
                    TransactionModel.user_id == user_id
                )
                transactions = (await session.execute(stmt)).scalars().all()
                # The two distinct, pre-seeded pending authorities are both
                # legitimate purchases, so each completes its own transaction.
                assert len(transactions) == 2
                assert all(
                    t.status == TransactionStatus.COMPLETED for t in transactions
                )

                balance = await build_billing_service(session).get_credit_balance(
                    user_id
                )
                assert balance["total_credits"] == credits * 2
        finally:
            async with maker() as session:
                for table in (
                    "credit_ledger",
                    "credit_expirations",
                    "transactions",
                    "subscriptions",
                    "credit_balances",
                ):
                    await session.execute(
                        text(f"DELETE FROM {table} WHERE user_id = :uid"),
                        {"uid": user_id},
                    )
                await session.execute(
                    text("DELETE FROM users WHERE id = :uid"), {"uid": user_id}
                )
                await session.commit()
            await engine.dispose()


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
        assert result1["transaction_id"] == result2["transaction_id"]

        # Verify both transactions exist
        build_transaction_repository(db_session)
        stmt = select(TransactionModel).where(
            TransactionModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        transactions = result.scalars().all()
        assert len(transactions) == 1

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
        billing_service = build_billing_service(db_session)
        balance = await billing_service.get_credit_balance(test_user.id)
        assert balance["total_credits"] == basic_plan.credits

        # Verify only one ledger entry
        stmt = select(CreditLedgerModel).where(
            CreditLedgerModel.user_id == test_user.id
        )
        result = await db_session.execute(stmt)
        ledger_entries = result.scalars().all()
        assert len(ledger_entries) == 1
