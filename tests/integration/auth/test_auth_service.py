"""Integration tests for AuthService.

Tests JWT token generation, validation, revocation, and user management.
Uses real database and real HMAC signatures (no mocks).
"""

from datetime import UTC, datetime, timedelta
import hashlib

import jwt
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.ids import new_id
from sootak.modules.auth.application.auth_service import AuthService
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter
from sootak.modules.billing.infrastructure.models import AuthTokenModel
from sootak.modules.transcription.infrastructure.models import UserModel
from tests.factories.auth_factories import create_valid_bale_init_data


# Test configuration
TEST_JWT_SECRET = "test-jwt-secret-key-for-testing-only"
TEST_JWT_EXPIRATION_HOURS = 24
TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"


@pytest.fixture
def bale_adapter() -> BaleAuthAdapter:
    """Create Bale auth adapter for testing."""
    return BaleAuthAdapter(
        bot_token=TEST_BOT_TOKEN,
        max_init_data_age=3600,
    )


@pytest.fixture
def auth_service(bale_adapter: BaleAuthAdapter) -> AuthService:
    """Create auth service for testing."""
    return AuthService(
        adapter=bale_adapter,
        jwt_secret=TEST_JWT_SECRET,
        jwt_expiration_hours=TEST_JWT_EXPIRATION_HOURS,
    )


class TestJWTTokenGeneration:
    """Test JWT token generation with various user data."""

    async def test_generate_jwt_with_valid_data(
        self, auth_service: AuthService
    ) -> None:
        """Test JWT generation with valid user data."""
        user_id = "bale:123456"
        provider_user_id = "123456"
        provider_name = "bale"

        token = auth_service._generate_jwt(user_id, provider_user_id, provider_name)

        # Decode and verify token
        payload = jwt.decode(token, TEST_JWT_SECRET, algorithms=["HS256"])

        assert payload["user_id"] == user_id
        assert payload["provider_user_id"] == provider_user_id
        assert payload["provider_name"] == provider_name
        assert "exp" in payload
        assert "iat" in payload
        assert "jti" in payload

    async def test_jwt_expiration_time(self, auth_service: AuthService) -> None:
        """Test JWT expiration is set correctly."""
        user_id = "bale:123456"
        provider_user_id = "123456"
        provider_name = "bale"

        before_generation = datetime.now(UTC)
        token = auth_service._generate_jwt(user_id, provider_user_id, provider_name)
        after_generation = datetime.now(UTC)

        payload = jwt.decode(token, TEST_JWT_SECRET, algorithms=["HS256"])
        exp_timestamp = payload["exp"]
        exp_datetime = datetime.fromtimestamp(exp_timestamp, UTC)

        # Expiration should be approximately 24 hours from now
        # PyJWT serializes datetimes as integer Unix seconds, so allow for
        # sub-second truncation during encode/decode.
        expected_exp_min = (
            before_generation + timedelta(hours=TEST_JWT_EXPIRATION_HOURS, seconds=-1)
        )
        expected_exp_max = after_generation + timedelta(hours=TEST_JWT_EXPIRATION_HOURS)

        assert expected_exp_min <= exp_datetime <= expected_exp_max

    async def test_jwt_unique_jti(self, auth_service: AuthService) -> None:
        """Test each JWT has a unique JTI (JWT ID)."""
        user_id = "bale:123456"
        provider_user_id = "123456"
        provider_name = "bale"

        token1 = auth_service._generate_jwt(user_id, provider_user_id, provider_name)
        token2 = auth_service._generate_jwt(user_id, provider_user_id, provider_name)

        payload1 = jwt.decode(token1, TEST_JWT_SECRET, algorithms=["HS256"])
        payload2 = jwt.decode(token2, TEST_JWT_SECRET, algorithms=["HS256"])

        assert payload1["jti"] != payload2["jti"]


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


