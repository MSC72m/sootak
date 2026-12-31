"""Telegram authentication adapter.

Mirrors the Bale ``WebAppData`` HMAC-SHA256 InitData validation scheme
(Telegram uses the same scheme for Mini Apps), with Telegram-correct
semantics: ``auth_date`` is required, stale *and* far-future timestamps are
rejected, and the provider user id comes from the ``user`` object's ``id``.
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


class TelegramAuthAdapter:
    """Authentication adapter for the Telegram Mini App platform."""

    def __init__(
        self,
        bot_token: str,
        max_init_data_age: int,
        *,
        max_auth_date_future_skew_sec: int = 300,
    ):
        self._bot_token = bot_token
        self._max_init_data_age = max_init_data_age
        self._max_auth_date_future_skew_sec = max_auth_date_future_skew_sec

    def get_provider_name(self) -> str:
        return "telegram"

    def _signature_error(self, parsed: dict) -> CredentialValidationResult | None:
        """Validate the HMAC signature; ``None`` means the signature is valid."""
        received_hash = parsed.get("hash", [None])[0]
        if not received_hash:
            logger.warning("Missing hash in Telegram InitData")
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
            logger.warning("Invalid Telegram InitData hash")
            return _invalid("Invalid InitData signature")
        return None

    def _auth_date_or_error(self, parsed: dict) -> int | CredentialValidationResult:
        """Parse and age-bound ``auth_date``; returns the epoch or an error result."""
        auth_date_str = parsed.get("auth_date", [None])[0]
        if not auth_date_str:
            logger.warning("Missing auth_date in Telegram InitData")
            return _invalid("Missing auth_date in InitData")
        try:
            auth_date = int(auth_date_str)
        except ValueError:
            logger.warning("Invalid auth_date in Telegram InitData")
            return _invalid("Invalid auth_date in InitData")
        current_time = int(datetime.now(UTC).timestamp())
        if current_time - auth_date > self._max_init_data_age:
            logger.warning("Telegram InitData too old: %ss", current_time - auth_date)
            return _invalid("InitData expired")
        if auth_date - current_time > self._max_auth_date_future_skew_sec:
            logger.warning(
                "Telegram InitData auth_date too far in future: %ss",
                auth_date - current_time,
            )
            return _invalid("InitData expired")
        return auth_date

    def _user_result(self, parsed: dict, auth_date: int) -> CredentialValidationResult:
        """Build the success result from the ``user`` payload (or an error result)."""
        user_json = parsed.get("user", [None])[0]
        if not user_json:
            logger.warning("Missing user in Telegram InitData")
            return _invalid("Missing user data in InitData")
        user_data = json.loads(unquote(user_json))
        raw_user_id = user_data.get("id") if isinstance(user_data, dict) else None
        if raw_user_id is None or str(raw_user_id) in ("", "None"):
            logger.warning("Missing user ID in Telegram InitData")
            return _invalid("Missing user ID in InitData")
        provider_user_id = str(raw_user_id)
        user_data["auth_date"] = auth_date
        user_data["query_id"] = parsed.get("query_id", [None])[0]
        user_data["start_param"] = parsed.get("start_param", [None])[0]
        logger.info("Telegram InitData validated successfully: user_id=%s", provider_user_id)
        return CredentialValidationResult(
            valid=True,
            provider_user_id=provider_user_id,
            user_data=user_data,
            error_message=None,
        )

    async def validate_credentials(
        self, request: CredentialValidationRequest
    ) -> CredentialValidationResult:
        try:
            parsed = parse_qs(request.credentials)
            if (error := self._signature_error(parsed)) is not None:
                return error
            auth_date = self._auth_date_or_error(parsed)
            if isinstance(auth_date, CredentialValidationResult):
                return auth_date
            return self._user_result(parsed, auth_date)
        except Exception as exc:
            logger.error(f"Error validating Telegram InitData: {exc}")
            return _invalid(f"InitData validation error: {exc!s}")

    async def validate_webhook(
        self, headers: dict[str, str], body: bytes
    ) -> bool:
        """Validate a Telegram webhook secret-token header.

        Telegram webhooks carry ``X-Telegram-Bot-Api-Secret-Token`` (set via
        ``setWebhook(secret_token=...)``) instead of an HMAC body signature.
        ``body`` is unused; comparison is constant-time and fail-closed.
        """
        del body
        if not self._bot_token:
            return False
        provided = (
            headers.get("X-Telegram-Bot-Api-Secret-Token")
            or headers.get("x-telegram-bot-api-secret-token")
        )
        if not provided:
            return False
        return hmac.compare_digest(
            provided.encode("utf-8"),
            self._bot_token.encode("utf-8"),
        )
