"""Characterization tests for the Telegram auth adapter.

Pins the exact ``error_message`` strings and divergent ``auth_date`` /
webhook semantics that must survive the Bale/Telegram adapter dedupe
(shared ``_init_data`` helpers). Telegram shares the Bale ``WebAppData``
HMAC scheme, so Bale factories are reused, plus a local signer for
payloads the factories cannot produce.
"""

from datetime import UTC, datetime
import hashlib
import hmac
import json
import logging
from urllib.parse import urlencode

import pytest

from sootak.modules.auth.domain.ports import CredentialValidationRequest
from sootak.modules.auth.infrastructure.adapters.telegram_adapter import TelegramAuthAdapter
from tests.factories.auth_factories import (
    create_init_data_missing_hash,
    create_init_data_missing_user,
    create_invalid_bale_init_data,
    create_valid_bale_init_data,
)


TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"
MAX_INIT_DATA_AGE = 3600


def _signed_init_data(data: dict[str, str]) -> str:
    """Sign an arbitrary payload dict with the shared WebAppData scheme."""
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret_key = hmac.new(b"WebAppData", TEST_BOT_TOKEN.encode(), hashlib.sha256).digest()
    correct_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode({**data, "hash": correct_hash})


def _user_json(**overrides: object) -> str:
    user: dict[str, object] = {"id": 12345, "first_name": "Test"}
    user.update(overrides)
    return json.dumps(user)


@pytest.fixture
def telegram_adapter() -> TelegramAuthAdapter:
    return TelegramAuthAdapter(bot_token=TEST_BOT_TOKEN, max_init_data_age=MAX_INIT_DATA_AGE)


def _request(credentials: str) -> CredentialValidationRequest:
    return CredentialValidationRequest(credentials=credentials)


class TestTelegramAdapterInitDataValidation:
    def test_get_provider_name(self, telegram_adapter: TelegramAuthAdapter) -> None:
        assert telegram_adapter.get_provider_name() == "telegram"

    @pytest.mark.asyncio
    async def test_validate_valid_init_data(self, telegram_adapter: TelegramAuthAdapter) -> None:
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=12345,
            first_name="Test",
            last_name="User",
            username="testuser",
        )

        result = await telegram_adapter.validate_credentials(_request(init_data))

        assert result.valid is True
        assert result.provider_user_id == "12345"
        assert result.user_data is not None
        assert result.user_data["first_name"] == "Test"
        assert isinstance(result.user_data["auth_date"], int)
        assert result.error_message is None

    @pytest.mark.asyncio
    async def test_validate_invalid_signature(self, telegram_adapter: TelegramAuthAdapter) -> None:
        init_data = create_invalid_bale_init_data(user_id=12345, first_name="Test")

        result = await telegram_adapter.validate_credentials(_request(init_data))

        assert result.valid is False
        assert result.error_message == "Invalid InitData signature"

    @pytest.mark.asyncio
    async def test_validate_missing_hash(self, telegram_adapter: TelegramAuthAdapter) -> None:
        init_data = create_init_data_missing_hash(user_id=12345, first_name="Test")

        result = await telegram_adapter.validate_credentials(_request(init_data))

        assert result.valid is False
        assert result.error_message == "Missing hash in InitData"

    @pytest.mark.asyncio
    async def test_validate_missing_user(self, telegram_adapter: TelegramAuthAdapter) -> None:
        init_data = create_init_data_missing_user(TEST_BOT_TOKEN)

        result = await telegram_adapter.validate_credentials(_request(init_data))

        assert result.valid is False
        assert result.error_message == "Missing user data in InitData"

    @pytest.mark.asyncio
    async def test_validate_missing_auth_date(self, telegram_adapter: TelegramAuthAdapter) -> None:
        init_data = _signed_init_data({"user": _user_json(), "query_id": "q1"})

        result = await telegram_adapter.validate_credentials(_request(init_data))

        assert result.valid is False
        assert result.error_message == "Missing auth_date in InitData"

    @pytest.mark.asyncio
    async def test_validate_invalid_auth_date(self, telegram_adapter: TelegramAuthAdapter) -> None:
        init_data = _signed_init_data({"user": _user_json(), "auth_date": "not-a-number"})

        result = await telegram_adapter.validate_credentials(_request(init_data))

        assert result.valid is False
        # Telegram catches the parse error internally — NOT the catch-all text.
        assert result.error_message == "Invalid auth_date in InitData"

    @pytest.mark.asyncio
    async def test_validate_expired_init_data(self, telegram_adapter: TelegramAuthAdapter) -> None:
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN, user_id=12345, auth_date_offset=-7200
        )

        result = await telegram_adapter.validate_credentials(_request(init_data))

        assert result.valid is False
        assert result.error_message == "InitData expired"

    @pytest.mark.asyncio
    @pytest.mark.security
    async def test_validate_future_auth_date_beyond_skew_rejected(
        self, telegram_adapter: TelegramAuthAdapter
    ) -> None:
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN, user_id=12345, auth_date_offset=3600
        )

        result = await telegram_adapter.validate_credentials(_request(init_data))

        assert result.valid is False
        assert result.error_message == "InitData expired"

    @pytest.mark.asyncio
    async def test_validate_future_auth_date_within_skew_accepted(
        self, telegram_adapter: TelegramAuthAdapter
    ) -> None:
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN, user_id=12345, auth_date_offset=60
        )

        result = await telegram_adapter.validate_credentials(_request(init_data))

        assert result.valid is True
        assert result.provider_user_id == "12345"

    @pytest.mark.asyncio
    async def test_validate_missing_user_id(self, telegram_adapter: TelegramAuthAdapter) -> None:
        now = str(int(datetime.now(UTC).timestamp()))
        init_data = _signed_init_data(
            {"user": json.dumps({"first_name": "Test"}), "auth_date": now}
        )

        result = await telegram_adapter.validate_credentials(_request(init_data))

        assert result.valid is False
        assert result.error_message == "Missing user ID in InitData"

    @pytest.mark.asyncio
    async def test_validate_with_start_param(self, telegram_adapter: TelegramAuthAdapter) -> None:
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN, user_id=12345, start_param="view=plans&plan_id=123"
        )

        result = await telegram_adapter.validate_credentials(_request(init_data))

        assert result.valid is True
        assert result.user_data is not None
        assert result.user_data["start_param"] == "view=plans&plan_id=123"

    @pytest.mark.asyncio
    async def test_missing_hash_logs_with_adapter_logger_name(
        self, telegram_adapter: TelegramAuthAdapter, caplog: pytest.LogCaptureFixture
    ) -> None:
        init_data = create_init_data_missing_hash(user_id=12345, first_name="Test")

        with caplog.at_level(
            logging.WARNING,
            logger="sootak.modules.auth.infrastructure.adapters.telegram_adapter",
        ):
            await telegram_adapter.validate_credentials(_request(init_data))

        assert caplog.records
        assert caplog.records[0].name.endswith("telegram_adapter")
        assert caplog.records[0].getMessage() == "Missing hash in Telegram InitData"


