"""Mini app authentication endpoints.

This module provides authentication endpoints for the mini app,
using the centralized auth service with adapter pattern.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.dependencies import (
    get_auth_service,
    get_current_auth_payload,
    get_current_bearer_token,
    get_db_session,
)
from sootak.modules.auth.application.auth_service import AuthService
from sootak.modules.auth.presentation.schemas import (
    AuthExchangeRequest,
    AuthExchangeResponse,
    TokenRevokeResponse,
    TokenValidationResponse,
)


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/miniapp/auth", tags=["miniapp-auth"])


@router.post("/exchange", response_model=AuthExchangeResponse)
async def exchange_init_data(
    request: AuthExchangeRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthExchangeResponse:
    """Exchange Bale InitData for session token.

    This endpoint validates the InitData signature and creates a session token
    for the mini app to use for subsequent API calls.

    Args:
        request: InitData exchange request
        session: Database session
        auth_service: Authentication service

    Returns:
        Session token and user information

    Raises:
        400: Invalid InitData format
        401: InitData signature verification failed
        403: InitData expired
    """
    # Exchange credentials for token, dispatched by platform (default: Bale).
    platform = (request.platform or "bale").strip().lower()
    if platform not in {"bale", "telegram"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "unsupported_platform",
                "message": f"Unsupported platform: {request.platform}",
                "message_fa": "پلتفرم پشتیبانی نمی‌شود",
            },
        )
    result = await auth_service.exchange_credentials_for_token(
        credentials=request.init_data,
        session=session,
        provider_name=platform,
    )

    if not result.success:
        # Determine specific error based on message
        error_message = result.error_message or "Authentication failed"

        if "expired" in error_message.lower():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "init_data_expired",
                    "message": error_message,
                    "message_fa": "زمان احراز هویت منقضی شده است",
                },
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error": "invalid_init_data",
                "message": error_message,
                "message_fa": "احراز هویت ناموفق بود",
            },
        )

    # Extract user data
    user_data = result.user_data or {}
    token = user_data.get("token")
    user_id = user_data.get("user_id")

    if not token or not user_id:
        logger.error("Token exchange succeeded but token or user_id missing")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "internal_error",
                "message": "Token generation failed",
                "message_fa": "خطای داخلی سرور",
            },
        )

    logger.info(
        f"InitData exchanged successfully: user_id={user_id}, "
        f"provider_user_id={result.provider_user_id}"
    )

    # WebApp-only users never pressed bot /start (the historical welcome-grant
    # trigger), so grant welcome credits here too. Idempotent via the
    # deterministic ``welcome:{user_id}`` ledger key; best-effort so a billing
    # hiccup never blocks authentication.
    try:
        from sootak.platform.container.billing_adapters import build_billing_service

        await build_billing_service(session).grant_welcome_credits(user_id)
    except Exception as exc:
        logger.warning(f"welcome credit grant skipped for user_id={user_id}: {exc}")

    return AuthExchangeResponse(
        token=token,
        user_id=user_id,
        bale_user_id=result.provider_user_id or "",
        provider=user_data.get("provider") or platform,
        provider_user_id=result.provider_user_id or "",
        username=user_data.get("username"),
        first_name=user_data.get("first_name"),
        last_name=user_data.get("last_name"),
    )


@router.post("/validate", response_model=TokenValidationResponse)
async def validate_token(
    payload: Annotated[dict, Depends(get_current_auth_payload)],
) -> TokenValidationResponse:
    """Validate the bearer session token."""

    return TokenValidationResponse(
        valid=True,
        user_id=payload.get("user_id"),
        provider=payload.get("provider_name"),
    )


@router.post("/revoke", response_model=TokenRevokeResponse)
async def revoke_token(
    token: Annotated[str, Depends(get_current_bearer_token)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> TokenRevokeResponse:
    """Revoke the bearer session token."""
    try:
        await auth_service.revoke_token(token, session)
    except Exception as exc:
        # D3: previously this returned HTTP 200 with ``success: false`` so clients
        # could not distinguish success from failure by status code. Surface a
        # proper 5xx through the app's error envelope instead (the details of the
        # underlying error are logged, not leaked to the caller).
        logger.error(f"Token revocation failed: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="token revocation failed",
        ) from exc

    return TokenRevokeResponse(
        success=True,
        message="Token revoked successfully",
    )
