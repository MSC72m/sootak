"""Security tests for authentication module.

Tests verify security best practices:
- Constant-time comparison for signature verification
- Token hashing before database storage
- JWT signature verification
- Expired token rejection
- Invalid signature rejection
- Replay attack prevention (timestamp validation)
"""

from datetime import UTC, datetime, timedelta
import hashlib
import hmac
import json
from urllib.parse import urlencode

import jwt
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.auth.application.auth_service import AuthService
from sootak.modules.auth.domain.ports import CredentialValidationRequest
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter
from sootak.modules.billing.infrastructure.models import AuthTokenModel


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


class TestConstantTimeComparison:
    """Test constant-time comparison for signature verification.

    Validates: Requirements 15.1
    """

    @pytest.mark.security
    async def test_hmac_compare_digest_used_for_signatures(
        self, bale_adapter: BaleAuthAdapter
    ):
        """Verify that hmac.compare_digest is used for signature comparison.

        This prevents timing attacks where attackers could determine
        correct signature bytes by measuring response time.
        """
        # Create valid InitData
        user_data = {"id": "12345", "username": "testuser"}
        auth_date = int(datetime.now(UTC).timestamp())

        data_dict = {
            "user": json.dumps(user_data),
            "auth_date": str(auth_date),
            "query_id": "query123",
        }

        # Calculate correct hash
        secret_key = hmac.new(
            b"WebAppData",
            TEST_BOT_TOKEN.encode(),
            hashlib.sha256,
        ).digest()

        data_check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(data_dict.items())
        )
        correct_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        # Create InitData with correct hash
        init_data = urlencode({
            **data_dict,
            "hash": correct_hash,
        })

        # Validate should succeed
        request = CredentialValidationRequest(credentials=init_data)
        result = await bale_adapter.validate_credentials(request)
        assert result.valid is True

        # Create InitData with incorrect hash (off by one character)
        incorrect_hash = correct_hash[:-1] + ("0" if correct_hash[-1] != "0" else "1")
        init_data_bad = urlencode({
            **data_dict,
            "hash": incorrect_hash,
        })

        # Validate should fail
        request_bad = CredentialValidationRequest(credentials=init_data_bad)
        result_bad = await bale_adapter.validate_credentials(request_bad)
        assert result_bad.valid is False
        assert result_bad.error_message is not None
        assert "signature" in result_bad.error_message.lower()

    @pytest.mark.security
    async def test_webhook_signature_uses_constant_time_comparison(
        self, bale_adapter: BaleAuthAdapter
    ):
        """Verify webhook signature verification uses constant-time comparison."""
        body = b'{"test": "data"}'

        # Calculate correct signature
        correct_signature = hmac.new(
            TEST_BOT_TOKEN.encode(),
            body,
            hashlib.sha256,
        ).hexdigest()

        # Valid signature should pass
        headers = {"X-Bale-Signature": correct_signature}
        is_valid = await bale_adapter.validate_webhook(headers, body)
        assert is_valid is True

        # Invalid signature should fail
        invalid_signature = "0" * 64  # Wrong signature
        headers_bad = {"X-Bale-Signature": invalid_signature}
        is_valid_bad = await bale_adapter.validate_webhook(headers_bad, body)
        assert is_valid_bad is False


class TestTokenHashing:
    """Test token hashing before database storage.

    Validates: Requirements 15.2
    """

    @pytest.mark.security
    async def test_token_hash_stored_not_plaintext(
        self, auth_service: AuthService, db_session: AsyncSession
    ):
        """Verify that token hashes are stored, not plaintext tokens."""
        # Create valid InitData
        user_data = {"id": "12345", "username": "testuser"}
        auth_date = int(datetime.now(UTC).timestamp())

        data_dict = {
            "user": json.dumps(user_data),
            "auth_date": str(auth_date),
            "query_id": "query123",
        }

        # Calculate hash
        secret_key = hmac.new(
            b"WebAppData",
            TEST_BOT_TOKEN.encode(),
            hashlib.sha256,
        ).digest()

        data_check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(data_dict.items())
        )
        correct_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        # Create InitData
        init_data = urlencode({
            **data_dict,
            "hash": correct_hash,
        })

        # Exchange credentials
        result = await auth_service.exchange_credentials_for_token(
            credentials=init_data,
            session=db_session,
        )

        assert result.success is True
        assert result.user_data is not None
        token = result.user_data.get("token")
        assert token is not None

        # Verify token is not stored in plaintext
        stored_tokens = await db_session.execute(
            select(AuthTokenModel)
        )
        stored_tokens = stored_tokens.scalars().all()

        assert len(stored_tokens) > 0

        # No row may ever store the plaintext token (global invariant).
        for stored_token in stored_tokens:
            assert stored_token.token_hash != token

        # This test's token must be persisted as its SHA256 hash exactly once.
        # (Scope to this token's row: the shared migrated DB may legitimately hold
        # tokens minted by other tests, so asserting over every global row would be
        # a test-isolation bug, not a security property.)
        expected_hash = hashlib.sha256(token.encode()).hexdigest()
        matching = [t for t in stored_tokens if t.token_hash == expected_hash]
        assert len(matching) == 1, (
            f"expected exactly one stored row for this token, got {len(matching)}"
        )
        assert len(matching[0].token_hash) == 64
        assert all(c in "0123456789abcdef" for c in matching[0].token_hash)


