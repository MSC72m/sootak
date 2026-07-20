"""Pytest configuration and shared fixtures.

This module provides pytest configuration and shared fixtures for all tests,
including database setup, async session management, and test data factories.
"""

import asyncio
from collections.abc import AsyncGenerator
import logging
import os

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.common.config import get_settings
from sootak.modules.billing.infrastructure.base import BillingBase  # billing owns its own metadata
import sootak.modules.billing.infrastructure.models
import sootak.modules.intelligence.infrastructure.models
import sootak.modules.transcription.infrastructure.models  # register tables on Base.metadata
from sootak.platform.db.base import Base


# Real Docker-backed integration/e2e harness fixtures (spec Req 10.1).
# Registered as a plugin so fixtures (postgres/rabbitmq/redis/minio containers,
# harness_engine, harness_db_session) are available without explicit imports.
pytest_plugins = ("tests.fixtures.docker_harness",)


# Configure logging for tests
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)

# Suppress noisy loggers
logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
logging.getLogger("aio_pika").setLevel(logging.WARNING)


# Test database URL - use separate database for tests
TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/sootak_test",
)


@pytest.fixture(scope="session")
def event_loop_policy():
    """Set the event loop policy for the test session."""
    return asyncio.get_event_loop_policy()


@pytest_asyncio.fixture
async def db_session(migrated_postgres_dsn: str) -> AsyncGenerator[AsyncSession, None]:
    """Per-test DB session on the real, migrated, Docker-backed Postgres.

    Replaces the legacy localhost:5432 + ``create_all`` engine (spec Req 10.1):
    all tests now share the same Alembic-migrated schema as production. Each test
    runs on its own connection inside an outer transaction; the session joins it
    with ``join_transaction_mode="create_savepoint"`` so any ``session.commit()``
    issued by the code under test is a SAVEPOINT release that is transparently
    restarted, and the outer ``rollback()`` unwinds everything on teardown —
    keeping the session-scoped migrated DB pristine between tests.
    """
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


# Mock broker for tests
class MockBroker:
    """Mock broker for testing."""

    async def startup(self) -> None:
        """Mock startup."""
        pass

    async def shutdown(self) -> None:
        """Mock shutdown."""
        pass


# Apply broker mock before importing app
import sys
from unittest.mock import MagicMock


sys.modules['sootak.platform.queue.broker'] = MagicMock(broker=MockBroker())


@pytest.fixture
def settings():
    """Get application settings for tests.

    This fixture provides access to application settings,
    with test-specific overrides.
    """
    return get_settings()


@pytest.fixture(autouse=True)
def mock_broker(monkeypatch):
    """Mock the broker for all tests."""
    from sootak.platform.queue import broker as broker_module
    monkeypatch.setattr(broker_module, "broker", MockBroker())


# Pytest configuration
def pytest_configure(config):
    """Configure pytest with custom markers."""
    config.addinivalue_line(
        "markers", "unit: mark test as a unit test"
    )
    config.addinivalue_line(
        "markers", "integration: mark test as an integration test"
    )
    config.addinivalue_line(
        "markers", "e2e: mark test as an end-to-end test"
    )
    config.addinivalue_line(
        "markers", "slow: mark test as slow running"
    )
    config.addinivalue_line(
        "markers", "security: mark test as a security test"
    )
    config.addinivalue_line(
        "markers", "billing: mark test as a billing/credit-system test"
    )
    config.addinivalue_line(
        "markers", "payment: mark test as a payment gateway test"
    )
    config.addinivalue_line(
        "markers", "concurrency: mark test as a concurrency/invariant test"
    )


# Pytest collection configuration
def pytest_collection_modifyitems(config, items):
    """Modify test collection to add markers automatically."""
    for item in items:
        # Add markers based on test path
        if "integration" in str(item.fspath):
            item.add_marker(pytest.mark.integration)
        elif "e2e" in str(item.fspath):
            item.add_marker(pytest.mark.e2e)
        elif "security" in str(item.fspath):
            item.add_marker(pytest.mark.security)
        else:
            item.add_marker(pytest.mark.unit)

