from sootak.app.bootstrap.providers import get_bale_backend_api_client
from sootak.common.config import get_settings
from sootak.modules.clients.bale.backend_api import BaleBackendApiClient
from sootak.modules.clients.bale.delivery import BaleDelivery
from sootak.modules.clients.base.adapter import BasePlatformAdapterService
from sootak.modules.clients.base.contracts import (
    AdapterDeliveryPort,
    AdapterFormatterPort,
    AdapterStateStorePort,
)
from sootak.modules.clients.base.formatter import PlatformStatusFormatter
from sootak.modules.clients.base.state_store import RedisAdapterStateStore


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
        super().__init__(
            platform="bale",
            state_store=state_store
            or RedisAdapterStateStore(namespace="adapter_state", ttl_sec=86400),
            delivery=delivery or BaleDelivery(),
            formatter=formatter or PlatformStatusFormatter(),
            backend_api=backend_api or get_bale_backend_api_client(),
            min_edit_interval_sec=max(0.2, settings.bale_status_min_edit_interval_sec),
        )
