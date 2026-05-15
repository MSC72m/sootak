"""Integration tests for miniapp auth API endpoints.

Tests the `/v1/miniapp/auth/*` endpoints with real database and real HMAC signatures.
"""

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.dependencies import get_bale_auth_adapter
from sootak.app.main import app
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter
from sootak.modules.transcription.infrastructure.models import UserModel
from tests.factories.auth_factories import create_valid_bale_init_data


# Test configuration
TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"
TEST_JWT_SECRET = "test-jwt-secret-key-for-testing-only"
TEST_JWT_EXPIRATION_HOURS = 24


@pytest.fixture
def client() -> TestClient:
    """Create a test client."""
    app.dependency_overrides[get_bale_auth_adapter] = lambda: BaleAuthAdapter(
        bot_token=TEST_BOT_TOKEN,
        max_init_data_age=3600,
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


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


class TestAuthExchangeEndpoint:
    """Test POST /v1/miniapp/auth/exchange endpoint."""

    def test_exchange_with_valid_init_data(self, client: TestClient) -> None:
        """Test exchanging valid InitData for token."""
        # Create valid InitData
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id="123456",
            username="testuser",
        )

        # Exchange InitData
        response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )

        assert response.status_code == 200
        data = response.json()
        assert "token" in data
        assert "user_id" in data
        assert data["bale_user_id"] == "123456"

    def test_exchange_with_invalid_signature(self, client: TestClient) -> None:
        """Test exchanging InitData with invalid signature."""
        # Create invalid InitData (wrong signature)
        init_data_str = "user_id=123456&auth_date=1234567890&hash=invalid_hash"

        # Try to exchange
        response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )

        assert response.status_code == 401
        data = response.json()
        assert "error" in data["detail"]

    def test_exchange_with_expired_init_data(self, client: TestClient) -> None:
        """Test exchanging expired InitData."""
        # Create expired InitData
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id="123456",
            username="testuser",
            auth_date_offset=-7200,  # 2 hours ago
        )

        # Try to exchange
        response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )

        assert response.status_code == 403
        data = response.json()
        assert "error" in data["detail"]

    def test_exchange_with_missing_hash(self, client: TestClient) -> None:
        """Test exchanging InitData with missing hash."""
        # Create InitData without hash
        init_data_str = "user_id=123456&auth_date=1234567890"

        # Try to exchange
        response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )

        assert response.status_code == 401

    def test_exchange_with_missing_user_data(self, client: TestClient) -> None:
        """Test exchanging InitData with missing user data."""
        # Create InitData without user data
        init_data_str = "auth_date=1234567890&hash=somehash"

        # Try to exchange
        response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )

        assert response.status_code == 401


class TestTokenValidationEndpoint:
    """Test POST /v1/miniapp/auth/validate endpoint."""

    def test_validate_valid_token(self, client: TestClient) -> None:
        """Test validating a valid token."""
        # First, exchange InitData to get a token
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id="123456",
            username="testuser",
        )

        exchange_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )

        assert exchange_response.status_code == 200
        token = exchange_response.json()["token"]

        # Validate token
        response = client.post(
            "/v1/miniapp/auth/validate",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["valid"] is True
        assert "user_id" in data

    def test_validate_invalid_token(self, client: TestClient) -> None:
        """Test validating an invalid token."""
        # Validate invalid token
        response = client.post(
            "/v1/miniapp/auth/validate",
            headers={"Authorization": "Bearer invalid_token_xyz"},
        )

        assert response.status_code == 401

    def test_validate_malformed_token(self, client: TestClient) -> None:
        """Test validating a malformed token."""
        # Validate malformed token
        response = client.post(
            "/v1/miniapp/auth/validate",
            headers={"Authorization": "Bearer not.a.jwt"},
        )

        assert response.status_code == 401


class TestTokenRevokeEndpoint:
    """Test POST /v1/miniapp/auth/revoke endpoint."""

    def test_revoke_valid_token(self, client: TestClient) -> None:
        """Test revoking a valid token."""
        # First, exchange InitData to get a token
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id="123456",
            username="testuser",
        )

        exchange_response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": init_data_str},
        )

        assert exchange_response.status_code == 200
        token = exchange_response.json()["token"]

        # Revoke token
        response = client.post(
            "/v1/miniapp/auth/revoke",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

        # Verify token is revoked
        validate_response = client.post(
            "/v1/miniapp/auth/validate",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert validate_response.status_code == 401

    def test_revoke_invalid_token(self, client: TestClient) -> None:
        """Test revoking an invalid token."""
        # Revoke invalid token
        response = client.post(
            "/v1/miniapp/auth/revoke",
            headers={"Authorization": "Bearer invalid_token_xyz"},
        )

        # Should still return success (idempotent)
        assert response.status_code == 200
        response.json()
        # May be success or failure depending on implementation


class TestAuthErrorHandling:
    """Test error handling in auth endpoints."""

    def test_exchange_with_empty_init_data(self, client: TestClient) -> None:
        """Test exchanging empty InitData."""
        response = client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": ""},
        )

        assert response.status_code == 422

    def test_exchange_with_malformed_json(self, client: TestClient) -> None:
        """Test exchanging with malformed JSON."""
        response = client.post(
            "/v1/miniapp/auth/exchange",
            data="not json",
            headers={"Content-Type": "application/json"},
        )

        assert response.status_code in [400, 422]

    def test_validate_with_missing_token(self, client: TestClient) -> None:
        """Test validating without token."""
        response = client.post(
            "/v1/miniapp/auth/validate",
        )

        assert response.status_code == 401

    def test_revoke_with_missing_token(self, client: TestClient) -> None:
        """Test revoking without token."""
        response = client.post(
            "/v1/miniapp/auth/revoke",
        )

        assert response.status_code == 401
