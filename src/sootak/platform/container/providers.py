from functools import lru_cache
import httpx

from sootak.modules.audio_chunking.service import AudioChunkingService
from sootak.modules.clients.bale.backend_api import BaleBackendApiClient
from sootak.modules.transcription.application.upload_service import UploadService
from sootak.modules.transcription.application.services import TranscriptionService
from sootak.modules.transcription.infrastructure.repositories import SqlAlchemyTranscriptionRepository
from sootak.platform.asr.call_limiter import AsrCallLimiter, AsrLimitConfigProvider
from sootak.platform.asr.factory import build_asr_adapter
from sootak.platform.db.session import get_db_session
from sootak.platform.metrics.store import get_metrics_store
from sootak.platform.queue.publisher import QueuePublisher
from sootak.platform.storage.s3 import S3Storage


@lru_cache(maxsize=1)
def get_asr_adapter():
    return build_asr_adapter()


@lru_cache(maxsize=1)
def get_asr_limit_provider() -> AsrLimitConfigProvider:
    return AsrLimitConfigProvider()


@lru_cache(maxsize=1)
def get_asr_call_limiter() -> AsrCallLimiter:
    from sootak.common.config import get_settings
    settings = get_settings()
    return AsrCallLimiter(
        provider=settings.asr_provider,
        config_provider=get_asr_limit_provider(),
    )


@lru_cache(maxsize=1)
def get_storage() -> S3Storage:
    return S3Storage()


@lru_cache(maxsize=1)
def get_chunking() -> AudioChunkingService:
    return AudioChunkingService()


@lru_cache(maxsize=1)
def get_publisher() -> QueuePublisher:
    return QueuePublisher()


@lru_cache(maxsize=1)
def get_bale_backend_http_client() -> httpx.AsyncClient:
    from sootak.common.config import get_settings
    settings = get_settings()
    return httpx.AsyncClient(timeout=settings.bale_backend_api_timeout_sec)


@lru_cache(maxsize=1)
def get_bale_backend_api_client() -> BaleBackendApiClient:
    return BaleBackendApiClient(http_client=get_bale_backend_http_client())


@lru_cache(maxsize=1)
def get_transcription_service() -> TranscriptionService:
    # Note: requires session dependency injection at call site
    raise RuntimeError("Use get_transcription_service_with_session for DI")


@lru_cache(maxsize=1)
def get_upload_service() -> UploadService:
    # Note: requires session dependency injection at call site
    raise RuntimeError("Use get_upload_service_with_session for DI")
