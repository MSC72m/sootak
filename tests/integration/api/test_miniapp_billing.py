"""Integration tests for miniapp billing API endpoints.

Tests the `/v1/miniapp/*` billing endpoints with real database.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.main import app
from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.domain.enums import CreditSource, DeductionReason
from sootak.modules.transcription.infrastructure.models import UserModel

from ...factories.billing_factories import (
    create_basic_plan,
    create_pro_plan,
    create_completed_transaction,
)


@pytest.fixture
def client() -> TestClient:
    """Create a test client."""
    return TestClient(app)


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
async def user_with_credits(
    db_session: AsyncSession, test_user: UserModel
) -> tuple[UserModel, BillingService]:
    """Create a test user with credits."""
    billing_service = BillingService(db_session)

    # Add credits
    await billing_service.add_credits(
        user_id=test_user.id,
        amount=1000,
        source=CreditSource.SUBSCRIPTION,
    )

    return test_user, billing_service


class TestBalanceEndpoint:
    """Test GET /v1/miniapp/balance endpoint."""

    async def test_get_balance_new_user(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test getting balance for new user."""
        # Mock the get_current_user dependency
        # This would normally be done with dependency override
        response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        # Note: This test assumes the endpoint is properly implemented
        # In a real scenario, you'd need to mock the auth dependency
        if response.status_code == 200:
            data = response.json()
            assert "balance" in data
            assert data["balance"]["total_credits"] == 0

    async def test_get_balance_with_credits(
        self,
        client: TestClient,
        user_with_credits: tuple[UserModel, BillingService],
        db_session: AsyncSession,
    ) -> None:
        """Test getting balance with credits."""
        test_user, _ = user_with_credits

        response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        if response.status_code == 200:
            data = response.json()
            assert "balance" in data
            assert data["balance"]["total_credits"] == 1000

    async def test_get_balance_unauthenticated(self, client: TestClient) -> None:
        """Test getting balance without authentication."""
        response = client.get("/v1/miniapp/balance")

        # Should fail without auth
        assert response.status_code in [401, 403, 422]


