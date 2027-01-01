"""Bale authentication adapter.

This module implements the auth adapter protocol for Bale messenger platform,
handling InitData validation and webhook signature verification using HMAC-SHA256.
"""

from datetime import UTC, datetime
import hashlib
import hmac
import logging

from sootak.modules.auth.domain.ports import (
    CredentialValidationRequest,
    CredentialValidationResult,
)
from sootak.modules.auth.infrastructure.adapters._init_data import (
    invalid as _invalid,
    run_validation,
)


logger = logging.getLogger(__name__)


class BaleAuthAdapter:
    """Authentication adapter for Bale messenger platform.

    Implements HMAC-SHA256 signature verification for InitData and webhooks,
    following Bale's authentication protocol.
    """

    def __init__(self, bot_token: str, max_init_data_age: int):
        """Initialize Bale auth adapter.

        Args:
            bot_token: Bale bot token for signature verification
            max_init_data_age: Maximum age of InitData in seconds
        """
        self._bot_token = bot_token
        self._max_init_data_age = max_init_data_age

    def get_provider_name(self) -> str:
        """Return the provider name.

        Returns:
            "bale"
        """
        return "bale"

    def _auth_date_or_error(self, parsed: dict) -> int | None | CredentialValidationResult:
        """Return the auth_date epoch (``None`` when absent), or an expired-result.

        A malformed (non-numeric) auth_date raises ``ValueError`` through to
        the caller's catch-all, preserving the established error message.
        """
        auth_date_str = parsed.get("auth_date", [None])[0]
        if not auth_date_str:
            return None
        auth_date = int(auth_date_str)
        current_time = int(datetime.now(UTC).timestamp())
        if current_time - auth_date > self._max_init_data_age:
            logger.warning(f"InitData too old: {current_time - auth_date}s")
            return _invalid("InitData expired")
        return auth_date

    async def validate_credentials(
        self, request: CredentialValidationRequest
    ) -> CredentialValidationResult:
        """Validate Bale InitData using HMAC-SHA256.

        Process:
        1. Parse InitData query string
        2. Extract hash parameter
        3. Reconstruct data_check_string from remaining parameters
        4. Calculate secret_key = HMAC-SHA256("WebAppData", bot_token)
        5. Calculate expected_hash = HMAC-SHA256(data_check_string, secret_key)
        6. Compare hashes using constant-time comparison
        7. Verify auth_date is within max_init_data_age
        8. Extract and parse user data

        Args:
            request: Credential validation request with InitData

        Returns:
            Validation result with user data if valid
        """
        return run_validation(
            request.credentials,
            bot_token=self._bot_token,
            platform="bale",
            logger=logger,
            auth_date_or_error=self._auth_date_or_error,
        )

    async def validate_webhook(
        self, headers: dict[str, str], body: bytes
    ) -> bool:
        """Validate Bale webhook signature.

        Process:
        1. Extract X-Bale-Signature header
        2. Calculate HMAC-SHA256(body, bot_token)
        3. Compare with header value using constant-time comparison

        Args:
            headers: Request headers
            body: Request body

        Returns:
            True if signature is valid, False otherwise
        """
        # Get signature from headers
        signature = headers.get("X-Bale-Signature")
        if not signature:
            logger.warning("Missing X-Bale-Signature header")
            return False

        # Calculate expected signature
        secret = self._bot_token.encode()
        expected_signature = hmac.new(secret, body, hashlib.sha256).hexdigest()

        # Compare signatures using constant-time comparison
        is_valid = hmac.compare_digest(signature, expected_signature)
        if not is_valid:
            logger.warning("Invalid webhook signature")

        return is_valid
