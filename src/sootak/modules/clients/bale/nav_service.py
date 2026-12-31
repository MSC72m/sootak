"""Bale navigation service — shared implementation bound to Bale."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sootak.modules.clients.bale.formatter import BaleNavFormatter
from sootak.modules.clients.base.nav_service import PlatformNavService


if TYPE_CHECKING:
    from sootak.modules.clients.base.contracts import (
        AdapterDeliveryPort,
        AdapterStateStorePort,
    )


class BaleNavService(PlatformNavService):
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
            formatter=BaleNavFormatter(),
        )
