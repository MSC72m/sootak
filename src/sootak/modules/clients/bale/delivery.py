"""Bale delivery — thin platform binding of the shared delivery."""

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
    "BaleDelivery",
    "BaleDeliveryConfigurationError",
    "BaleRetryPolicy",
    "PlatformDeliveryConfig",
    "PlatformRetryPolicy",
]

BaleRetryPolicy = PlatformRetryPolicy
BaleDeliveryConfigurationError = PlatformDeliveryConfigurationError


def _bale_config() -> PlatformDeliveryConfig:
    settings = get_settings()
    return PlatformDeliveryConfig(
        platform="bale",
        bot_token=settings.bale_bot_token,
        api_base_url=settings.bale_api_base_url,
        api_file_base_url=settings.bale_api_file_base_url,
        url_buttons=False,
        retry_max_attempts=max(1, settings.bale_delivery_retry_max),
        retry_base_delay_sec=settings.bale_delivery_retry_base_delay_sec,
        retry_max_delay_sec=settings.bale_delivery_retry_max_delay_sec,
    )


class BaleDelivery(PlatformDelivery):
    _PLATFORM = "bale"
    def __init__(
        self,
        *,
        bot: Bot | None = None,
        retry_policy: PlatformRetryPolicy | None = None,
    ) -> None:
        super().__init__(config=_bale_config(), bot=bot, retry_policy=retry_policy)
