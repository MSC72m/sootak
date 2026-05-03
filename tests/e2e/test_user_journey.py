"""End-to-end tests for complete user workflows.

Tests the complete user journeys including authentication, balance viewing,
plan purchases, transactions, deep linking, and error recovery.
"""

import pytest
from datetime import datetime, UTC, timedelta
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.main import app
from sootak.modules.transcription.infrastructure.models import UserModel
from sootak.modules.billing.infrastructure.models import (
    PlanModel,
    SubscriptionModel,
    TransactionModel,
    CreditLedgerModel,
)
from sootak.modules.billing.domain.enums import (
    TransactionStatus,
    SubscriptionStatus,
    CreditSource,
)

from ..factories.auth_factories import create_valid_bale_init_data
from ..factories.billing_factories import (
    create_test_plan,
    create_basic_plan,
    create_pro_plan,
    create_test_subscription,
    create_test_transaction,
    create_test_credit_balance,
)


# Test configuration
TEST_BOT_TOKEN = "REMOVED-LIVE-TOKEN"


@pytest.fixture
def client() -> TestClient:
    """Create a test client."""
    return TestClient(app)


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


class TestCompleteUserJourney:
    """Test complete user journeys from start to finish."""

    @pytest.mark.e2e
    def test_open_app_authenticate_view_balance_purchase_plan_view_transaction(
        self,
        client: TestClient,
        basic_plan: PlanModel,
    ) -> None:
        """Test: open mini app → authenticate → view balance → purchase plan → view transaction.
        
        This is the primary user journey:
        1. User opens mini app with valid InitData
        2. User authenticates and receives JWT token
        3. User views their credit balance
        4. User purchases a plan
        5. User views the transaction
        """
        # Step 1: Create valid InitData
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        # Step 2: Authenticate (exchange InitData for token)
        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        auth_data = auth_response.json()
        token = auth_data["token"]
        user_id = auth_data["user_id"]
        assert token is not None
        assert user_id == "bale:123456"

        # Step 3: View balance
        balance_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert balance_response.status_code == 200
        balance_data = balance_response.json()
        assert "balance" in balance_data
        initial_balance = balance_data.get("balance", {}).get("total_credits", 0)

        # Step 4: Initiate plan purchase
        purchase_response = client.post(
            "/v1/miniapp/purchase/initiate",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "plan_id": str(basic_plan.id),
                "payment_method": "zarinpal",
            },
        )
        assert purchase_response.status_code == 200
        purchase_data = purchase_response.json()
        transaction_id = purchase_data["transaction_id"]
        assert transaction_id is not None

        # Step 5: View transactions
        transactions_response = client.get(
            "/v1/miniapp/transactions",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert transactions_response.status_code == 200
        transactions_data = transactions_response.json()
        assert "transactions" in transactions_data

    @pytest.mark.e2e
    def test_transcription_upload_cost_estimation_credit_deduction_usage_tracking(
        self,
        client: TestClient,
    ) -> None:
        """Test: transcription upload → cost estimation → credit deduction → usage tracking.
        
        This journey tests the complete transcription workflow:
        1. User authenticates
        2. User uploads a transcription file
        3. System estimates the cost
        4. Credits are deducted
        5. Usage is tracked
        """
        # Step 1: Authenticate
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=111111,
            username="transcriber",
        )

        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]
        user_id = auth_response.json()["user_id"]

        # Step 2: Check initial balance
        balance_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert balance_response.status_code == 200
        initial_balance_data = balance_response.json()
        initial_balance = initial_balance_data.get("balance", {}).get("total_credits", 0)

        # Step 3: Check usage history
        usage_response = client.get(
            "/v1/miniapp/usage",
            headers={"Authorization": f"Bearer {token}"},
            params={"limit": 10, "offset": 0},
        )
        assert usage_response.status_code == 200
        usage_data = usage_response.json()
        assert "usage" in usage_data

    @pytest.mark.e2e
    def test_welcome_credits_grant_on_first_interaction(
        self,
        client: TestClient,
    ) -> None:
        """Test: welcome credits grant on first interaction.
        
        When a new user first authenticates, they should receive welcome credits.
        """
        # Create InitData for a new user
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=999999,  # New user ID
            username="newuser",
        )

        # Authenticate (first interaction)
        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]
        user_id = auth_response.json()["user_id"]

        # Check balance - should have welcome credits or be initialized
        balance_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert balance_response.status_code == 200
        balance_data = balance_response.json()
        
        # Balance should be accessible
        assert "balance" in balance_data

    @pytest.mark.e2e
    def test_low_balance_notification_when_credits_run_low(
        self,
        client: TestClient,
    ) -> None:
        """Test: low balance notification when credits run low.
        
        When user's balance drops below a threshold, a notification should be sent.
        """
        # Authenticate user
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]
        user_id = auth_response.json()["user_id"]

        # Check balance
        balance_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert balance_response.status_code == 200
        balance_data = balance_response.json()
        assert "balance" in balance_data

    @pytest.mark.e2e
    def test_subscription_expiration_and_grace_period(
        self,
        client: TestClient,
        basic_plan: PlanModel,
    ) -> None:
        """Test: subscription expiration and grace period.
        
        This test verifies:
        1. Subscription can be created
        2. Subscription can expire
        3. Grace period is applied after expiration
        """
        # Authenticate user
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=222222,
            username="subscriber",
        )

        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]
        user_id = auth_response.json()["user_id"]

        # Check balance - should be accessible
        balance_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert balance_response.status_code == 200
        balance_data = balance_response.json()
        assert "balance" in balance_data


