from functools import lru_cache
import hmac
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Header, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.config import Settings, get_settings
from sootak.modules.auth.application.auth_service import AuthService
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter
from sootak.modules.auth.infrastructure.adapters.telegram_adapter import TelegramAuthAdapter
from sootak.modules.intelligence.application.services import (
    ChaptersService,
    SummaryService,
    TasksService,
    TranslationService,
)
from sootak.modules.intelligence.infrastructure.repositories import SqlAlchemyIntelligenceRepository
from sootak.modules.transcription.application.services import TranscriptionService
from sootak.modules.transcription.application.upload_service import UploadService
from sootak.modules.transcription.infrastructure.billing_adapter import (
    NoopTranscriptionBilling,
    TranscriptionBillingAdapter,
)
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.asr.call_limiter import AsrLimitConfigProvider
from sootak.platform.container.billing_adapters import (
    build_billing_service,
    build_entitlement_service,
)
from sootak.platform.container.providers import (
    get_asr_limit_provider as get_cached_asr_limit_provider,
    get_publisher,
    get_storage,
)
from sootak.platform.db.session import get_db_session
from sootak.platform.metrics.store import DbMetricsStore, get_metrics_store


bearer_scheme = HTTPBearer(auto_error=False)


async def require_internal_admin(
    settings: Annotated[Settings, Depends(get_settings)],
    internal_admin_token: Annotated[str | None, Header(alias="X-Internal-Admin-Token")] = None,
) -> None:
    """Authorize a caller of ``/v1/internal/admin/*`` by shared secret.

    Fails closed: an unset/empty ``internal_admin_secret`` authenticates no
    one, and a missing/empty header is rejected. The comparison is
    constant-time (``hmac.compare_digest``), mirroring the internal
    bale-token gate in ``routers/internal_auth.py``.
    """
    expected = (settings.internal_admin_secret or "").strip()
    provided = internal_admin_token or ""
    if not expected or not provided or not hmac.compare_digest(
        provided.encode("utf-8"),
        expected.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid internal admin token",
        )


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
    settings = get_settings()
    billing: TranscriptionBillingAdapter | NoopTranscriptionBilling
    if settings.billing_enabled:
        from sootak.platform.container.billing_adapters import build_entitlement_service
        from sootak.platform.container.providers import get_billing_event_publisher

        billing = TranscriptionBillingAdapter(
            build_billing_service(session, event_publisher=get_billing_event_publisher()),
            cost_per_minute=settings.billing_transcription_cost_per_minute,
            # Subscription/welcome-trial policy gate + per-plan rate budget.
            entitlement_gate=build_entitlement_service(
                session
            ).check_transcription_entitlement,
        )
    else:
        billing = NoopTranscriptionBilling()
    return TranscriptionService(
        repository=repository,
        queue_publisher=queue_publisher,
        billing=billing,
    )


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
        entitlement_service=build_entitlement_service(session),
    )


def get_tasks_service(
    session: AsyncSession = Depends(get_db_session),
    queue_publisher = Depends(get_publisher),
) -> TasksService:
    return TasksService(
        intelligence_repository=SqlAlchemyIntelligenceRepository(session),
        transcription_repository=SqlAlchemyTranscriptionRepository(session),
        queue_publisher=queue_publisher,
        entitlement_service=build_entitlement_service(session),
    )


def get_translation_service(
    session: AsyncSession = Depends(get_db_session),
    queue_publisher = Depends(get_publisher),
) -> TranslationService:
    return TranslationService(
        intelligence_repository=SqlAlchemyIntelligenceRepository(session),
        transcription_repository=SqlAlchemyTranscriptionRepository(session),
        queue_publisher=queue_publisher,
        entitlement_service=build_entitlement_service(session),
    )


def get_chapters_service(
    session: AsyncSession = Depends(get_db_session),
    queue_publisher = Depends(get_publisher),
) -> ChaptersService:
    return ChaptersService(
        intelligence_repository=SqlAlchemyIntelligenceRepository(session),
        transcription_repository=SqlAlchemyTranscriptionRepository(session),
        queue_publisher=queue_publisher,
        entitlement_service=build_entitlement_service(session),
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


@lru_cache(maxsize=1)
def get_telegram_auth_adapter() -> TelegramAuthAdapter:
    """Get Telegram authentication adapter instance.

    Returns:
        Singleton TelegramAuthAdapter instance
    """
    settings = get_settings()
    return TelegramAuthAdapter(
        bot_token=settings.telegram_bot_token,
        max_init_data_age=settings.miniapp_init_data_max_age_sec,
    )


def get_auth_service(
    adapter: BaleAuthAdapter = Depends(get_bale_auth_adapter),
    telegram_adapter: TelegramAuthAdapter = Depends(get_telegram_auth_adapter),
) -> AuthService:
    """Get authentication service instance.

    Args:
        adapter: Bale auth adapter (default provider, preserving legacy behavior)
        telegram_adapter: Telegram auth adapter selectable via
            ``exchange_credentials_for_token(..., provider_name="telegram")``

    Returns:
        AuthService instance
    """
    settings = get_settings()
    return AuthService(
        adapter=adapter,
        jwt_secret=settings.jwt_secret,
        jwt_expiration_hours=settings.jwt_expiration_hours,
        adapters={
            adapter.get_provider_name(): adapter,
            telegram_adapter.get_provider_name(): telegram_adapter,
        },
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


def get_transcription_repository(
    session: AsyncSession = Depends(get_db_session),
) -> SqlAlchemyTranscriptionRepository:
    """Read-only repository handle used by ownership guards.

    Kept separate from :func:`get_transcription_service` so authorization
    checks can resolve resource owners without constructing the full service
    (and its billing/queue collaborators).
    """
    return SqlAlchemyTranscriptionRepository(session)


async def require_transcription_owner(
    transcription_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    repository: Annotated[
        SqlAlchemyTranscriptionRepository, Depends(get_transcription_repository)
    ],
) -> str:
    """Authorize the caller as the owner of ``transcription_id``.

    Returns the authenticated ``user_id`` on success. Responds with 404 for
    both missing rows and rows owned by another user so resource existence is
    never disclosed across accounts (IDOR hardening).
    """
    entity = await repository.get_by_id(transcription_id)
    if entity is None or entity.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="transcription not found",
        )
    return user_id


async def require_upload_owner(
    upload_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    repository: Annotated[
        SqlAlchemyTranscriptionRepository, Depends(get_transcription_repository)
    ],
) -> str:
    """Authorize the caller as the owner of ``upload_id``.

    Returns the authenticated ``user_id`` on success. Responds with 404 for
    both missing sessions and sessions owned by another user (IDOR hardening).
    """
    upload_session = await repository.get_upload_session(upload_id=upload_id)
    if upload_session is None or upload_session.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="upload session not found",
        )
    return user_id
