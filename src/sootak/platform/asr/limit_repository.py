"""DB-backed ASR provider limits (source of truth behind the Redis cache).

Failure policy: a DB error is logged and treated as "no stored limits" so
limit resolution falls back to settings defaults instead of failing ASR
admission. Writes are best-effort for the same reason (logged, not raised).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from sootak.modules.transcription.infrastructure.models import AsrProviderLimitModel
from sootak.platform.db.session import SessionFactory


if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


logger = logging.getLogger(__name__)


class AsrLimitRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession] | None = None) -> None:
        self._session_factory = session_factory or SessionFactory

    async def get_limits(self, *, provider: str) -> AsrProviderLimitModel | None:
        try:
            async with self._session_factory() as session:
                stmt = select(AsrProviderLimitModel).where(AsrProviderLimitModel.provider == provider)
                return (await session.execute(stmt)).scalar_one_or_none()
        except SQLAlchemyError:
            logger.warning("asr limit lookup failed; using defaults", exc_info=True)
            return None

    async def upsert_limits(
        self,
        *,
        provider: str,
        requests_per_minute: int,
        tokens_per_minute: int,
        burst_requests: int,
        is_enabled: bool,
    ) -> None:
        try:
            async with self._session_factory() as session:
                row = await session.get(AsrProviderLimitModel, provider)
                if row is None:
                    row = AsrProviderLimitModel(
                        provider=provider,
                        requests_per_minute=requests_per_minute,
                        tokens_per_minute=tokens_per_minute,
                        burst_requests=burst_requests,
                        is_enabled=is_enabled,
                    )
                    session.add(row)
                else:
                    row.requests_per_minute = requests_per_minute
                    row.tokens_per_minute = tokens_per_minute
                    row.burst_requests = burst_requests
                    row.is_enabled = is_enabled
                await session.commit()
        except SQLAlchemyError:
            logger.warning("asr limit upsert failed", exc_info=True)

    async def delete_limits(self, *, provider: str) -> None:
        try:
            async with self._session_factory() as session:
                await session.execute(
                    delete(AsrProviderLimitModel).where(AsrProviderLimitModel.provider == provider)
                )
                await session.commit()
        except SQLAlchemyError:
            logger.warning("asr limit delete failed", exc_info=True)
