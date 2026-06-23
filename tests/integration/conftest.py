"""Integration test configuration.

Overrides the session-scoped ``test_engine`` with a function-scoped version so
that each test gets its own event loop and connection pool.

Uses the TEST_DATABASE_URL (sootak_test) to avoid wiping production tables.
"""
import os
from collections.abc import AsyncGenerator

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.platform.db.base import Base
import sootak.modules.transcription.infrastructure.models  # noqa: F401 — register tables on Base.metadata
import sootak.modules.billing.infrastructure.models  # noqa: F401
import sootak.modules.intelligence.infrastructure.models  # noqa: F401

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/sootak_test",
)


@pytest_asyncio.fixture
async def test_engine() -> AsyncGenerator:
    engine = create_async_engine(
        TEST_DATABASE_URL,
        echo=False,
        pool_pre_ping=False,
        pool_size=5,
        max_overflow=10,
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(test_engine) -> AsyncGenerator[AsyncSession, None]:
    async with test_engine.connect() as connection:
        transaction = await connection.begin()
        async_session_maker = async_sessionmaker(
            bind=connection,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        session = async_session_maker()
        try:
            yield session
        finally:
            await session.close()
            await transaction.rollback()