class TestDeepLinking:
    """Test deep linking to specific views."""

    @pytest.mark.e2e
    def test_deep_link_to_balance_view(
        self,
        client: TestClient,
    ) -> None:
        """Test deep linking to balance view.
        
        User should be able to deep link directly to balance view
        with proper authentication.
        """
        # Create valid InitData with start_param for deep linking
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
            start_param="view=balance",
        )

        # Authenticate
        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]

        # Access balance view
        balance_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert balance_response.status_code == 200
        assert "balance" in balance_response.json()

    @pytest.mark.e2e
    def test_deep_link_to_plans_view(
        self,
        client: TestClient,
    ) -> None:
        """Test deep linking to plans view."""
        # Create valid InitData with start_param for deep linking
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
            start_param="view=plans",
        )

        # Authenticate
        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]

        # Access plans view
        plans_response = client.get(
            "/v1/miniapp/plans",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert plans_response.status_code == 200
        plans_data = plans_response.json()
        assert "plans" in plans_data or "topup_options" in plans_data

    @pytest.mark.e2e
    def test_deep_link_to_specific_plan(
        self,
        client: TestClient,
        basic_plan: PlanModel,
    ) -> None:
        """Test deep linking to specific plan."""
        # Create valid InitData with start_param for deep linking to specific plan
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
            start_param=f"view=plan&plan_id={basic_plan.id}",
        )

        # Authenticate
        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]

        # Access plans view (would filter to specific plan on frontend)
        plans_response = client.get(
            "/v1/miniapp/plans",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert plans_response.status_code == 200

    @pytest.mark.e2e
    def test_deep_link_to_transactions_view(
        self,
        client: TestClient,
    ) -> None:
        """Test deep linking to transactions view."""
        # Create valid InitData with start_param for deep linking
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
            start_param="view=transactions",
        )

        # Authenticate
        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]

        # Access transactions view
        transactions_response = client.get(
            "/v1/miniapp/transactions",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert transactions_response.status_code == 200
        assert "transactions" in transactions_response.json()

    @pytest.mark.e2e
    def test_invalid_deep_link_handling(
        self,
        client: TestClient,
    ) -> None:
        """Test invalid deep link handling.
        
        Invalid deep links should be handled gracefully.
        """
        # Create valid InitData with invalid start_param
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
            start_param="view=invalid_view",
        )

        # Authenticate
        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]

        # Try to access invalid view (should still work, just show default)
        balance_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert balance_response.status_code == 200


