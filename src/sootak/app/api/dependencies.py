from functools import lru_cache

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.config import get_settings
from sootak.modules.auth.application.auth_service import AuthService
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter
from sootak.modules.transcription.application.services import TranscriptionService
from sootak.modules.transcription.application.upload_service import UploadService
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.asr.call_limiter import AsrLimitConfigProvider
from sootak.platform.container.providers import (
    get_asr_limit_provider as get_cached_asr_limit_provider,
    get_publisher,
    get_storage,
)
from sootak.platform.db.session import get_db_session
from sootak.platform.metrics.store import DbMetricsStore, get_metrics_store


@lru_cache(maxsize=1)
def get_db_metrics_store() -> DbMetricsStore:
    return get_metrics_store()


def get_asr_limit_provider() -> AsrLimitConfigProvider:
    return get_cached_asr_limit_provider()


def get_transcription_service(
    session: AsyncSession = Depends(get_db_session),
    queue_publisher = Depends(get_publisher),
) -> TranscriptionService:
    repository = SqlAlchemyTranscriptionRepository(session)
    return TranscriptionService(repository=repository, queue_publisher=queue_publisher)


def get_upload_service(
    session: AsyncSession = Depends(get_db_session),
    storage = Depends(get_storage),
) -> UploadService:
    repository = SqlAlchemyTranscriptionRepository(session)
    return UploadService(
        repository=repository,
        storage=storage,
    )


@lru_cache(maxsize=1)
def get_bale_auth_adapter() -> BaleAuthAdapter:
    """Get Bale authentication adapter instance.
    
    Returns:
        Singleton BaleAuthAdapter instance
    """
    settings = get_settings()
    return BaleAuthAdapter(
        bot_token=settings.bale_bot_token,
        max_init_data_age=settings.miniapp_init_data_max_age_sec,
    )


def get_auth_service(
    adapter: BaleAuthAdapter = Depends(get_bale_auth_adapter),
) -> AuthService:
    """Get authentication service instance.
    
    Args:
        adapter: Bale auth adapter
    
    Returns:
        AuthService instance
    """
    settings = get_settings()
    return AuthService(
        adapter=adapter,
        jwt_secret=settings.jwt_secret,
        jwt_expiration_hours=settings.jwt_expiration_hours,
    )
