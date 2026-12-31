"""Telegram navigation service — shared implementation bound to Telegram."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sootak.modules.clients.base.nav_service import PlatformNavService


if TYPE_CHECKING:
    from sootak.modules.clients.base.contracts import (
        AdapterDeliveryPort,
        AdapterStateStorePort,
    )
from sootak.modules.clients.telegram.formatter import TelegramNavFormatter


class TelegramNavService(PlatformNavService):
    def __init__(
        self,
        *,
        platform: str,
        delivery: AdapterDeliveryPort,
        state_store: AdapterStateStorePort,
    ) -> None:
        super().__init__(
            platform=platform,
            delivery=delivery,
            state_store=state_store,
            formatter=TelegramNavFormatter(),
        )