class TestJWTTokenValidation:
    """Test JWT token validation with valid and invalid tokens."""

    async def test_validate_valid_token(
        self, auth_service: AuthService, db_session: AsyncSession, test_user: UserModel
    ) -> None:
        """Test validation of a valid JWT token."""
        # Generate token
        user_id = test_user.id
        provider_user_id = "123456"
        provider_name = "bale"
        token = auth_service._generate_jwt(user_id, provider_user_id, provider_name)

        # Store token hash
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        expires_at = datetime.now(UTC) + timedelta(hours=TEST_JWT_EXPIRATION_HOURS)
        auth_token = AuthTokenModel(
            id=new_id("tok"),
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        db_session.add(auth_token)
        await db_session.commit()

        # Validate token
        payload = await auth_service.validate_token(token, db_session)

        assert payload is not None
        assert payload["user_id"] == user_id
        assert payload["provider_user_id"] == provider_user_id
        assert payload["provider_name"] == provider_name

    async def test_validate_expired_token(
        self, db_session: AsyncSession, bale_adapter: BaleAuthAdapter, test_user: UserModel
    ) -> None:
        """Test validation of an expired JWT token."""
        # Create auth service with very short expiration
        short_expiration_service = AuthService(
            adapter=bale_adapter,
            jwt_secret=TEST_JWT_SECRET,
            jwt_expiration_hours=0,  # Expires immediately
        )

        # Generate token that expires immediately
        user_id = test_user.id
        provider_user_id = "123456"
        provider_name = "bale"
        token = short_expiration_service._generate_jwt(
            user_id, provider_user_id, provider_name
        )

        # Store token hash
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        expires_at = datetime.now(UTC)  # Already expired
        auth_token = AuthTokenModel(
            id=new_id("tok"),
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        db_session.add(auth_token)
        await db_session.commit()

        # Validate token - should fail due to expiration
        payload = await short_expiration_service.validate_token(token, db_session)

        assert payload is None

    async def test_validate_invalid_signature(
        self, auth_service: AuthService, db_session: AsyncSession, test_user: UserModel
    ) -> None:
        """Test validation of a token with invalid signature."""
        # Generate token with different secret
        user_id = test_user.id
        provider_user_id = "123456"
        provider_name = "bale"
        expires_at = datetime.now(UTC) + timedelta(hours=TEST_JWT_EXPIRATION_HOURS)

        payload = {
            "user_id": user_id,
            "provider_user_id": provider_user_id,
            "provider_name": provider_name,
            "exp": expires_at,
            "iat": datetime.now(UTC),
            "jti": "test-jti",
        }

        # Sign with wrong secret
        token = jwt.encode(payload, "wrong-secret", algorithm="HS256")

        # Store token hash (even though signature is wrong)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        auth_token = AuthTokenModel(
            id=new_id("tok"),
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        db_session.add(auth_token)
        await db_session.commit()

        # Validate token - should fail due to invalid signature
        result = await auth_service.validate_token(token, db_session)

        assert result is None

    async def test_validate_revoked_token(
        self, auth_service: AuthService, db_session: AsyncSession, test_user: UserModel
    ) -> None:
        """Test validation of a revoked token."""
        # Generate token
        user_id = test_user.id
        provider_user_id = "123456"
        provider_name = "bale"
        token = auth_service._generate_jwt(user_id, provider_user_id, provider_name)

        # Store token hash
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        expires_at = datetime.now(UTC) + timedelta(hours=TEST_JWT_EXPIRATION_HOURS)
        auth_token = AuthTokenModel(
            id=new_id("tok"),
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        db_session.add(auth_token)
        await db_session.commit()

        # Revoke token
        await auth_service.revoke_token(token, db_session)

        # Validate token - should fail because it's revoked
        payload = await auth_service.validate_token(token, db_session)

        assert payload is None

    async def test_validate_token_not_in_database(
        self, auth_service: AuthService, db_session: AsyncSession
    ) -> None:
        """Test validation of a token that's not in the database."""
        # Generate token but don't store it
        user_id = "bale:123456"
        provider_user_id = "123456"
        provider_name = "bale"
        token = auth_service._generate_jwt(user_id, provider_user_id, provider_name)

        # Validate token - should fail because it's not in database
        payload = await auth_service.validate_token(token, db_session)

        assert payload is None


class TestTokenHashStorage:
    """Test token hash storage in database."""

    async def test_token_hash_stored_correctly(
        self, auth_service: AuthService, db_session: AsyncSession
    ) -> None:
        """Test that token hash is stored correctly in database."""
        # Create valid InitData
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        # Exchange credentials for token
        result = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )

        assert result.success is True
        assert result.user_data is not None
        token = result.user_data["token"]

        # Verify token hash is in database
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        stmt = select(AuthTokenModel).where(AuthTokenModel.token_hash == token_hash)
        db_result = await db_session.execute(stmt)
        auth_token = db_result.scalar_one_or_none()

        assert auth_token is not None
        assert auth_token.token_hash == token_hash
        assert auth_token.user_id == result.user_data["user_id"]

    async def test_token_expiration_stored(
        self, auth_service: AuthService, db_session: AsyncSession
    ) -> None:
        """Test that token expiration is stored correctly."""
        # Create valid InitData
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        before_exchange = datetime.now(UTC)
        result = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )
        after_exchange = datetime.now(UTC)

        assert result.success is True
        assert result.user_data is not None
        token = result.user_data["token"]

        # Verify expiration is set correctly
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        stmt = select(AuthTokenModel).where(AuthTokenModel.token_hash == token_hash)
        db_result = await db_session.execute(stmt)
        auth_token = db_result.scalar_one_or_none()

        assert auth_token is not None
        expected_exp_min = before_exchange + timedelta(hours=TEST_JWT_EXPIRATION_HOURS)
        expected_exp_max = after_exchange + timedelta(hours=TEST_JWT_EXPIRATION_HOURS)

        assert expected_exp_min <= auth_token.expires_at <= expected_exp_max


class TestUserCreationAndManagement:
    """Test user creation and management."""

    async def test_user_creation_with_provider_prefix(
        self, auth_service: AuthService, db_session: AsyncSession
    ) -> None:
        """Test user creation with provider-prefixed ID."""
        # Create valid InitData
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        # Exchange credentials
        result = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )

        assert result.success is True
        assert result.user_data is not None
        user_id = result.user_data["user_id"]

        # Verify user ID has provider prefix
        assert user_id.startswith("bale:")

        # Verify user exists in database
        user = await db_session.get(UserModel, user_id)
        assert user is not None
        assert user.id == user_id
        assert user.is_active is True

    async def test_user_retrieval_for_existing_user(
        self, auth_service: AuthService, db_session: AsyncSession
    ) -> None:
        """Test user retrieval for existing users."""
        # Create user first
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        result1 = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )
        assert result1.success is True
        assert result1.user_data is not None
        user_id1 = result1.user_data["user_id"]

        # Exchange credentials again with same user
        result2 = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )
        assert result2.success is True
        assert result2.user_data is not None
        user_id2 = result2.user_data["user_id"]

        # Should return same user ID
        assert user_id1 == user_id2

        # Verify only one user exists in database
        stmt = select(UserModel).where(UserModel.id == user_id1)
        db_result = await db_session.execute(stmt)
        users = db_result.scalars().all()
        assert len(users) == 1

    async def test_concurrent_user_creation_idempotency(
        self, auth_service: AuthService, db_session: AsyncSession
    ) -> None:
        """Test concurrent user creation is idempotent."""
        # Create valid InitData
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        # Exchange credentials multiple times
        result1 = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )
        result2 = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )
        result3 = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )

        # All should succeed with same user ID
        assert result1.success is True
        assert result2.success is True
        assert result3.success is True
        assert result1.user_data is not None
        assert result2.user_data is not None
        assert result3.user_data is not None
        assert result1.user_data["user_id"] == result2.user_data["user_id"]
        assert result2.user_data["user_id"] == result3.user_data["user_id"]


