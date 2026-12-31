"""Centralized authentication service.

This module provides the core authentication service that coordinates
authentication operations using provider-specific adapters.
"""

from datetime import UTC, datetime, timedelta
import hashlib
import logging
import secrets
from typing import Any

import jwt
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.auth.domain.ports import (
    AuthAdapterPort,
    CredentialValidationRequest,
    TokenExchangeResult,
)
from sootak.modules.auth.infrastructure.repositories import AuthRepository
from sootak.modules.transcription.infrastructure.models import UserModel


logger = logging.getLogger(__name__)


class AuthService:
    """Centralized authentication service.

    Coordinates authentication operations using provider-specific adapters,
    manages JWT token generation and validation, and integrates with user management.
    """

    def __init__(
        self,
        adapter: AuthAdapterPort,
        jwt_secret: str,
        jwt_expiration_hours: int,
        *,
        adapters: dict[str, AuthAdapterPort] | None = None,
    ):
        """Initialize auth service.

        Args:
            adapter: Default authentication adapter (Bale when unset per-call)
            jwt_secret: Secret key for JWT signing
            jwt_expiration_hours: JWT token expiration in hours
            adapters: Optional provider-name -> adapter map used when
                ``exchange_credentials_for_token(..., provider_name=...)``
                selects a non-default provider (e.g. ``"telegram"``).
        """
        self._adapter = adapter
        self._adapters = dict(adapters or {})
        self._jwt_secret = jwt_secret
        self._jwt_expiration_hours = jwt_expiration_hours

    def _select_adapter(self, provider_name: str | None) -> AuthAdapterPort | None:
        if provider_name is None:
            return self._adapter
        selected = self._adapters.get(provider_name)
        if selected is not None:
            return selected
        if provider_name == self._adapter.get_provider_name():
            return self._adapter
        return None

    async def exchange_credentials_for_token(
        self,
        credentials: str,
        session: AsyncSession,
        *,
        provider_name: str | None = None,
    ) -> TokenExchangeResult:
        """Exchange platform credentials for session token.

        Process:
        1. Validate credentials using adapter
        2. Get or create user record
        3. Generate JWT session token
        4. Store token hash in repository
        5. Return token and user info

        Args:
            credentials: Platform-specific credential string
            session: Database session

        Returns:
            Token exchange result with token and user info
        """
        # Validate credentials using the provider-selected adapter. The
        # default (provider_name=None) preserves the legacy Bale behavior.
        adapter = self._select_adapter(provider_name)
        if adapter is None:
            logger.warning(f"Unknown auth provider requested: {provider_name}")
            return TokenExchangeResult(
                success=False,
                provider_user_id=None,
                user_data=None,
                error_message="Unknown auth provider",
            )
        resolved_provider = adapter.get_provider_name()

        validation_request = CredentialValidationRequest(credentials=credentials)
        validation_result = await adapter.validate_credentials(validation_request)

        if not validation_result.valid:
            logger.warning(
                f"Credential validation failed: {validation_result.error_message}"
            )
            return TokenExchangeResult(
                success=False,
                provider_user_id=None,
                user_data=None,
                error_message=validation_result.error_message or "Invalid credentials",
            )

        provider_user_id = validation_result.provider_user_id
        user_data = validation_result.user_data or {}

        if not provider_user_id:
            logger.error("Validation succeeded but provider_user_id is None")
            return TokenExchangeResult(
                success=False,
                provider_user_id=None,
                user_data=None,
                error_message="Provider user ID not found",
            )

        # Get or create user
        user_id = await self._get_or_create_user(
            provider_user_id, user_data, session, provider_name=resolved_provider
        )

        # Generate JWT token
        provider_name = resolved_provider
        token = self._generate_jwt(user_id, provider_user_id, provider_name)

        # Store token hash
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        expires_at = datetime.now(UTC) + timedelta(hours=self._jwt_expiration_hours)

        auth_repo = AuthRepository(session)
        await auth_repo.store_token(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )

        await session.commit()

        logger.info(
            f"Token exchange successful: user_id={user_id}, "
            f"provider={provider_name}"
        )

        # Return token in user_data for compatibility
        result_user_data = {
            **user_data,
            "token": token,
            "user_id": user_id,
            "provider": provider_name,
            "provider_user_id": provider_user_id,
        }

        return TokenExchangeResult(
            success=True,
            provider_user_id=provider_user_id,
            user_data=result_user_data,
            error_message=None,
        )

    async def validate_token(
        self, token: str, session: AsyncSession
    ) -> dict[str, Any] | None:
        """Validate JWT session token.

        Process:
        1. Decode JWT and verify signature
        2. Check expiration
        3. Verify token hash exists in repository
        4. Return token payload

        Args:
            token: JWT token string
            session: Database session

        Returns:
            Decoded token payload if valid, None otherwise
        """
        try:
            # Decode JWT
            payload = jwt.decode(
                token,
                self._jwt_secret,
                algorithms=["HS256"],
            )

            # Check if token is revoked
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            auth_repo = AuthRepository(session)

            if not await auth_repo.token_exists(token_hash):
                logger.warning("Token revoked or expired")
                return None

            return payload

        except jwt.ExpiredSignatureError:
            logger.warning("Token expired")
            return None
        except jwt.InvalidTokenError as exc:
            logger.warning(f"Invalid token: {exc}")
            return None

    async def issue_token_for_user(
        self,
        *,
        provider_user_id: str,
        provider_name: str,
        session: AsyncSession,
    ) -> tuple[str, str]:
        user_id = f"{provider_name}:{provider_user_id}"
        if await session.get(UserModel, user_id) is None:
            user = UserModel(
                id=user_id,
                preferred_language="fa",
                is_active=True,
            )
            session.add(user)
            await session.flush()

        token = self._generate_jwt(user_id, provider_user_id, provider_name)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        expires_at = datetime.now(UTC) + timedelta(hours=self._jwt_expiration_hours)
        auth_repo = AuthRepository(session)
        await auth_repo.store_token(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        await session.commit()
        return user_id, token

    async def revoke_token(self, token: str, session: AsyncSession) -> None:
        """Revoke a session token.

        Args:
            token: JWT token string
            session: Database session
        """
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        auth_repo = AuthRepository(session)
        await auth_repo.revoke_token(token_hash)
        await session.commit()
        logger.info(f"Token revoked: hash={token_hash[:16]}...")

    def _generate_jwt(
        self, user_id: str, provider_user_id: str, provider_name: str
    ) -> str:
        """Generate JWT token with claims.

        Args:
            user_id: Internal user ID
            provider_user_id: Provider's user ID
            provider_name: Provider name

        Returns:
            JWT token string
        """
        expires_at = datetime.now(UTC) + timedelta(hours=self._jwt_expiration_hours)

        payload = {
            "user_id": user_id,
            "provider_user_id": provider_user_id,
            "provider_name": provider_name,
            "exp": expires_at,
            "iat": datetime.now(UTC),
            "jti": secrets.token_urlsafe(16),
        }

        return jwt.encode(
            payload,
            self._jwt_secret,
            algorithm="HS256",
        )


    async def _get_or_create_user(
        self,
        provider_user_id: str,
        user_data: dict[str, Any],
        session: AsyncSession,
        *,
        provider_name: str | None = None,
    ) -> str:
        """Get or create user from provider data.

        Uses provider-prefixed user IDs (e.g., "bale:12345") for provider-specific users.

        Args:
            provider_user_id: Provider's user ID
            user_data: User data from provider
            session: Database session

        Returns:
            Internal user ID
        """
        resolved_provider = provider_name or self._adapter.get_provider_name()
        user_id = f"{resolved_provider}:{provider_user_id}"

        if user := await session.get(UserModel, user_id):
            return user.id

        # Create new user
        user = UserModel(
            id=user_id,
            preferred_language="fa",  # Default to Persian
            is_active=True,
        )
        session.add(user)
        await session.flush()

        logger.info(f"New user created: user_id={user_id}")

        return user_id