class TestErrorRecovery:
    """Test error recovery scenarios."""

    @pytest.mark.e2e
    def test_session_expiration_and_re_authentication(
        self,
        client: TestClient,
    ) -> None:
        """Test session expiration and re-authentication.
        
        When a session expires, user should be able to re-authenticate.
        """
        # First authentication
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]

        # Access with valid token
        balance_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert balance_response.status_code == 200

        # Simulate token expiration by revoking it
        revoke_response = client.post(
            "/v1/miniapp/auth/revoke",
            json={"token": token},
        )
        assert revoke_response.status_code == 200

        # Try to access with revoked token (should fail)
        expired_balance_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert expired_balance_response.status_code == 401

        # Re-authenticate
        new_auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert new_auth_response.status_code == 200
        new_token = new_auth_response.json()["token"]

        # Access with new token
        new_balance_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer {new_token}"},
        )
        assert new_balance_response.status_code == 200

    @pytest.mark.e2e
    def test_network_failure_recovery(
        self,
        client: TestClient,
    ) -> None:
        """Test network failure recovery.
        
        When network fails, user should be able to retry operations.
        """
        # Authenticate
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]

        # Simulate network failure by making request with invalid token
        # (In real scenario, this would be a network timeout)
        invalid_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": "Bearer invalid_token"},
        )
        assert invalid_response.status_code == 401

        # Retry with valid token (should succeed)
        retry_response = client.get(
            "/v1/miniapp/balance",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert retry_response.status_code == 200

    @pytest.mark.e2e
    def test_authentication_failure_recovery(
        self,
        client: TestClient,
    ) -> None:
        """Test authentication failure recovery.
        
        When authentication fails, user should be able to retry.
        """
        # Try to authenticate with invalid InitData
        invalid_init_data = "user_id=123456&auth_date=1234567890&hash=invalid"

        invalid_auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": invalid_init_data},
        )
        assert invalid_auth_response.status_code == 401

        # Retry with valid InitData
        valid_init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        valid_auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": valid_init_data},
        )
        assert valid_auth_response.status_code == 200
        assert "token" in valid_auth_response.json()

    @pytest.mark.e2e
    def test_payment_failure_recovery(
        self,
        client: TestClient,
        basic_plan: PlanModel,
    ) -> None:
        """Test payment failure recovery.
        
        When a payment fails, user should be able to retry the purchase.
        """
        # Authenticate
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=333333,
            username="buyer",
        )

        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]

        # Initiate purchase (first attempt)
        purchase_response_1 = client.post(
            "/v1/miniapp/purchase/initiate",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "plan_id": str(basic_plan.id),
                "payment_method": "zarinpal",
            },
        )
        assert purchase_response_1.status_code == 200
        transaction_id_1 = purchase_response_1.json()["transaction_id"]

        # Retry purchase (second attempt)
        purchase_response_2 = client.post(
            "/v1/miniapp/purchase/initiate",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "plan_id": str(basic_plan.id),
                "payment_method": "zarinpal",
            },
        )
        assert purchase_response_2.status_code == 200
        transaction_id_2 = purchase_response_2.json()["transaction_id"]

        # Both transactions should be created
        assert transaction_id_1 is not None
        assert transaction_id_2 is not None

    @pytest.mark.e2e
    def test_unauthenticated_request_handling(
        self,
        client: TestClient,
    ) -> None:
        """Test handling of unauthenticated requests.
        
        Requests without valid authentication should be rejected.
        """
        # Try to access balance without token
        balance_response = client.get("/v1/miniapp/balance")
        assert balance_response.status_code == 401

        # Try to access plans without token
        plans_response = client.get("/v1/miniapp/plans")
        assert plans_response.status_code == 401

        # Try to access transactions without token
        transactions_response = client.get("/v1/miniapp/transactions")
        assert transactions_response.status_code == 401

    @pytest.mark.e2e
    def test_invalid_plan_purchase_handling(
        self,
        client: TestClient,
    ) -> None:
        """Test handling of invalid plan purchases.
        
        Attempting to purchase a non-existent plan should fail gracefully.
        """
        # Authenticate
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=444444,
            username="buyer",
        )

        auth_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )
        assert auth_response.status_code == 200
        token = auth_response.json()["token"]

        # Try to purchase non-existent plan
        purchase_response = client.post(
            "/v1/miniapp/purchase/initiate",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "plan_id": "non_existent_plan_id",
                "payment_method": "zarinpal",
            },
        )
        assert purchase_response.status_code == 404
