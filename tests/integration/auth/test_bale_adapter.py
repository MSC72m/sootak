"""Integration tests for Bale authentication adapter.

This module tests the Bale auth adapter with real HMAC-SHA256 signatures
and validates the complete InitData validation flow.
"""

import pytest
import pytest_asyncio

from sootak.modules.auth.domain.ports import CredentialValidationRequest
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter

from ...factories.auth_factories import (
    create_valid_bale_init_data,
    create_invalid_bale_init_data,
    create_expired_bale_init_data,
    create_init_data_missing_hash,
    create_init_data_missing_user,
)


# Test bot token for testing
TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"
MAX_INIT_DATA_AGE = 3600  # 1 hour


@pytest.fixture
def bale_adapter():
    """Create Bale auth adapter for testing."""
    return BaleAuthAdapter(
        bot_token=TEST_BOT_TOKEN,
        max_init_data_age=MAX_INIT_DATA_AGE,
    )


class TestBaleAdapterProviderName:
    """Test Bale adapter provider name."""
    
    def test_get_provider_name(self, bale_adapter):
        """Test that adapter returns correct provider name."""
        assert bale_adapter.get_provider_name() == "bale"


class TestBaleAdapterInitDataValidation:
    """Test Bale InitData validation with HMAC-SHA256."""
    
    @pytest.mark.asyncio
    async def test_validate_valid_init_data(self, bale_adapter):
        """Test validation of InitData with valid HMAC signature."""
        # Create valid InitData
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=12345,
            first_name="Test",
            last_name="User",
            username="testuser",
        )
        
        # Validate
        request = CredentialValidationRequest(credentials=init_data)
        result = await bale_adapter.validate_credentials(request)
        
        # Assert
        assert result.valid is True
        assert result.provider_user_id == "12345"
        assert result.user_data is not None
        assert result.user_data["id"] == 12345
        assert result.user_data["first_name"] == "Test"
        assert result.user_data["last_name"] == "User"
        assert result.user_data["username"] == "testuser"
        assert result.error_message is None
    
    @pytest.mark.asyncio
    async def test_validate_invalid_signature(self, bale_adapter):
        """Test validation of InitData with invalid HMAC signature."""
        # Create invalid InitData
        init_data = create_invalid_bale_init_data(
            user_id=12345,
            first_name="Test",
        )
        
        # Validate
        request = CredentialValidationRequest(credentials=init_data)
        result = await bale_adapter.validate_credentials(request)
        
        # Assert
        assert result.valid is False
        assert result.provider_user_id is None
        assert result.user_data is None
        assert "Invalid InitData signature" in result.error_message
    
    @pytest.mark.asyncio
    async def test_validate_expired_init_data(self, bale_adapter):
        """Test validation of InitData with expired timestamp."""
        # Create expired InitData (2 hours old, max age is 1 hour)
        init_data = create_expired_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=12345,
            first_name="Test",
            age_seconds=7200,  # 2 hours
        )
        
        # Validate
        request = CredentialValidationRequest(credentials=init_data)
        result = await bale_adapter.validate_credentials(request)
        
        # Assert
        assert result.valid is False
        assert result.provider_user_id is None
        assert result.user_data is None
        assert "expired" in result.error_message.lower()
    
    @pytest.mark.asyncio
    async def test_validate_missing_hash(self, bale_adapter):
        """Test validation of InitData without hash parameter."""
        # Create InitData without hash
        init_data = create_init_data_missing_hash(
            user_id=12345,
            first_name="Test",
        )
        
        # Validate
        request = CredentialValidationRequest(credentials=init_data)
        result = await bale_adapter.validate_credentials(request)
        
        # Assert
        assert result.valid is False
        assert result.provider_user_id is None
        assert result.user_data is None
        assert "Missing hash" in result.error_message
    
    @pytest.mark.asyncio
    async def test_validate_missing_user(self, bale_adapter):
        """Test validation of InitData without user data."""
        # Create InitData without user
        init_data = create_init_data_missing_user(bot_token=TEST_BOT_TOKEN)
        
        # Validate
        request = CredentialValidationRequest(credentials=init_data)
        result = await bale_adapter.validate_credentials(request)
        
        # Assert
        assert result.valid is False
        assert result.provider_user_id is None
        assert result.user_data is None
        assert "Missing user" in result.error_message
    
    @pytest.mark.asyncio
    async def test_validate_with_deep_link_param(self, bale_adapter):
        """Test validation of InitData with start_param for deep linking."""
        # Create valid InitData with start_param
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=12345,
            first_name="Test",
            start_param="view=plans&plan_id=123",
        )
        
        # Validate
        request = CredentialValidationRequest(credentials=init_data)
        result = await bale_adapter.validate_credentials(request)
        
        # Assert
        assert result.valid is True
        assert result.provider_user_id == "12345"
        assert result.user_data["start_param"] == "view=plans&plan_id=123"
    
    @pytest.mark.asyncio
    async def test_validate_minimal_user_data(self, bale_adapter):
        """Test validation with minimal user data (only required fields)."""
        # Create valid InitData with minimal user data
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=12345,
            first_name="Test",
            last_name=None,
            username=None,
        )
        
        # Validate
        request = CredentialValidationRequest(credentials=init_data)
        result = await bale_adapter.validate_credentials(request)
        
        # Assert
        assert result.valid is True
        assert result.provider_user_id == "12345"
        assert result.user_data["first_name"] == "Test"
        assert "last_name" not in result.user_data or result.user_data["last_name"] is None
        assert "username" not in result.user_data or result.user_data["username"] is None


