"""Integration test configuration.

Integration tests run against the real, **Alembic-migrated, Docker-backed**
Postgres provided by the harness (``tests/fixtures/docker_harness.py`` —
Requirement 10.1). This replaces the legacy localhost:5432 + ``create_all``
setup so integration tests exercise the same migrated schema as production.

Isolation: each test runs on its own connection inside an outer transaction.
The session joins that transaction with ``join_transaction_mode="create_savepoint"``
so every ``session.commit()`` issued by the service code under test is a
SAVEPOINT release that is transparently restarted. Nothing the test commits
survives teardown — the outer ``rollback()`` unwinds it — keeping the
session-scoped migrated DB pristine across tests even though tests commit rows.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator


@pytest_asyncio.fixture
async def db_session(migrated_postgres_dsn: str) -> AsyncGenerator[AsyncSession, None]:
    """Per-test session on the migrated Docker Postgres with SAVEPOINT isolation."""
    engine = create_async_engine(migrated_postgres_dsn, pool_pre_ping=False)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            session = AsyncSession(
                bind=connection,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            )
            try:
                yield session
            finally:
                await session.close()
                if transaction.is_active:
                    await transaction.rollback()
    finally:
        await engine.dispose()
