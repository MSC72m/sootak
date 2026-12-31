import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Header, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.dependencies import get_auth_service, get_db_session
from sootak.common.config import Settings, get_settings
from sootak.modules.auth.application.auth_service import AuthService


router = APIRouter(prefix="/internal/auth", tags=["internal-auth"])


class IssueBaleTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bale_user_id: str


class IssueBaleTokenResponse(BaseModel):
    user_id: str
    token: str


class IssueTelegramTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    telegram_user_id: str


class IssueTelegramTokenResponse(BaseModel):
    user_id: str
    token: str


def _verify_internal_token(provided: str | None, expected: str | None) -> bool:
    """Verify the internal shared secret in constant time, failing closed.

    Security properties (Task 25 / audit P0):
    - When no secret is configured (``expected`` is empty or whitespace-only),
      the endpoint authenticates no one. This prevents an unset
      ``BALE_BOT_TOKEN`` (default ``""``) from turning an empty header into a
      successful match.
    - When the provided header is missing or empty, the request is rejected.
    - The comparison uses :func:`hmac.compare_digest` to avoid leaking the
      secret through timing side channels.
    """
    expected_secret = (expected or "").strip()
    provided_secret = provided or ""
    if not expected_secret or not provided_secret:
        return False
    return hmac.compare_digest(
        provided_secret.encode("utf-8"),
        expected_secret.encode("utf-8"),
    )


@router.post("/bale-token", response_model=IssueBaleTokenResponse)
async def issue_bale_token(
    request: IssueBaleTokenRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
    internal_token: Annotated[str | None, Header(alias="X-Internal-Bale-Token")] = None,
) -> IssueBaleTokenResponse:
    if not _verify_internal_token(internal_token, settings.bale_bot_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid internal token",
        )
    user_id, token = await auth_service.issue_token_for_user(
        provider_user_id=request.bale_user_id,
        provider_name="bale",
        session=session,
    )
    return IssueBaleTokenResponse(user_id=user_id, token=token)


@router.post("/telegram-token", response_model=IssueTelegramTokenResponse)
async def issue_telegram_token(
    request: IssueTelegramTokenRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
    internal_token: Annotated[str | None, Header(alias="X-Internal-Telegram-Token")] = None,
) -> IssueTelegramTokenResponse:
    # Dedicated internal secret when configured, else fall back to the bot
    # token (mirrors Bale, where the bot token is the shared secret).
    # ``_verify_internal_token`` is constant-time and fail-closed.
    expected_secret = settings.telegram_internal_secret or settings.telegram_bot_token
    if not _verify_internal_token(internal_token, expected_secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid internal token",
        )
    user_id, token = await auth_service.issue_token_for_user(
        provider_user_id=request.telegram_user_id,
        provider_name="telegram",
        session=session,
    )
    return IssueTelegramTokenResponse(user_id=user_id, token=token)
