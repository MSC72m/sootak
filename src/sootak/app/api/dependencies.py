from functools import lru_cache
from typing import Annotated, Any

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.config import get_settings
from sootak.modules.auth.application.auth_service import AuthService
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter
from sootak.modules.billing.application.entitlement_service import EntitlementService
from sootak.modules.intelligence.application.services import (
    SummaryService,
    TasksService,
    TranslationService,
)
from sootak.modules.intelligence.infrastructure.repositories import SqlAlchemyIntelligenceRepository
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


bearer_scheme = HTTPBearer(auto_error=False)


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


def get_summary_service(
    session: AsyncSession = Depends(get_db_session),
    queue_publisher = Depends(get_publisher),
) -> SummaryService:
    return SummaryService(
        intelligence_repository=SqlAlchemyIntelligenceRepository(session),
        transcription_repository=SqlAlchemyTranscriptionRepository(session),
        queue_publisher=queue_publisher,
        entitlement_service=EntitlementService(session),
    )


def get_tasks_service(
    session: AsyncSession = Depends(get_db_session),
    queue_publisher = Depends(get_publisher),
) -> TasksService:
    return TasksService(
        intelligence_repository=SqlAlchemyIntelligenceRepository(session),
        transcription_repository=SqlAlchemyTranscriptionRepository(session),
        queue_publisher=queue_publisher,
        entitlement_service=EntitlementService(session),
    )


def get_translation_service(
    session: AsyncSession = Depends(get_db_session),
    queue_publisher = Depends(get_publisher),
) -> TranslationService:
    return TranslationService(
        intelligence_repository=SqlAlchemyIntelligenceRepository(session),
        transcription_repository=SqlAlchemyTranscriptionRepository(session),
        queue_publisher=queue_publisher,
        entitlement_service=EntitlementService(session),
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


async def get_current_auth_payload(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> dict[str, Any]:
    """Resolve the bearer session token through the centralized auth service."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )

    payload = await auth_service.validate_token(credentials.credentials, session)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired bearer token",
        )

    return payload


async def get_current_user_id(
    payload: Annotated[dict[str, Any], Depends(get_current_auth_payload)],
) -> str:
    user_id = payload.get("user_id")
    if not isinstance(user_id, str) or not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token payload",
        )
    return user_id


async def get_current_bearer_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )
    return credentials.credentials