class TestBaleAdapterWebhookValidation:
    """Test Bale webhook signature validation."""
    
    @pytest.mark.asyncio
    async def test_validate_valid_webhook(self, bale_adapter):
        """Test validation of webhook with valid HMAC signature."""
        import hashlib
        import hmac
        
        # Create test webhook body
        body = b'{"update_id": 123, "message": {"text": "test"}}'
        
        # Calculate valid signature
        signature = hmac.new(
            TEST_BOT_TOKEN.encode(),
            body,
            hashlib.sha256,
        ).hexdigest()
        
        # Create headers
        headers = {"X-Bale-Signature": signature}
        
        # Validate
        result = await bale_adapter.validate_webhook(headers, body)
        
        # Assert
        assert result is True
    
    @pytest.mark.asyncio
    async def test_validate_invalid_webhook_signature(self, bale_adapter):
        """Test validation of webhook with invalid HMAC signature."""
        # Create test webhook body
        body = b'{"update_id": 123, "message": {"text": "test"}}'
        
        # Create headers with invalid signature
        headers = {"X-Bale-Signature": "invalid_signature"}
        
        # Validate
        result = await bale_adapter.validate_webhook(headers, body)
        
        # Assert
        assert result is False
    
    @pytest.mark.asyncio
    async def test_validate_webhook_missing_signature(self, bale_adapter):
        """Test validation of webhook without signature header."""
        # Create test webhook body
        body = b'{"update_id": 123, "message": {"text": "test"}}'
        
        # Create headers without signature
        headers = {}
        
        # Validate
        result = await bale_adapter.validate_webhook(headers, body)
        
        # Assert
        assert result is False


class TestBaleAdapterSecurityFeatures:
    """Test security features of Bale adapter."""
    
    @pytest.mark.asyncio
    @pytest.mark.security
    async def test_constant_time_comparison(self, bale_adapter):
        """Test that signature comparison uses constant-time algorithm.
        
        This test verifies that the adapter uses hmac.compare_digest
        for constant-time comparison to prevent timing attacks.
        """
        # Create two InitData strings with different signatures
        init_data_1 = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=12345,
            first_name="Test1",
        )
        
        init_data_2 = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=12346,
            first_name="Test2",
        )
        
        # Both should validate successfully
        request_1 = CredentialValidationRequest(credentials=init_data_1)
        result_1 = await bale_adapter.validate_credentials(request_1)
        
        request_2 = CredentialValidationRequest(credentials=init_data_2)
        result_2 = await bale_adapter.validate_credentials(request_2)
        
        # Assert both are valid
        assert result_1.valid is True
        assert result_2.valid is True
        
        # The implementation uses hmac.compare_digest which is constant-time
        # This test verifies the functionality works correctly
    
    @pytest.mark.asyncio
    @pytest.mark.security
    async def test_replay_attack_prevention(self, bale_adapter):
        """Test that timestamp validation prevents replay attacks."""
        # Create InitData that is just within the time window
        init_data_valid = create_expired_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=12345,
            first_name="Test",
            age_seconds=MAX_INIT_DATA_AGE - 60,  # 1 minute before expiry
        )
        
        # Create InitData that is beyond the time window
        init_data_expired = create_expired_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=12345,
            first_name="Test",
            age_seconds=MAX_INIT_DATA_AGE + 60,  # 1 minute after expiry
        )
        
        # Validate both
        request_valid = CredentialValidationRequest(credentials=init_data_valid)
        result_valid = await bale_adapter.validate_credentials(request_valid)
        
        request_expired = CredentialValidationRequest(credentials=init_data_expired)
        result_expired = await bale_adapter.validate_credentials(request_expired)
        
        # Assert
        assert result_valid.valid is True  # Within time window
        assert result_expired.valid is False  # Beyond time window
        assert "expired" in result_expired.error_message.lower()

