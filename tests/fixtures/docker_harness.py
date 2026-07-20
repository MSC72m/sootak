"""Real Docker-backed integration/e2e test harness.

This module provides reusable pytest fixtures that spin up **ephemeral, real**
Postgres / RabbitMQ / Redis / MinIO containers via ``testcontainers-python``,
apply the project's Alembic migrations to the ephemeral Postgres, and give
per-test isolation through transactional rollback.

Spec: ``.kiro/specs/production-readiness-billing`` — Requirement 10.1
("Integration and e2e tests SHALL run against real Docker-backed
Postgres/RabbitMQ/Redis/MinIO").

TESTING POLICY (MANDATORY — Requirement 10)
-------------------------------------------
* Integration and e2e tests MUST exercise these real Docker-backed services,
  not in-memory fakes or mocks of infrastructure.
* Tests assert *observable outcomes* (persisted rows, HTTP/handler responses,
  queued jobs, delivered notifications), never internal call counts.
* **Mock-heavy tests are DELETED as they are replaced** by behavior-focused
  tests built on this harness. Do not keep a mocked duplicate alongside a real
  one — the real test is the source of truth.
* The ONLY boundaries that may be mocked are systems we do not own: the
  Zarinpal *live* network, the Bale bot API, LLMs, the clock, and randomness.
  (A live Zarinpal-sandbox test must still exist.)

Usage
-----
Fixtures are registered as a pytest plugin from the root ``tests/conftest.py``
via ``pytest_plugins`` and are therefore available to any test without an
explicit import::

    @pytest.mark.integration
    async def test_something(harness_db_session, rabbitmq, redis, minio):
        ...

Container fixtures are session-scoped (started once per test session); the
``harness_engine`` / ``harness_db_session`` fixtures are function-scoped so
each test runs on its own event loop and rolls back its own transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
import pytest_asyncio


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    import pika
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


# Repository root: tests/fixtures/docker_harness.py -> parents[2]
_REPO_ROOT = Path(__file__).resolve().parents[2]

# Images pinned to match docker-compose.yml service versions where applicable.
_POSTGRES_IMAGE = os.getenv("TEST_POSTGRES_IMAGE", "postgres:17")
_RABBITMQ_IMAGE = os.getenv("TEST_RABBITMQ_IMAGE", "rabbitmq:3-management")
_REDIS_IMAGE = os.getenv("TEST_REDIS_IMAGE", "redis:7")
# MinIO has no docker-compose service (S3 points at an external MinIO); pin a
# known-good release for reproducible tests.
_MINIO_IMAGE = os.getenv(
    "TEST_MINIO_IMAGE", "minio/minio:RELEASE.2024-01-16T16-07-38Z"
)


# --------------------------------------------------------------------------- #
# Docker availability guard
# --------------------------------------------------------------------------- #
def _docker_is_available() -> bool:
    """Return True if a usable Docker daemon is reachable."""
    try:
        result = subprocess.run(
            ["docker", "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


@pytest.fixture(scope="session")
def docker_available() -> bool:
    """Skip the whole harness cleanly when Docker is not reachable."""
    if not _docker_is_available():
        pytest.skip("Docker is not available; skipping real-service harness tests")
    return True


# --------------------------------------------------------------------------- #
# Connection-info value objects
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class RabbitMQEndpoint:
    """Connection details for the ephemeral RabbitMQ broker."""

    host: str
    port: int
    username: str
    password: str

    @property
    def url(self) -> str:
        return f"amqp://{self.username}:{self.password}@{self.host}:{self.port}/"

    def connection_params(self) -> pika.ConnectionParameters:
        import pika

        return pika.ConnectionParameters(
            host=self.host,
            port=self.port,
            credentials=pika.PlainCredentials(self.username, self.password),
        )


@dataclass(frozen=True)
class RedisEndpoint:
    """Connection details for the ephemeral Redis server."""

    host: str
    port: int

    @property
    def url(self) -> str:
        return f"redis://{self.host}:{self.port}/0"


@dataclass(frozen=True)
class MinioEndpoint:
    """Connection details for the ephemeral MinIO (S3-compatible) server."""

    endpoint: str
    access_key: str
    secret_key: str
    secure: bool = False

    @property
    def endpoint_url(self) -> str:
        scheme = "https" if self.secure else "http"
        return f"{scheme}://{self.endpoint}"


# --------------------------------------------------------------------------- #
# Session-scoped containers
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session")
def postgres_container(docker_available):
    """Start an ephemeral Postgres container for the test session."""
    from testcontainers.postgres import PostgresContainer

    container = (
        PostgresContainer(
            image=_POSTGRES_IMAGE,
            username="postgres",
            password="postgres",
            dbname="sootak_test",
            driver="asyncpg",
        )
    )
    container.start()
    try:
        yield container
    finally:
        container.stop()


@pytest.fixture(scope="session")
def rabbitmq_container(docker_available):
    """Start an ephemeral RabbitMQ container for the test session."""
    from testcontainers.rabbitmq import RabbitMqContainer

    container = RabbitMqContainer(
        image=_RABBITMQ_IMAGE,
        username="guest",
        password="guest",
    )
    container.start()
    try:
        yield container
    finally:
        container.stop()


@pytest.fixture(scope="session")
def redis_container(docker_available):
    """Start an ephemeral Redis container for the test session."""
    from testcontainers.redis import RedisContainer

    container = RedisContainer(image=_REDIS_IMAGE)
    container.start()
    try:
        yield container
    finally:
        container.stop()


@pytest.fixture(scope="session")
def minio_container(docker_available):
    """Start an ephemeral MinIO container for the test session."""
    from testcontainers.minio import MinioContainer

    container = MinioContainer(
        image=_MINIO_IMAGE,
        access_key="minioadmin",
        secret_key="minioadmin",
    )
    container.start()
    try:
        yield container
    finally:
        container.stop()


# --------------------------------------------------------------------------- #
# Postgres DSN + Alembic migrations
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session")
def postgres_async_dsn(postgres_container) -> str:
    """SQLAlchemy asyncpg DSN for the ephemeral Postgres."""
    # PostgresContainer(driver="asyncpg") already yields a +asyncpg URL.
    return postgres_container.get_connection_url()


@pytest.fixture(scope="session")
def migrated_postgres_dsn(postgres_async_dsn: str) -> str:
    """Apply Alembic migrations to the ephemeral Postgres exactly once.

    Migrations are run in a subprocess so the project's ``alembic/env.py``
    (which reads ``POSTGRES_DSN`` via ``get_settings()``) targets the ephemeral
    database without polluting the in-process settings cache. ``upgrade heads``
    is used because the repo currently has multiple branch heads.
    """
    env = os.environ.copy()
    env["POSTGRES_DSN"] = postgres_async_dsn
    # Ensure alembic reads config/settings from the repo, not a stray .env DSN.
    env["APP_ENV"] = "test"

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "heads"],
        cwd=str(_REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "Alembic migration failed for ephemeral Postgres:\n"
            f"STDOUT:\n{result.stdout}\n\nSTDERR:\n{result.stderr}"
        )
    return postgres_async_dsn


# --------------------------------------------------------------------------- #
# Async engine + per-test transactional session
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def harness_engine(migrated_postgres_dsn: str) -> AsyncGenerator[AsyncEngine, None]:
    """Function-scoped async engine bound to the migrated ephemeral Postgres.

    Function scope keeps asyncpg connections bound to the per-test event loop
    (pytest-asyncio auto mode uses a function-scoped loop by default).
    """
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(
        migrated_postgres_dsn,
        echo=False,
        pool_pre_ping=False,
    )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def harness_db_session(
    harness_engine: AsyncEngine,
) -> AsyncGenerator[AsyncSession, None]:
    """Per-test DB session with SAVEPOINT rollback isolation.

    Each test runs on its own connection inside an outer transaction; the session
    joins it with ``join_transaction_mode="create_savepoint"`` so any
    ``session.commit()`` issued by the code under test is a SAVEPOINT release that
    is transparently restarted, and the outer ``rollback()`` unwinds everything on
    teardown — keeping the session-scoped migrated schema pristine between tests
    even when the code under test commits.
    """
    from sqlalchemy.ext.asyncio import AsyncSession

    async with harness_engine.connect() as connection:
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


# --------------------------------------------------------------------------- #
# Service endpoint fixtures (RabbitMQ / Redis / MinIO)
# --------------------------------------------------------------------------- #
@pytest.fixture
def rabbitmq(rabbitmq_container) -> RabbitMQEndpoint:
    """Connection details for the ephemeral RabbitMQ broker."""
    params = rabbitmq_container.get_connection_params()
    return RabbitMQEndpoint(
        host=params.host,
        port=int(params.port),
        username="guest",
        password="guest",
    )


@pytest.fixture
def redis(redis_container) -> RedisEndpoint:
    """Connection details for the ephemeral Redis server."""
    host = redis_container.get_container_host_ip()
    port = int(redis_container.get_exposed_port(6379))
    return RedisEndpoint(host=host, port=port)


@pytest.fixture
def minio(minio_container) -> MinioEndpoint:
    """Connection details for the ephemeral MinIO (S3-compatible) server."""
    config = minio_container.get_config()
    return MinioEndpoint(
        endpoint=config["endpoint"],
        access_key=config["access_key"],
        secret_key=config["secret_key"],
        secure=False,
    )