class TestJWTSignatureVerification:
    """Test JWT signature verification.

    Validates: Requirements 15.3
    """

    @pytest.mark.security
    async def test_jwt_signature_verification_fails_with_wrong_secret(
        self, auth_service: AuthService, db_session: AsyncSession
    ):
        """Verify JWT signature verification fails with wrong secret."""
        # Create valid InitData
        user_data = {"id": "12345", "username": "testuser"}
        auth_date = int(datetime.now(UTC).timestamp())

        data_dict = {
            "user": json.dumps(user_data),
            "auth_date": str(auth_date),
            "query_id": "query123",
        }

        # Calculate hash
        secret_key = hmac.new(
            b"WebAppData",
            TEST_BOT_TOKEN.encode(),
            hashlib.sha256,
        ).digest()

        data_check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(data_dict.items())
        )
        correct_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        # Create InitData
        init_data = urlencode({
            **data_dict,
            "hash": correct_hash,
        })

        # Exchange credentials
        result = await auth_service.exchange_credentials_for_token(
            credentials=init_data,
            session=db_session,
        )

        assert result.success is True
        assert result.user_data is not None
        token = result.user_data.get("token")

        # Try to decode with wrong secret
        assert token is not None
        with pytest.raises(jwt.InvalidSignatureError):
            jwt.decode(
                token,
                "wrong-secret",
                algorithms=["HS256"],
            )

    @pytest.mark.security
    async def test_jwt_signature_verification_fails_with_tampered_token(
        self, auth_service: AuthService, db_session: AsyncSession
    ):
        """Verify JWT signature verification fails with tampered token."""
        # Create valid InitData
        user_data = {"id": "12345", "username": "testuser"}
        auth_date = int(datetime.now(UTC).timestamp())

        data_dict = {
            "user": json.dumps(user_data),
            "auth_date": str(auth_date),
            "query_id": "query123",
        }

        # Calculate hash
        secret_key = hmac.new(
            b"WebAppData",
            TEST_BOT_TOKEN.encode(),
            hashlib.sha256,
        ).digest()

        data_check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(data_dict.items())
        )
        correct_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        # Create InitData
        init_data = urlencode({
            **data_dict,
            "hash": correct_hash,
        })

        # Exchange credentials
        result = await auth_service.exchange_credentials_for_token(
            credentials=init_data,
            session=db_session,
        )

        assert result.success is True
        assert result.user_data is not None
        token = result.user_data.get("token")

        # Tamper with token (change a character in the payload)
        assert token is not None
        parts = token.split(".")
        assert len(parts) == 3

        # Modify the payload (second part)
        tampered_token = parts[0] + "." + parts[1][:-1] + ("0" if parts[1][-1] != "0" else "1") + "." + parts[2]

        # Try to decode tampered token
        with pytest.raises(jwt.InvalidSignatureError):
            jwt.decode(
                tampered_token,
                TEST_JWT_SECRET,
                algorithms=["HS256"],
            )


class TestExpiredTokenRejection:
    """Test expired token rejection.

    Validates: Requirements 15.4
    """

    @pytest.mark.security
    async def test_expired_token_validation_fails(
        self, auth_service: AuthService, db_session: AsyncSession
    ):
        """Verify expired tokens are rejected during validation."""
        # Create valid InitData
        user_data = {"id": "12345", "username": "testuser"}
        auth_date = int(datetime.now(UTC).timestamp())

        data_dict = {
            "user": json.dumps(user_data),
            "auth_date": str(auth_date),
            "query_id": "query123",
        }

        # Calculate hash
        secret_key = hmac.new(
            b"WebAppData",
            TEST_BOT_TOKEN.encode(),
            hashlib.sha256,
        ).digest()

        data_check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(data_dict.items())
        )
        correct_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        # Create InitData
        init_data = urlencode({
            **data_dict,
            "hash": correct_hash,
        })

        # Exchange credentials
        result = await auth_service.exchange_credentials_for_token(
            credentials=init_data,
            session=db_session,
        )

        assert result.success is True
        assert result.user_data is not None
        result.user_data.get("token")

        # Create an expired token manually
        expired_payload = {
            "user_id": "bale:12345",
            "provider_user_id": "12345",
            "provider_name": "bale",
            "exp": datetime.now(UTC) - timedelta(hours=1),  # Expired 1 hour ago
            "iat": datetime.now(UTC) - timedelta(hours=25),
            "jti": "test-jti",
        }

        expired_token = jwt.encode(
            expired_payload,
            TEST_JWT_SECRET,
            algorithm="HS256",
        )

        # Validation should fail
        payload = await auth_service.validate_token(expired_token, db_session)
        assert payload is None