class TestTelegramAdapterWebhookValidation:
    BODY = b'{"update_id": 123}'

    @pytest.mark.asyncio
    async def test_valid_secret_header(self, telegram_adapter: TelegramAuthAdapter) -> None:
        headers = {"X-Telegram-Bot-Api-Secret-Token": TEST_BOT_TOKEN}
        assert await telegram_adapter.validate_webhook(headers, self.BODY) is True

    @pytest.mark.asyncio
    async def test_lowercase_header_fallback(self, telegram_adapter: TelegramAuthAdapter) -> None:
        headers = {"x-telegram-bot-api-secret-token": TEST_BOT_TOKEN}
        assert await telegram_adapter.validate_webhook(headers, self.BODY) is True

    @pytest.mark.asyncio
    async def test_missing_header(self, telegram_adapter: TelegramAuthAdapter) -> None:
        assert await telegram_adapter.validate_webhook({}, self.BODY) is False

    @pytest.mark.asyncio
    async def test_wrong_secret(self, telegram_adapter: TelegramAuthAdapter) -> None:
        headers = {"X-Telegram-Bot-Api-Secret-Token": "wrong"}
        assert await telegram_adapter.validate_webhook(headers, self.BODY) is False

    @pytest.mark.asyncio
    async def test_empty_token_fails_closed(self) -> None:
        adapter = TelegramAuthAdapter(bot_token="", max_init_data_age=MAX_INIT_DATA_AGE)
        assert await adapter.validate_webhook({"X-Telegram-Bot-Api-Secret-Token": ""}, self.BODY) is False
        assert await adapter.validate_webhook({"X-Telegram-Bot-Api-Secret-Token": "x"}, self.BODY) is False

    @pytest.mark.asyncio
    async def test_body_is_ignored(self, telegram_adapter: TelegramAuthAdapter) -> None:
        headers = {"X-Telegram-Bot-Api-Secret-Token": TEST_BOT_TOKEN}
        assert await telegram_adapter.validate_webhook(headers, b"") is True
        assert await telegram_adapter.validate_webhook(headers, b"anything") is True

    @pytest.mark.asyncio
    async def test_canonical_header_takes_precedence(
        self, telegram_adapter: TelegramAuthAdapter
    ) -> None:
        headers = {
            "X-Telegram-Bot-Api-Secret-Token": "wrong",
            "x-telegram-bot-api-secret-token": TEST_BOT_TOKEN,
        }
        assert await telegram_adapter.validate_webhook(headers, self.BODY) is False
