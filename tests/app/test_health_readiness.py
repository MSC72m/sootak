"""Readiness probe behavior tests (Req 11 / audit G2).

Covers the aggregate readiness logic, the HTTP contract (200 ready / 503 when a
critical dependency is down), and a *real* dependency-down check (Postgres on an
unreachable DSN) plus a real-service healthy check against the Docker harness.
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from sootak.app.api.readiness import (
    DependencyStatus,
    ReadinessProbe,
    check_postgres,
    check_rabbitmq,
)
from sootak.app.api.routers.health import get_readiness_probe, router as health_router


pytestmark = pytest.mark.integration


def _probe(**checks) -> ReadinessProbe:
    return ReadinessProbe(checks, timeout_sec=3.0)


async def _healthy(name: str) -> DependencyStatus:
    return DependencyStatus(name, healthy=True)


async def test_health_readiness_reports_ready_when_all_dependencies_pass() -> None:
    probe = _probe(
        postgres=lambda: _healthy("postgres"),
        rabbitmq=lambda: _healthy("rabbitmq"),
        s3=lambda: _healthy("s3"),
    )
    report = await probe.run()
    assert report.healthy is True
    assert report.to_dict()["status"] == "ready"


async def test_health_readiness_unhealthy_when_a_dependency_is_down() -> None:
    async def _boom() -> DependencyStatus:
        raise ConnectionError("connection refused")

    probe = _probe(
        postgres=lambda: _healthy("postgres"),
        rabbitmq=_boom,
    )
    report = await probe.run()

    assert report.healthy is False
    payload = report.to_dict()
    assert payload["status"] == "unavailable"
    rabbit = next(d for d in payload["dependencies"] if d["name"] == "rabbitmq")
    assert rabbit["status"] == "unhealthy"
    assert "ConnectionError" in rabbit["detail"]


async def test_health_readiness_noncritical_dependency_does_not_fail_aggregate() -> None:
    async def _redis_disabled() -> DependencyStatus:
        return DependencyStatus("redis", healthy=False, detail="disabled", critical=False)

    probe = _probe(
        postgres=lambda: _healthy("postgres"),
        redis=_redis_disabled,
    )
    report = await probe.run()
    assert report.healthy is True


def test_health_endpoint_returns_503_when_dependency_down() -> None:
    async def _boom() -> DependencyStatus:
        raise ConnectionError("db down")

    app = FastAPI()
    app.include_router(health_router)
    app.dependency_overrides[get_readiness_probe] = lambda: _probe(postgres=_boom)

    client = TestClient(app)

    # Readiness reflects the broken dependency.
    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json()["status"] == "unavailable"

    # Liveness is independent of dependencies.
    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}


def test_health_endpoint_returns_200_when_ready() -> None:
    app = FastAPI()
    app.include_router(health_router)
    app.dependency_overrides[get_readiness_probe] = lambda: _probe(
        postgres=lambda: _healthy("postgres"),
    )
    client = TestClient(app)
    resp = client.get("/health/ready")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ready"


async def test_check_postgres_unhealthy_on_unreachable_dsn() -> None:
    # Real check against a refused port: the probe must capture it as unhealthy
    # rather than raising.
    engine = create_async_engine(
        "postgresql+asyncpg://postgres:postgres@127.0.0.1:1/none",
        connect_args={"timeout": 2},
    )
    try:
        probe = _probe(postgres=lambda: check_postgres(engine))
        report = await probe.run()
    finally:
        await engine.dispose()

    assert report.healthy is False
    pg = report.dependencies[0]
    assert pg.name == "postgres"
    assert pg.healthy is False


async def test_health_readiness_healthy_against_real_services(
    migrated_postgres_dsn: str, rabbitmq
) -> None:
    """Real Docker harness: Postgres + RabbitMQ checks pass against live containers."""
    engine = create_async_engine(migrated_postgres_dsn)
    try:
        probe = _probe(
            postgres=lambda: check_postgres(engine),
            rabbitmq=lambda: check_rabbitmq(rabbitmq.url),
        )
        report = await probe.run()
    finally:
        await engine.dispose()

    assert report.healthy is True, report.to_dict()
    assert {d.name for d in report.dependencies} == {"postgres", "rabbitmq"}
