from sootak.common.config import get_settings
from sootak.modules.clients.bale.backend_api import BaleBackendApiClient
from sootak.modules.clients.bale.delivery import BaleDelivery
from sootak.modules.clients.bale.formatter import BaleStatusFormatter
from sootak.modules.clients.base.adapter import BasePlatformAdapterService
from sootak.modules.clients.base.contracts import (
    AdapterDeliveryPort,
    AdapterFormatterPort,
    AdapterStateStorePort,
)
from sootak.modules.clients.base.state_store import RedisAdapterStateStore
from sootak.platform.container.providers import get_bale_backend_api_client


class BaleAdapterService(BasePlatformAdapterService):
    def __init__(
        self,
        *,
        state_store: AdapterStateStorePort | None = None,
        delivery: AdapterDeliveryPort | None = None,
        formatter: AdapterFormatterPort | None = None,
        backend_api: BaleBackendApiClient | None = None,
    ) -> None:
        settings = get_settings()
        self._delivery_impl = delivery or BaleDelivery()
        self._formatter_impl = formatter or BaleStatusFormatter()
        self._backend_api = backend_api or get_bale_backend_api_client()
        self._state_store = state_store or RedisAdapterStateStore(namespace="adapter_state", ttl_sec=86400)
        super().__init__(
            platform="bale",
            state_store=self._state_store,
            min_edit_interval_sec=max(0.2, settings.bale_status_min_edit_interval_sec),
        )

    def _build_formatter(self) -> AdapterFormatterPort:
        return self._formatter_impl

    def _build_delivery(self) -> AdapterDeliveryPort:
        return self._delivery_impl

    @property
    def backend_api(self) -> BaleBackendApiClient:
        return self._backend_api

    @property
    def state_store(self) -> AdapterStateStorePort:
        return self._state_store

    @property
    def delivery(self) -> AdapterDeliveryPort:
        return self._delivery_impl
