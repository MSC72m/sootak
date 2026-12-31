"""Telegram delivery — thin platform binding of the shared delivery."""

from __future__ import annotations

from aiogram import Bot

from sootak.common.config import get_settings
from sootak.modules.clients.base.delivery import (
    PlatformDelivery,
    PlatformDeliveryConfig,
    PlatformDeliveryConfigurationError,
    PlatformRetryPolicy,
)


__all__ = [
    "PlatformDeliveryConfig",
    "PlatformRetryPolicy",
    "TelegramDelivery",
    "TelegramDeliveryConfigurationError",
    "TelegramRetryPolicy",
]

TelegramRetryPolicy = PlatformRetryPolicy
TelegramDeliveryConfigurationError = PlatformDeliveryConfigurationError


def _telegram_config() -> PlatformDeliveryConfig:
    settings = get_settings()
    return PlatformDeliveryConfig(
        platform="telegram",
        bot_token=settings.telegram_bot_token,
        api_base_url=settings.telegram_api_base_url,
        api_file_base_url=settings.telegram_api_file_base_url,
        url_buttons=True,
    )


class TelegramDelivery(PlatformDelivery):
    _PLATFORM = "telegram"

    def __init__(
        self,
        *,
        bot: Bot | None = None,
        retry_policy: PlatformRetryPolicy | None = None,
    ) -> None:
        super().__init__(config=_telegram_config(), bot=bot, retry_policy=retry_policy)
