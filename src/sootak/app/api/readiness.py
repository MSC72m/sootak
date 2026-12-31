"""Readiness probe for the API service (Req 11 / audit G2).

The old ``/health`` returned a constant ``{"status": "ok"}`` regardless of whether
Postgres, RabbitMQ, Redis, or S3 were actually reachable, so an orchestrator
could not tell a broken deploy from a healthy one. This module implements an
actual readiness probe that checks each critical dependency and reports an
aggregate status; the router returns HTTP 503 when any critical dependency is
down so rollouts can gate on it.

Design notes:
* Each dependency check is a small ``async`` callable returning a
  :class:`DependencyStatus`. Checks run concurrently, each with its own timeout,
  and a raised exception is captured as an unhealthy status (the probe itself
  never raises).
* The probe is dependency-injected into the router so tests can supply fakes or
  point checks at a deliberately-down endpoint (behavior over mocks).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import logging
from typing import TYPE_CHECKING, Any, cast


if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


logger = logging.getLogger(__name__)

CheckFn = Callable[[], Awaitable["DependencyStatus"]]


@dataclass(frozen=True)
class DependencyStatus:
    """Health of a single dependency."""

    name: str
    healthy: bool
    detail: str | None = None
    # A non-critical dependency (e.g. disabled Redis) never fails the aggregate.
    critical: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": "healthy" if self.healthy else "unhealthy",
            "critical": self.critical,
            "detail": self.detail,
        }


@dataclass
class ReadinessReport:
    """Aggregate readiness across all checked dependencies."""

    healthy: bool
    dependencies: list[DependencyStatus] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "ready" if self.healthy else "unavailable",
            "dependencies": [dep.to_dict() for dep in self.dependencies],
        }


class ReadinessProbe:
    """Runs a set of named dependency checks concurrently and aggregates them."""

    def __init__(self, checks: dict[str, CheckFn], *, timeout_sec: float = 5.0) -> None:
        self._checks = checks
        self._timeout_sec = timeout_sec

    async def run(self) -> ReadinessReport:
        async def _run_one(name: str, fn: CheckFn) -> DependencyStatus:
            try:
                return await asyncio.wait_for(fn(), timeout=self._timeout_sec)
            except TimeoutError:
                return DependencyStatus(name, healthy=False, detail="timeout")
            except Exception as exc:  # probe must never raise
                return DependencyStatus(
                    name, healthy=False, detail=f"{type(exc).__name__}: {exc}"
                )

        statuses = await asyncio.gather(
            *(_run_one(name, fn) for name, fn in self._checks.items())
        )
        healthy = all(s.healthy for s in statuses if s.critical)
        return ReadinessReport(healthy=healthy, dependencies=list(statuses))


# --------------------------------------------------------------------------- #
# Individual dependency checks
# --------------------------------------------------------------------------- #
async def check_postgres(engine: AsyncEngine) -> DependencyStatus:
    from sqlalchemy import text

    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
    return DependencyStatus("postgres", healthy=True)


async def check_rabbitmq(url: str, *, timeout_sec: float = 3.0) -> DependencyStatus:
    import aio_pika

    connection = await aio_pika.connect(url, timeout=timeout_sec)
    try:
        return DependencyStatus("rabbitmq", healthy=True)
    finally:
        await connection.close()


async def check_redis(url: str, *, timeout_sec: float = 3.0) -> DependencyStatus:
    import redis.asyncio as redis_asyncio

    client = redis_asyncio.from_url(url, socket_connect_timeout=timeout_sec)
    try:
        await client.ping()
        return DependencyStatus("redis", healthy=True)
    finally:
        await cast(Any, client).aclose()


async def check_s3(storage: Any, *, bucket: str) -> DependencyStatus:
    """Check S3 reachability.

    A ``ClientError`` means S3 *responded* (e.g. bucket missing / access denied),
    so the service is reachable — that is healthy for readiness purposes. Only a
    transport-level failure (``BotoCoreError``/``OSError``) is unhealthy.
    """
    from botocore.exceptions import ClientError

    try:
        async with storage._client_cm() as client:
            await client.head_bucket(Bucket=bucket)
        return DependencyStatus("s3", healthy=True)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        return DependencyStatus("s3", healthy=True, detail=f"reachable ({code})")


def build_default_probe() -> ReadinessProbe:
    """Build the production readiness probe from app settings + composition root."""
    from sootak.common.config import get_settings
    from sootak.platform.container.providers import get_storage
    from sootak.platform.db.session import engine

    settings = get_settings()

    from sootak.platform.asr.dependencies import (
        check_ffmpeg,
        check_primary_asr_configuration,
        check_silero_vad,
        check_whisper_cpp,
    )

    async def _as_readiness_status(checker: Callable[[Any], Awaitable[Any]]) -> DependencyStatus:
        status = await checker(settings)
        return DependencyStatus(
            name=status.name,
            healthy=status.healthy,
            detail=status.detail,
            critical=status.critical,
        )

    checks: dict[str, CheckFn] = {
        "postgres": lambda: check_postgres(engine),
        "rabbitmq": lambda: check_rabbitmq(settings.rabbitmq_url),
        "s3": lambda: check_s3(get_storage(), bucket=settings.s3_bucket_name),
        "ffmpeg": lambda: _as_readiness_status(check_ffmpeg),
        "silero_vad": lambda: _as_readiness_status(check_silero_vad),
        "asr_primary": lambda: _as_readiness_status(check_primary_asr_configuration),
        "whisper_cpp": lambda: _as_readiness_status(check_whisper_cpp),
    }

    if settings.redis_enabled:
        auth = f":{settings.redis_password}@" if settings.redis_password else ""
        redis_url = (
            f"redis://{auth}{settings.redis_host}:{settings.redis_port}/{settings.redis_db}"
        )
        checks["redis"] = lambda: check_redis(redis_url)
    else:
        # Redis is optional; report it explicitly as a non-critical, disabled dep
        # so the readiness payload is honest without failing the aggregate.
        async def _redis_disabled() -> DependencyStatus:
            return DependencyStatus(
                "redis", healthy=True, detail="disabled", critical=False
            )

        checks["redis"] = _redis_disabled

    return ReadinessProbe(checks)