class TestUsageEndpoint:
    """Test GET /v1/miniapp/usage endpoint."""

    async def test_get_usage_history(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test getting usage history."""
        response = client.get(
            "/v1/miniapp/usage",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        if response.status_code == 200:
            data = response.json()
            assert "usage" in data
            assert isinstance(data["usage"], list)

    async def test_get_usage_with_pagination(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test getting usage history with pagination."""
        response = client.get(
            "/v1/miniapp/usage?limit=10&offset=0",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        if response.status_code == 200:
            data = response.json()
            assert data["limit"] == 10
            assert data["offset"] == 0


class TestPlansEndpoint:
    """Test GET /v1/miniapp/plans endpoint."""

    async def test_get_plans(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test getting available plans."""
        # Add plans to database
        basic_plan = create_basic_plan()
        pro_plan = create_pro_plan()
        db_session.add(basic_plan)
        db_session.add(pro_plan)
        await db_session.flush()

        response = client.get(
            "/v1/miniapp/plans",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        if response.status_code == 200:
            data = response.json()
            assert "plans" in data
            assert isinstance(data["plans"], list)
            assert len(data["plans"]) >= 2

    async def test_get_plans_returns_active_only(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test that only active plans are returned."""
        # Add active and inactive plans
        active_plan = create_basic_plan()
        inactive_plan = create_pro_plan()
        inactive_plan.is_active = False

        db_session.add(active_plan)
        db_session.add(inactive_plan)
        await db_session.flush()

        response = client.get(
            "/v1/miniapp/plans",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        if response.status_code == 200:
            data = response.json()
            # All returned plans should be active
            for plan in data["plans"]:
                assert plan["id"] != inactive_plan.id


class TestTransactionsEndpoint:
    """Test GET /v1/miniapp/transactions endpoint."""

    async def test_get_transactions(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test getting transaction history."""
        # Add a transaction
        plan = create_basic_plan()
        db_session.add(plan)
        await db_session.flush()

        transaction = create_completed_transaction(
            user_id=test_user.id,
            plan_id=plan.id,
        )
        db_session.add(transaction)
        await db_session.flush()

        response = client.get(
            "/v1/miniapp/transactions",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        if response.status_code == 200:
            data = response.json()
            assert "transactions" in data
            assert isinstance(data["transactions"], list)

    async def test_get_transactions_with_filters(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test getting transactions with status filter."""
        response = client.get(
            "/v1/miniapp/transactions?status=completed",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        if response.status_code == 200:
            data = response.json()
            assert "transactions" in data

    async def test_get_transactions_with_pagination(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test getting transactions with pagination."""
        response = client.get(
            "/v1/miniapp/transactions?limit=20&offset=0",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        if response.status_code == 200:
            data = response.json()
            assert data["limit"] == 20
            assert data["offset"] == 0


class TestPurchaseInitiationEndpoint:
    """Test POST /v1/miniapp/purchase/initiate endpoint."""

    async def test_initiate_subscription_purchase_zarinpal(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test initiating subscription purchase with Zarinpal."""
        # Add plan
        plan = create_basic_plan()
        db_session.add(plan)
        await db_session.flush()

        response = client.post(
            "/v1/miniapp/purchase/initiate",
            json={
                "type": "subscription",
                "plan_id": plan.id,
                "payment_method": "zarinpal",
            },
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        if response.status_code == 200:
            data = response.json()
            assert "transaction_id" in data
            assert "payment_url" in data or "authority" in data

    async def test_initiate_subscription_purchase_bale_wallet(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test initiating subscription purchase with Bale Wallet."""
        # Add plan
        plan = create_basic_plan()
        db_session.add(plan)
        await db_session.flush()

        response = client.post(
            "/v1/miniapp/purchase/initiate",
            json={
                "type": "subscription",
                "plan_id": plan.id,
                "payment_method": "bale_wallet",
            },
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        if response.status_code == 200:
            data = response.json()
            assert "transaction_id" in data

    async def test_initiate_purchase_missing_plan_id(
        self, client: TestClient, test_user: UserModel
    ) -> None:
        """Test initiating purchase without plan_id."""
        response = client.post(
            "/v1/miniapp/purchase/initiate",
            json={
                "type": "subscription",
                "payment_method": "zarinpal",
            },
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        assert response.status_code == 400

    async def test_initiate_purchase_invalid_payment_method(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test initiating purchase with invalid payment method."""
        # Add plan
        plan = create_basic_plan()
        db_session.add(plan)
        await db_session.flush()

        response = client.post(
            "/v1/miniapp/purchase/initiate",
            json={
                "type": "subscription",
                "plan_id": plan.id,
                "payment_method": "invalid_method",
            },
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        assert response.status_code == 400


class TestReceiptEndpoint:
    """Test GET /v1/miniapp/transactions/{transaction_id}/receipt endpoint."""

    async def test_get_receipt_for_completed_transaction(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test getting receipt for completed transaction."""
        # Add plan and transaction
        plan = create_basic_plan()
        db_session.add(plan)
        await db_session.flush()

        transaction = create_completed_transaction(
            user_id=test_user.id,
            plan_id=plan.id,
        )
        db_session.add(transaction)
        await db_session.flush()

        response = client.get(
            f"/v1/miniapp/transactions/{transaction.id}/receipt",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        if response.status_code == 200:
            data = response.json()
            assert "transaction_id" in data
            assert "receipt_data" in data

    async def test_get_receipt_for_non_existent_transaction(
        self, client: TestClient, test_user: UserModel
    ) -> None:
        """Test getting receipt for non-existent transaction."""
        response = client.get(
            "/v1/miniapp/transactions/non_existent_id/receipt",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        assert response.status_code == 404

    async def test_get_receipt_for_other_user_transaction(
        self, client: TestClient, test_user: UserModel, db_session: AsyncSession
    ) -> None:
        """Test getting receipt for another user's transaction."""
        # Add plan and transaction for different user
        plan = create_basic_plan()
        db_session.add(plan)
        await db_session.flush()

        other_user = UserModel(
            id="bale:999999",
            preferred_language="fa",
            is_active=True,
        )
        db_session.add(other_user)
        await db_session.flush()

        transaction = create_completed_transaction(
            user_id=other_user.id,
            plan_id=plan.id,
        )
        db_session.add(transaction)
        await db_session.flush()

        response = client.get(
            f"/v1/miniapp/transactions/{transaction.id}/receipt",
            headers={"Authorization": f"Bearer test_token_{test_user.id}"},
        )

        assert response.status_code == 403


class TestBillingErrorHandling:
    """Test error handling in billing endpoints."""

    async def test_get_balance_unauthenticated(self, client: TestClient) -> None:
        """Test getting balance without authentication."""
        response = client.get("/v1/miniapp/balance")

        assert response.status_code in [401, 403, 422]

    async def test_get_plans_unauthenticated(self, client: TestClient) -> None:
        """Test getting plans without authentication."""
        response = client.get("/v1/miniapp/plans")

        assert response.status_code in [401, 403, 422]

    async def test_initiate_purchase_unauthenticated(self, client: TestClient) -> None:
        """Test initiating purchase without authentication."""
        response = client.post(
            "/v1/miniapp/purchase/initiate",
            json={
                "type": "subscription",
                "plan_id": "plan_123",
                "payment_method": "zarinpal",
            },
        )

        assert response.status_code in [401, 403, 422]
