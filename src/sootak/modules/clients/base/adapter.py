from abc import ABC, abstractmethod

from sootak.modules.clients.base.contracts import (
    AdapterDeliveryPort,
    AdapterFormatterPort,
    AdapterStateStorePort,
    RequestStatusView,
)
from sootak.modules.clients.base.service import AdapterStatusCardService


class BasePlatformAdapterService(ABC):
    def __init__(
        self,
        *,
        platform: str,
        state_store: AdapterStateStorePort,
        min_edit_interval_sec: float = 2.5,
    ) -> None:
        self._platform = platform
        self._status_service = AdapterStatusCardService(
            platform=platform,
            formatter=self._build_formatter(),
            delivery=self._build_delivery(),
            state_store=state_store,
            min_edit_interval_sec=min_edit_interval_sec,
        )

    @abstractmethod
    def _build_formatter(self) -> AdapterFormatterPort: ...

    @abstractmethod
    def _build_delivery(self) -> AdapterDeliveryPort: ...

    async def upsert_status_card(self, *, chat_id: str, view: RequestStatusView, force: bool = False) -> str:
        return await self._status_service.publish_or_edit_status(
            chat_id=chat_id,
            view=view,
            force=force,
        )
