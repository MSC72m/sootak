"""Unit tests for individual readiness dependency checks + probe composition."""

from __future__ import annotations

from contextlib import asynccontextmanager

import pytest

from sootak.app.api import readiness as readiness_module
from sootak.app.api.readiness import (
    ReadinessProbe,
    build_default_probe,
    check_postgres,
    check_rabbitmq,
    check_redis,
    check_s3,
)


pytestmark = pytest.mark.integration


class _FakeConnection:
    async def execute(self, _stmt: object) -> None:
        return None


class _FakeEngine:
    @asynccontextmanager
    async def connect(self):
        yield _FakeConnection()


class _FakeRedisClient:
    def __init__(self) -> None:
        self.closed = False
        self.pinged = False

    async def ping(self) -> bool:
        self.pinged = True
        return True

    async def aclose(self) -> None:
        self.closed = True


class _FakeS3Client:
    def __init__(self, fail_with: Exception | None = None) -> None:
        self._fail = fail_with

    async def head_bucket(self, *, Bucket: str) -> None:
        del Bucket
        if self._fail is not None:
            raise self._fail


class _FakeStorage:
    def __init__(self, client: _FakeS3Client) -> None:
        self._client = client

    @asynccontextmanager
    async def _client_cm(self):
        yield self._client


@pytest.mark.asyncio
async def test_check_postgres_ok() -> None:
    status = await check_postgres(_FakeEngine())  # type: ignore[arg-type]
    assert status.healthy is True
    assert status.name == "postgres"


@pytest.mark.asyncio
async def test_check_rabbitmq_ok_and_close(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = []

    class _Conn:
        async def close(self) -> None:
            closed.append(True)

    async def _fake_connect(url: str, **kwargs: object) -> _Conn:
        del url, kwargs
        return _Conn()

    import aio_pika

    monkeypatch.setattr(aio_pika, "connect", _fake_connect)
    status = await check_rabbitmq("amqp://fake")
    assert status.healthy is True
    assert closed == [True]


@pytest.mark.asyncio
async def test_check_redis_ok_and_close(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeRedisClient()
    import redis.asyncio as redis_asyncio

    monkeypatch.setattr(redis_asyncio, "from_url", lambda url, **kw: fake)
    status = await check_redis("redis://fake")
    assert status.healthy is True
    assert fake.pinged is True
    assert fake.closed is True


@pytest.mark.asyncio
async def test_check_s3_ok_and_client_error_is_reachable() -> None:
    ok = await check_s3(_FakeStorage(_FakeS3Client()), bucket="b")
    assert ok.healthy is True

    from botocore.exceptions import ClientError

    err = ClientError({"Error": {"Code": "404", "Message": "nope"}}, "HeadBucket")
    status = await check_s3(_FakeStorage(_FakeS3Client(fail_with=err)), bucket="b")
    assert status.healthy is True
    assert "404" in (status.detail or "")


@pytest.mark.asyncio
async def test_probe_aggregates_unhealthy_dependency() -> None:
    async def _bad():
        from sootak.app.api.readiness import DependencyStatus

        return DependencyStatus("x", healthy=False)

    async def _ok():
        from sootak.app.api.readiness import DependencyStatus

        return DependencyStatus("y", healthy=True)

    probe = ReadinessProbe({"x": _bad, "y": _ok})
    report = await probe.run()
    assert report.healthy is False
    assert {d.name: d.healthy for d in report.dependencies} == {"x": False, "y": True}


def test_build_default_probe_includes_all_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    from sootak.common.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "redis_enabled", False)
    probe = build_default_probe()
    assert set(probe._checks) >= {
        "postgres",
        "rabbitmq",
        "s3",
        "ffmpeg",
        "silero_vad",
        "asr_primary",
        "whisper_cpp",
        "redis",
    }


@pytest.mark.asyncio
async def test_lifespan_runs_startup_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    import sootak.app.api.main as main_module

    calls: list[str] = []

    async def _fake_init_database(engine: object) -> None:
        del engine
        calls.append("db")

    monkeypatch.setattr(main_module, "IS_TEST_MODE", True)
    monkeypatch.setattr(main_module, "init_database", _fake_init_database)
    monkeypatch.setattr(main_module, "validate_critical_config", lambda s: calls.append("validate"))
    monkeypatch.setattr(
        main_module, "validate_asr_runtime_dependencies", lambda s: calls.append("asr")
    )
    async with main_module.lifespan(main_module.app):
        pass
    assert calls == ["validate", "asr", "db"]
    assert readiness_module is not None
