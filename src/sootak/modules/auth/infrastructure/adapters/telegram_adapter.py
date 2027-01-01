"""Telegram authentication adapter.

Mirrors the Bale ``WebAppData`` HMAC-SHA256 InitData validation scheme
(Telegram uses the same scheme for Mini Apps), with Telegram-correct
semantics: ``auth_date`` is required, stale *and* far-future timestamps are
rejected, and the provider user id comes from the ``user`` object's ``id``.
"""

from datetime import UTC, datetime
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

    async def validate_credentials(
        self, request: CredentialValidationRequest
    ) -> CredentialValidationResult:
        return run_validation(
            request.credentials,
            bot_token=self._bot_token,
            platform="telegram",
            logger=logger,
            auth_date_or_error=self._auth_date_or_error,
        )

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
