import httpx

from sootak.common.config import get_settings
from sootak.modules.clients.base.adapter import BasePlatformAdapterService
from sootak.modules.clients.base.contracts import (
    AdapterDeliveryPort,
    AdapterFormatterPort,
    AdapterStateStorePort,
)
from sootak.modules.clients.base.formatter import PlatformStatusFormatter
from sootak.modules.clients.base.state_store import RedisAdapterStateStore
from sootak.modules.clients.telegram.backend_api import TelegramBackendApiClient
from sootak.modules.clients.telegram.delivery import TelegramDelivery


class TelegramAdapterService(BasePlatformAdapterService):
    def __init__(
        self,
        *,
        state_store: AdapterStateStorePort | None = None,
        delivery: AdapterDeliveryPort | None = None,
        formatter: AdapterFormatterPort | None = None,
        backend_api: TelegramBackendApiClient | None = None,
    ) -> None:
        settings = get_settings()
        super().__init__(
            platform="telegram",
            state_store=state_store
            or RedisAdapterStateStore(namespace="adapter_state", ttl_sec=86400),
            delivery=delivery or TelegramDelivery(),
            formatter=formatter or PlatformStatusFormatter(),
            backend_api=backend_api
            or TelegramBackendApiClient(
                http_client=httpx.AsyncClient(timeout=settings.telegram_backend_api_timeout_sec)
            ),
            min_edit_interval_sec=max(0.2, settings.telegram_status_min_edit_interval_sec),
        )
