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
from sootak.platform.db.base import Base
import sootak.modules.transcription.infrastructure.models  # noqa: F401 — register tables on Base.metadata
import sootak.modules.billing.infrastructure.models  # noqa: F401
import sootak.modules.intelligence.infrastructure.models  # noqa: F401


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
async def test_engine():
    """Create a test database engine.

    This fixture creates a database engine for the test session,
    creates all tables, and drops them after tests complete.
    """
    engine = create_async_engine(
        TEST_DATABASE_URL,
        echo=False,
        pool_pre_ping=False,
        pool_size=5,
        max_overflow=10,
    )

    # Create all tables
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    # Drop all tables after tests
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(test_engine) -> AsyncGenerator[AsyncSession, None]:
    """Create a database session for a test.

    This fixture creates a new database session for each test,
    wrapped in a transaction that is rolled back after the test completes.
    This ensures test isolation without affecting the database.
    """
    # Create a new connection for this test
    async with test_engine.connect() as connection:
        # Begin a transaction
        transaction = await connection.begin()

        # Create a session bound to the connection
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
            # Rollback the transaction to undo all changes
            await transaction.rollback()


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

