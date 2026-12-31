from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from sootak.modules.clients.base.service import AdapterStatusCardService


if TYPE_CHECKING:
    from sootak.modules.clients.base.backend_api import PlatformBackendApiClient
    from sootak.modules.clients.base.contracts import (
        AdapterDeliveryPort,
        AdapterFormatterPort,
        AdapterStateStorePort,
        RequestStatusView,
    )


class BasePlatformAdapterService(ABC):
    """Composition root for a platform adapter's shared components."""

    def __init__(
        self,
        *,
        platform: str,
        state_store: AdapterStateStorePort,
        delivery: AdapterDeliveryPort | None = None,
        formatter: AdapterFormatterPort | None = None,
        backend_api: PlatformBackendApiClient | None = None,
        min_edit_interval_sec: float = 2.5,
    ) -> None:
        self._platform = platform
        self._state_store = state_store
        self._delivery_impl = delivery or self._build_delivery()
        self._formatter_impl = formatter or self._build_formatter()
        self._backend_api = backend_api
        self._status_service = AdapterStatusCardService(
            platform=platform,
            formatter=self._formatter_impl,
            delivery=self._delivery_impl,
            state_store=state_store,
            min_edit_interval_sec=min_edit_interval_sec,
        )

    @abstractmethod
    def _build_formatter(self) -> AdapterFormatterPort: ...

    @abstractmethod
    def _build_delivery(self) -> AdapterDeliveryPort: ...

    @property
    def platform(self) -> str:
        return self._platform

    @property
    def delivery(self) -> AdapterDeliveryPort:
        return self._delivery_impl

    @property
    def formatter(self) -> AdapterFormatterPort:
        return self._formatter_impl

    @property
    def state_store(self) -> AdapterStateStorePort:
        return self._state_store

    @property
    def backend_api(self) -> PlatformBackendApiClient:
        if self._backend_api is None:
            raise RuntimeError(f"{self._platform} adapter has no backend_api configured")
        return self._backend_api

    async def upsert_status_card(self, *, chat_id: str, view: RequestStatusView, force: bool = False) -> str:
        return await self._status_service.publish_or_edit_status(
            chat_id=chat_id,
            view=view,
            force=force,
        )