class TestCompleteAuthFlow:
    """Test complete authentication flow."""

    async def test_complete_flow_new_user(
        self, auth_service: AuthService, db_session: AsyncSession
    ) -> None:
        """Test complete flow: InitData → validation → user creation → token generation → storage."""
        # Create valid InitData
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        # Exchange credentials
        result = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )

        # Verify success
        assert result.success is True
        assert result.provider_user_id == "123456"
        assert result.user_data is not None
        assert "token" in result.user_data
        assert "user_id" in result.user_data

        # Verify user was created
        user_id = result.user_data["user_id"]
        user = await db_session.get(UserModel, user_id)
        assert user is not None

        # Verify token was stored
        token = result.user_data["token"]
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        stmt = select(AuthTokenModel).where(AuthTokenModel.token_hash == token_hash)
        db_result = await db_session.execute(stmt)
        auth_token = db_result.scalar_one_or_none()
        assert auth_token is not None

        # Verify token is valid
        payload = await auth_service.validate_token(token, db_session)
        assert payload is not None
        assert payload["user_id"] == user_id

    async def test_complete_flow_existing_user(
        self, auth_service: AuthService, db_session: AsyncSession
    ) -> None:
        """Test complete flow with existing user."""
        # Create user first
        init_data_str = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=123456,
            username="testuser",
        )

        result1 = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )
        assert result1.success is True
        assert result1.user_data is not None
        user_id1 = result1.user_data["user_id"]

        # Exchange credentials again
        result2 = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )

        # Should succeed with same user ID but different token
        assert result2.success is True
        assert result2.user_data is not None
        assert result2.user_data["user_id"] == user_id1
        assert result2.user_data["token"] != result1.user_data["token"]

    async def test_complete_flow_with_invalid_init_data(
        self, auth_service: AuthService, db_session: AsyncSession
    ) -> None:
        """Test complete flow with invalid InitData."""
        # Create invalid InitData (wrong signature)
        init_data_str = "user_id=123456&auth_date=1234567890&hash=invalid_hash"

        # Exchange credentials
        result = await auth_service.exchange_credentials_for_token(
            init_data_str, db_session
        )

        # Should fail
        assert result.success is False
        assert result.error_message is not None
        assert result.user_data is None

    async def test_auth_flow_error_handling(
        self, auth_service: AuthService, db_session: AsyncSession
    ) -> None:
        """Test auth flow error handling."""
        # Test with empty credentials
        result = await auth_service.exchange_credentials_for_token("", db_session)
        assert result.success is False
        assert result.error_message is not None

        # Test with malformed credentials
        result = await auth_service.exchange_credentials_for_token(
            "malformed", db_session
        )
        assert result.success is False
        assert result.error_message is not None
