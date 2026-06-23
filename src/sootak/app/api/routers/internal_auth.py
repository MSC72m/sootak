from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Header, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.dependencies import get_auth_service, get_db_session
from sootak.common.config import get_settings
from sootak.modules.auth.application.auth_service import AuthService


router = APIRouter(prefix="/internal/auth", tags=["internal-auth"])


class IssueBaleTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bale_user_id: str


class IssueBaleTokenResponse(BaseModel):
    user_id: str
    token: str


@router.post("/bale-token", response_model=IssueBaleTokenResponse)
async def issue_bale_token(
    request: IssueBaleTokenRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    internal_token: Annotated[str, Header(alias="X-Internal-Bale-Token")],
) -> IssueBaleTokenResponse:
    settings = get_settings()
    if internal_token != settings.bale_bot_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid internal token")
    user_id, token = await auth_service.issue_token_for_user(
        provider_user_id=request.bale_user_id,
        provider_name="bale",
        session=session,
    )
    return IssueBaleTokenResponse(user_id=user_id, token=token)
