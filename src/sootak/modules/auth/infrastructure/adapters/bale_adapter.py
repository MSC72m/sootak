"""Bale authentication adapter.

This module implements the auth adapter protocol for Bale messenger platform,
handling InitData validation and webhook signature verification using HMAC-SHA256.
"""

from datetime import UTC, datetime
import hashlib
import hmac
import json
import logging
from urllib.parse import parse_qs, unquote

from sootak.modules.auth.domain.ports import (
    CredentialValidationRequest,
    CredentialValidationResult,
)


logger = logging.getLogger(__name__)


def _invalid(message: str) -> CredentialValidationResult:
    return CredentialValidationResult(
        valid=False,
        provider_user_id=None,
        user_data=None,
        error_message=message,
    )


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

    def _signature_error(self, parsed: dict) -> CredentialValidationResult | None:
        """Validate the HMAC signature; ``None`` means valid."""
        received_hash = parsed.get("hash", [None])[0]
        if not received_hash:
            logger.warning("Missing hash in InitData")
            return _invalid("Missing hash in InitData")
        data_check_items = []
        for key, values in sorted(parsed.items()):
            if key != "hash":
                value = values[0] if values else ""
                data_check_items.append(f"{key}={value}")
        data_check_string = "\n".join(data_check_items)
        secret_key = hmac.new(b"WebAppData", self._bot_token.encode(), hashlib.sha256).digest()
        expected_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(received_hash, expected_hash):
            logger.warning("Invalid InitData hash")
            return _invalid("Invalid InitData signature")
        return None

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

    def _user_result(self, parsed: dict, auth_date: int | None) -> CredentialValidationResult:
        """Build the success result from the ``user`` payload (or an error result)."""
        user_json = parsed.get("user", [None])[0]
        if not user_json:
            logger.warning("Missing user in InitData")
            return _invalid("Missing user data in InitData")
        user_data = json.loads(unquote(user_json))
        raw_user_id = user_data.get("id") if isinstance(user_data, dict) else None
        if raw_user_id is None or str(raw_user_id) in ("", "None"):
            logger.warning("Missing user ID in InitData")
            return _invalid("Missing user ID in InitData")
        bale_user_id = str(raw_user_id)
        user_data["auth_date"] = auth_date
        user_data["query_id"] = parsed.get("query_id", [None])[0]
        user_data["start_param"] = parsed.get("start_param", [None])[0]
        logger.info(f"InitData validated successfully: user_id={bale_user_id}")
        return CredentialValidationResult(
            valid=True,
            provider_user_id=bale_user_id,
            user_data=user_data,
            error_message=None,
        )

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
        try:
            parsed = parse_qs(request.credentials)
            if (error := self._signature_error(parsed)) is not None:
                return error
            auth_date = self._auth_date_or_error(parsed)
            if isinstance(auth_date, CredentialValidationResult):
                return auth_date
            return self._user_result(parsed, auth_date)
        except Exception as exc:
            logger.error(f"Error validating InitData: {exc}")
            return _invalid(f"InitData validation error: {exc!s}")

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