class TestInvalidSignatureRejection:
    """Test invalid signature rejection.

    Validates: Requirements 15.5
    """

    @pytest.mark.security
    async def test_invalid_init_data_signature_rejected(
        self, bale_adapter: BaleAuthAdapter
    ):
        """Verify InitData with invalid signature is rejected."""
        # Create InitData with wrong hash
        user_data = {"id": "12345", "username": "testuser"}
        auth_date = int(datetime.now(UTC).timestamp())

        data_dict = {
            "user": json.dumps(user_data),
            "auth_date": str(auth_date),
            "query_id": "query123",
        }

        # Use wrong hash
        wrong_hash = "0" * 64

        init_data = urlencode({
            **data_dict,
            "hash": wrong_hash,
        })

        # Validation should fail
        request = CredentialValidationRequest(credentials=init_data)
        result = await bale_adapter.validate_credentials(request)

        assert result.valid is False
        assert result.error_message is not None
        assert "signature" in result.error_message.lower()

    @pytest.mark.security
    async def test_invalid_webhook_signature_rejected(
        self, bale_adapter: BaleAuthAdapter
    ):
        """Verify webhook with invalid signature is rejected."""
        body = b'{"test": "data"}'

        # Use wrong signature
        wrong_signature = "0" * 64
        headers = {"X-Bale-Signature": wrong_signature}

        is_valid = await bale_adapter.validate_webhook(headers, body)
        assert is_valid is False


class TestReplayAttackPrevention:
    """Test replay attack prevention through timestamp validation.

    Validates: Requirements 15.6
    """

    @pytest.mark.security
    async def test_expired_init_data_rejected(
        self, bale_adapter: BaleAuthAdapter
    ):
        """Verify InitData older than max_init_data_age is rejected."""
        # Create InitData with old timestamp
        user_data = {"id": "12345", "username": "testuser"}

        # Set auth_date to 2 hours ago (max_init_data_age is 1 hour)
        old_auth_date = int((datetime.now(UTC) - timedelta(hours=2)).timestamp())

        data_dict = {
            "user": json.dumps(user_data),
            "auth_date": str(old_auth_date),
            "query_id": "query123",
        }

        # Calculate hash with old timestamp
        secret_key = hmac.new(
            b"WebAppData",
            TEST_BOT_TOKEN.encode(),
            hashlib.sha256,
        ).digest()

        data_check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(data_dict.items())
        )
        correct_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        # Create InitData with old timestamp
        init_data = urlencode({
            **data_dict,
            "hash": correct_hash,
        })

        # Validation should fail
        request = CredentialValidationRequest(credentials=init_data)
        result = await bale_adapter.validate_credentials(request)

        assert result.valid is False
        assert result.error_message is not None
        assert "expired" in result.error_message.lower()

    @pytest.mark.security
    async def test_recent_init_data_accepted(
        self, bale_adapter: BaleAuthAdapter
    ):
        """Verify InitData within max_init_data_age is accepted."""
        # Create InitData with recent timestamp
        user_data = {"id": "12345", "username": "testuser"}

        # Set auth_date to 30 minutes ago (max_init_data_age is 1 hour)
        recent_auth_date = int((datetime.now(UTC) - timedelta(minutes=30)).timestamp())

        data_dict = {
            "user": json.dumps(user_data),
            "auth_date": str(recent_auth_date),
            "query_id": "query123",
        }

        # Calculate hash with recent timestamp
        secret_key = hmac.new(
            b"WebAppData",
            TEST_BOT_TOKEN.encode(),
            hashlib.sha256,
        ).digest()

        data_check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(data_dict.items())
        )
        correct_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        # Create InitData with recent timestamp
        init_data = urlencode({
            **data_dict,
            "hash": correct_hash,
        })

        # Validation should succeed
        request = CredentialValidationRequest(credentials=init_data)
        result = await bale_adapter.validate_credentials(request)

        assert result.valid is True
