"""Repository for authentication token operations.

This module provides data access layer for authentication tokens,
handling storage, retrieval, and cleanup operations.
"""

import logging
from datetime import datetime, UTC

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.ids import new_id
from sootak.modules.billing.infrastructure.models import AuthTokenModel

logger = logging.getLogger(__name__)


class AuthRepository:
    """Repository for authentication token operations.
    
    Handles token storage, validation, and cleanup with proper
    expiration checking and hash-based lookups.
    """
    
    def __init__(self, session: AsyncSession):
        """Initialize repository with database session.
        
        Args:
            session: SQLAlchemy async session
        """
        self._session = session
    
    async def store_token(
        self, user_id: str, token_hash: str, expires_at: datetime
    ) -> str:
        """Store authentication token hash.
        
        Args:
            user_id: User ID associated with token
            token_hash: SHA256 hash of the token
            expires_at: Token expiration timestamp
        
        Returns:
            Token ID
        """
        token_id = new_id("tok")
        row = AuthTokenModel(
            id=token_id,
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        self._session.add(row)
        await self._session.flush()
        logger.info(f"Token stored: token_id={token_id}, user_id={user_id}")
        return token_id
    
    async def token_exists(self, token_hash: str) -> bool:
        """Check if token exists and is not expired.
        
        Args:
            token_hash: SHA256 hash of the token
        
        Returns:
            True if token exists and is not expired, False otherwise
        """
        stmt = select(AuthTokenModel).where(
            AuthTokenModel.token_hash == token_hash,
            AuthTokenModel.expires_at > datetime.now(UTC),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none() is not None
    
    async def get_user_id_by_token(self, token_hash: str) -> str | None:
        """Get user ID by token hash.
        
        Args:
            token_hash: SHA256 hash of the token
        
        Returns:
            User ID if token exists and is not expired, None otherwise
        """
        stmt = select(AuthTokenModel).where(
            AuthTokenModel.token_hash == token_hash,
            AuthTokenModel.expires_at > datetime.now(UTC),
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            return None
        return row.user_id
    
    async def revoke_token(self, token_hash: str) -> None:
        """Revoke (delete) a token.
        
        Args:
            token_hash: SHA256 hash of the token
        """
        stmt = delete(AuthTokenModel).where(AuthTokenModel.token_hash == token_hash)
        result = await self._session.execute(stmt)
        await self._session.flush()
        if result.rowcount and result.rowcount > 0:
            logger.info(f"Token revoked: token_hash={token_hash[:16]}...")
    
    async def cleanup_expired_tokens(self) -> int:
        """Delete expired tokens.
        
        Returns:
            Count of deleted tokens
        """
        stmt = delete(AuthTokenModel).where(
            AuthTokenModel.expires_at <= datetime.now(UTC)
        )
        result = await self._session.execute(stmt)
        await self._session.flush()
        count = result.rowcount or 0
        if count > 0:
            logger.info(f"Cleaned up {count} expired tokens")
        return count
