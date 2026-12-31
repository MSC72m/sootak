"""Telegram command/worker services — shared implementation bound to Telegram."""

from __future__ import annotations

from typing import Any

from sootak.common.config import get_settings
from sootak.modules.clients.base.command_helpers import PlatformCommandConfig
from sootak.modules.clients.base.command_service import PlatformCommandService
from sootak.modules.clients.base.publisher import PlatformQueuePublisher
from sootak.modules.clients.base.worker_services import (
    PlatformDeliveryWorkerService,
    PlatformMediaIngestWorkerService,
    PlatformOrchestrateWorkerService,
)
from sootak.modules.clients.telegram.service import TelegramAdapterService
from sootak.modules.transcription.domain.failures import FailureCause


__all__ = [
    "TelegramCommandService",
    "TelegramDeliveryWorkerService",
    "TelegramMediaIngestWorkerService",
    "TelegramOrchestrateWorkerService",
    "TelegramQueuePublisher",
]


class TelegramQueuePublisher(PlatformQueuePublisher):
    """Backward-compatible name for the platform-bound publisher."""

    def __init__(self, *, legacy: Any | None = None) -> None:
        super().__init__("telegram", legacy=legacy)


def _telegram_config() -> PlatformCommandConfig:
    settings = get_settings()
    return PlatformCommandConfig(
        platform="telegram",
        miniapp_url=settings.telegram_miniapp_url,
        require_confirmation=False,
        ai_in_bot=False,
        in_bot_purchase=False,
        media_ingest_failure_cause=FailureCause.TELEGRAM_MEDIA_INGEST_FAILED,
    )


# Platform is detected from the publisher in the base __init__; no Telegram-specific
# behavior exists to override, so this name is a plain alias.
TelegramOrchestrateWorkerService = PlatformOrchestrateWorkerService


class TelegramDeliveryWorkerService(PlatformDeliveryWorkerService):
    def __init__(self, *, adapter: TelegramAdapterService | None = None) -> None:
        super().__init__(adapter=adapter or TelegramAdapterService(), config=_telegram_config())


class TelegramCommandService(PlatformCommandService):
    def __init__(
        self,
        *,
        adapter: TelegramAdapterService | None = None,
        publisher: Any | None = None,
    ) -> None:
        super().__init__(
            adapter=adapter or TelegramAdapterService(),
            config=_telegram_config(),
            publisher=PlatformQueuePublisher.from_legacy(
                "telegram", publisher or TelegramQueuePublisher()
            ),
        )


class TelegramMediaIngestWorkerService(PlatformMediaIngestWorkerService):
    def __init__(
        self,
        *,
        command_service: TelegramCommandService | None = None,
        adapter: TelegramAdapterService | None = None,
    ) -> None:
        resolved_adapter = adapter or TelegramAdapterService()
        super().__init__(
            command_service=command_service or TelegramCommandService(adapter=resolved_adapter),
            adapter=resolved_adapter,
        )
