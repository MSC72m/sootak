"""API request/response schemas for authentication.

This module defines Pydantic models for authentication API endpoints,
following the project's pattern of using Pydantic at trust boundaries.
"""

from pydantic import BaseModel, Field


class AuthExchangeRequest(BaseModel):
    """Request to exchange InitData for session token.

    Attributes:
        init_data: Platform-specific initialization data string
        platform: Optional provider selector ("bale" default / "telegram")
    """

    init_data: str = Field(
        ...,
        description="Platform-specific initialization data (e.g., Bale InitData)",
        min_length=1,
    )
    platform: str | None = Field(
        None,
        description="Auth provider: 'telegram' for Telegram, defaults to Bale",
    )


class AuthExchangeResponse(BaseModel):
    """Response containing session token and user info.

    Attributes:
        token: JWT session token
        user_id: Internal user ID
        bale_user_id: Bale user ID (provider-specific)
        username: User's username (optional)
        first_name: User's first name (optional)
        last_name: User's last name (optional)
    """

    token: str = Field(..., description="JWT session token")
    user_id: str = Field(..., description="Internal user ID")
    bale_user_id: str = Field(..., description="Bale user ID (kept for backward compat)")
    provider: str = Field("bale", description="Auth provider name")
    provider_user_id: str = Field("", description="Provider-specific user ID")
    username: str | None = Field(None, description="User's username")
    first_name: str | None = Field(None, description="User's first name")
    last_name: str | None = Field(None, description="User's last name")


class TokenValidationRequest(BaseModel):
    """Request to validate a session token.

    Attributes:
        token: JWT session token to validate
    """

    token: str = Field(..., description="JWT session token", min_length=1)


class TokenValidationResponse(BaseModel):
    """Response for token validation.

    Attributes:
        valid: Whether the token is valid
        user_id: User ID if token is valid (optional)
        provider: Provider name if token is valid (optional)
    """

    valid: bool = Field(..., description="Whether the token is valid")
    user_id: str | None = Field(None, description="User ID if valid")
    provider: str | None = Field(None, description="Provider name if valid")


class TokenRevokeRequest(BaseModel):
    """Request to revoke a session token.

    Attributes:
        token: JWT session token to revoke
    """

    token: str = Field(..., description="JWT session token", min_length=1)


class TokenRevokeResponse(BaseModel):
    """Response for token revocation.

    Attributes:
        success: Whether the revocation was successful
        message: Success or error message
    """

    success: bool = Field(..., description="Whether revocation was successful")
    message: str = Field(..., description="Success or error message")
