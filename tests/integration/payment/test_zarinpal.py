"""Integration tests for Zarinpal payment flow.

Tests Zarinpal payment initiation, callback verification, and payment verification.
Uses real database and mocks HTTP calls to Zarinpal API.
"""

from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.bootstrap.billing_adapters import (
    build_payment_service,
    build_transaction_repository,
)
from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.domain.enums import (
    PaymentMethod,
    TransactionStatus,
)
from sootak.modules.billing.infrastructure.models import (
    PlanModel,
    TransactionModel,
)
from sootak.modules.billing.infrastructure.payment_adapters import ZarinpalAdapter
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
    """Create Zarinpal adapter with mocked HTTP client."""
    return ZarinpalAdapter()


@pytest.fixture
async def payment_service(
    db_session: AsyncSession, zarinpal_adapter: ZarinpalAdapter
) -> PaymentService:
    """Create payment service with Zarinpal adapter."""
    return build_payment_service(db_session, zarinpal_adapter=zarinpal_adapter)


class TestZarinpalPaymentInitiation:
    """Test Zarinpal payment initiation."""

    async def test_initiate_payment_with_valid_plan(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test initiating payment with valid plan."""
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.return_value = {
                "authority": "A00000000000000000000000000123456",
                "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000123456",
            }

            result = await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id=basic_plan.id,
            )

            assert result["transaction_id"]
            assert result["authority"] == "A00000000000000000000000000123456"
            assert "payment_url" in result

            # Verify transaction was created
            transaction_repo = build_transaction_repository(db_session)
            transaction = await transaction_repo.get_transaction(result["transaction_id"])
            assert transaction is not None
            assert transaction is not None
            assert transaction.user_id == test_user.id
            assert transaction.plan_id == basic_plan.id
            assert transaction.status == TransactionStatus.PENDING
            assert transaction.payment_method == PaymentMethod.ZARINPAL

    async def test_initiate_payment_with_invalid_plan(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        db_session: AsyncSession,
    ) -> None:
        """Test initiating payment with invalid plan."""
        with pytest.raises(ValueError, match="Plan not found"):
            await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id="invalid_plan_id",
            )

    async def test_initiate_payment_error_handling(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test payment initiation error handling."""
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.side_effect = Exception("Zarinpal API error")

            with pytest.raises(Exception, match="Zarinpal API error"):
                await payment_service.initiate_zarinpal_payment(
                    user_id=test_user.id,
                    plan_id=basic_plan.id,
                )

            # Verify transaction was marked as failed
            build_transaction_repository(db_session)
            stmt = select(TransactionModel).where(
                TransactionModel.user_id == test_user.id
            )
            result = await db_session.execute(stmt)
            transactions = result.scalars().all()
            assert len(transactions) == 1
            assert transactions[0].status == TransactionStatus.FAILED


class TestZarinpalCallbackVerification:
    """Test Zarinpal callback verification."""

    async def test_callback_verification_successful_payment(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test callback verification with successful payment."""
        # First, initiate payment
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

        # Now verify callback
        with patch.object(
            ZarinpalAdapter, "verify_payment_legacy", new_callable=AsyncMock
        ) as mock_verify:
            mock_verify.return_value = {
                "ref_id": "123456789",
                "card_pan": "627961",
                "authority": "A00000000000000000000000000123456",
                "verified": True,
            }

            result = await payment_service.verify_zarinpal_callback(
                authority="A00000000000000000000000000123456",
                status="OK",
            )

            assert result["verified"] is True
            assert result["status"] == "completed"
            assert result["ref_id"] == "123456789"

            # Verify transaction was completed
            transaction_repo = build_transaction_repository(db_session)
            transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
            assert transaction is not None
            assert transaction.status == TransactionStatus.COMPLETED
            assert transaction.completed_at is not None

    async def test_callback_verification_cancelled_payment(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test callback verification with cancelled payment."""
        # First, initiate payment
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

        # Now verify callback with cancelled status
        result = await payment_service.verify_zarinpal_callback(
            authority="A00000000000000000000000000123456",
            status="NOK",
        )

        assert result["verified"] is False
        assert result["status"] == "failed"

        # Verify transaction was marked as failed
        transaction_repo = build_transaction_repository(db_session)
        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction is not None
        assert transaction.status == TransactionStatus.FAILED


class TestZarinpalPaymentVerification:
    """Test Zarinpal payment verification."""

    async def test_payment_verification_sandbox_mode(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test payment verification in sandbox mode."""
        # First, initiate payment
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

        # Verify payment
        with patch.object(
            ZarinpalAdapter, "verify_payment_legacy", new_callable=AsyncMock
        ) as mock_verify:
            mock_verify.return_value = {
                "ref_id": "123456789",
                "card_pan": "627961",
                "authority": "A00000000000000000000000000123456",
                "verified": True,
            }

            result = await payment_service.verify_zarinpal_callback(
                authority="A00000000000000000000000000123456",
                status="OK",
            )

            assert result["verified"] is True
            mock_verify.assert_called_once()

    async def test_payment_verification_with_invalid_authority(
        self,
        db_session: AsyncSession,
    ) -> None:
        """Unknown authority is handled gracefully at the callback route.

        The service raises ``ValueError`` for an authority with no matching
        transaction (real product behavior). The T22-hardened callback route
        classifies that as an ``error`` outcome and still redirects the browser
        (303) with ``payment=error`` plus a trace id, rather than 500ing or
        silently swallowing. Asserted here at the route layer against the real
        migrated DB (no transaction seeded); the service-return contract that
        this test previously assumed no longer exists.
        """
        from httpx import ASGITransport, AsyncClient

        from sootak.app.api.dependencies import get_db_session
        from sootak.app.api.main import app

        async def _override_db():
            yield db_session

        app.dependency_overrides[get_db_session] = _override_db
        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.get(
                    "/v1/bale/payment/callback",
                    params={"Authority": "INVALID_AUTHORITY", "Status": "OK"},
                    follow_redirects=False,
                )

            assert resp.status_code == 303
            location = str(resp.headers["location"])
            assert "payment=error" in location
            assert "trace_id=" in location
        finally:
            app.dependency_overrides.pop(get_db_session, None)


class TestZarinpalPaymentIdempotency:
    """Test Zarinpal payment idempotency."""

    async def test_payment_idempotency_duplicate_callback(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test payment idempotency with duplicate callback."""
        # First, initiate payment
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

        # First callback - successful
        with patch.object(
            ZarinpalAdapter, "verify_payment_legacy", new_callable=AsyncMock
        ) as mock_verify:
            mock_verify.return_value = {
                "ref_id": "123456789",
                "card_pan": "627961",
                "authority": "A00000000000000000000000000123456",
                "verified": True,
            }

            result1 = await payment_service.verify_zarinpal_callback(
                authority="A00000000000000000000000000123456",
                status="OK",
            )

        # Second callback - should return already_completed
        result2 = await payment_service.verify_zarinpal_callback(
            authority="A00000000000000000000000000123456",
            status="OK",
        )

        assert result1["verified"] is True
        assert result2["status"] == "already_completed"
        assert result2["verified"] is True

        # Verify only one completion occurred
        transaction_repo = build_transaction_repository(db_session)
        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction is not None
        assert transaction.status == TransactionStatus.COMPLETED
        # Completed_at should be set only once
        assert transaction.completed_at is not None

    async def test_payment_idempotency_multiple_initiations(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test that a pending purchase is reused rather than re-initiated."""
        with patch.object(
            ZarinpalAdapter, "request_payment", new_callable=AsyncMock
        ) as mock_request:
            mock_request.side_effect = [
                {
                    "authority": "A00000000000000000000000000111111",
                    "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000111111",
                },
                {
                    "authority": "A00000000000000000000000000222222",
                    "payment_url": "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000222222",
                },
            ]

            result1 = await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id=basic_plan.id,
            )

            result2 = await payment_service.initiate_zarinpal_payment(
                user_id=test_user.id,
                plan_id=basic_plan.id,
            )

            assert result1["transaction_id"] == result2["transaction_id"]
            assert result2["status"] == "reused"
            assert result2["reused"] is True
            assert result2["authority"] == result1["authority"]
            mock_request.assert_awaited_once()

            build_transaction_repository(db_session)
            stmt = select(TransactionModel).where(
                TransactionModel.user_id == test_user.id
            )
            result = await db_session.execute(stmt)
            transactions = result.scalars().all()
            assert len(transactions) == 1


class TestZarinpalPaymentIntegration:
    """Test complete Zarinpal payment flow integration."""

    async def test_complete_payment_flow(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test complete payment flow: initiate → callback → verify."""
        # Step 1: Initiate payment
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

            assert init_result["transaction_id"]
            assert init_result["authority"]

        # Step 2: Verify callback
        with patch.object(
            ZarinpalAdapter, "verify_payment_legacy", new_callable=AsyncMock
        ) as mock_verify:
            mock_verify.return_value = {
                "ref_id": "123456789",
                "card_pan": "627961",
                "authority": "A00000000000000000000000000123456",
                "verified": True,
            }

            callback_result = await payment_service.verify_zarinpal_callback(
                authority="A00000000000000000000000000123456",
                status="OK",
            )

            assert callback_result["verified"] is True
            assert callback_result["status"] == "completed"

        # Step 3: Verify transaction is completed
        transaction_repo = build_transaction_repository(db_session)
        transaction = await transaction_repo.get_transaction(init_result["transaction_id"])
        assert transaction is not None
        assert transaction.status == TransactionStatus.COMPLETED
        assert transaction.completed_at is not None
        assert transaction.payment_gateway_id == "A00000000000000000000000000123456"

    async def test_payment_flow_with_different_plans(
        self,
        payment_service: PaymentService,
        test_user: UserModel,
        basic_plan: PlanModel,
        pro_plan: PlanModel,
        db_session: AsyncSession,
    ) -> None:
        """Test payment flow with different plans."""
        plans = [basic_plan, pro_plan]

        for plan in plans:
            with patch.object(
                ZarinpalAdapter, "request_payment", new_callable=AsyncMock
            ) as mock_request:
                authority = f"A{plan.id[-10:].ljust(34, '0')}"
                mock_request.return_value = {
                    "authority": authority,
                    "payment_url": f"https://sandbox.zarinpal.com/pg/StartPay/{authority}",
                }

                init_result = await payment_service.initiate_zarinpal_payment(
                    user_id=test_user.id,
                    plan_id=plan.id,
                )

                assert init_result["transaction_id"]

                # Verify transaction has correct plan
                transaction_repo = build_transaction_repository(db_session)
                transaction = await transaction_repo.get_transaction(
                    init_result["transaction_id"]
                )
                assert transaction is not None
                assert transaction.plan_id == plan.id
                assert transaction.amount_toman == plan.price_toman
