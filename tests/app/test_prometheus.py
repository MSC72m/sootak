"""Tests for the Prometheus registry, middleware instrumentation, and /metrics."""

from __future__ import annotations

from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

from sootak.app.api.dependencies import get_db_metrics_store, get_db_session, get_settings
from sootak.app.api.main import app
from sootak.modules.metrics.prometheus import PrometheusRegistry


def test_registry_counter_gauge_histogram_render() -> None:
    reg = PrometheusRegistry()
    counter = reg.counter("test_requests_total", "requests")
    counter.inc(method="GET", path="/x")
    counter.inc(2.0, method="GET", path="/x")
    gauge = reg.gauge("test_queue_lag", "lag")
    gauge.set(1.5, queue="q1")
    hist = reg.histogram("test_duration", "dur", buckets=[0.1, 0.5, 1.0])
    hist.observe(0.05, path="/x")
    hist.observe(0.7, path="/x")

    out = reg.render()
    assert "# TYPE test_requests_total counter" in out
    assert 'test_requests_total{method="GET",path="/x"} 3' in out
    assert 'test_queue_lag{queue="q1"} 1.5' in out
    assert 'test_duration_bucket{le="0.1",path="/x"} 1' in out
    assert 'test_duration_bucket{le="0.5",path="/x"} 1' in out
    assert 'test_duration_bucket{le="1",path="/x"} 2' in out
    assert 'test_duration_bucket{le="+Inf",path="/x"} 2' in out
    assert 'test_duration_count{path="/x"} 2' in out


def test_registry_deduplicates_families() -> None:
    reg = PrometheusRegistry()
    a = reg.counter("dup_total", "first")
    b = reg.counter("dup_total", "second")
    assert a is b


class _FakeMetricsStore:
    async def list_recent(self, *, metric_name: str | None = None, limit: int = 200) -> list[dict[str, object]]:
        del metric_name, limit
        return [
            {
                "metric_name": "queue_lag_ms",
                "bucket_start": "2026-01-01T00:00:00Z",
                "tags": {"queue": "q.transcription.prepare"},
                "sample_count": 2,
                "sum_value": 4000.0,
                "avg_value": 2000.0,
                "min_value": 1000.0,
                "max_value": 3000.0,
            }
        ]


class _FakeResult:
    def all(self) -> list[tuple[object, int]]:
        return [("completed", 3), ("processing", 1)]


class _FakeSession:
    async def execute(self, _stmt: object) -> _FakeResult:
        return _FakeResult()


@pytest_asyncio.fixture
async def metrics_client(monkeypatch: pytest.MonkeyPatch):
    settings = SimpleNamespace(prometheus_token="secret-token")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db_metrics_store] = lambda: _FakeMetricsStore()

    async def _fake_db():
        yield _FakeSession()

    app.dependency_overrides[get_db_session] = _fake_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_metrics_requires_token_when_configured(metrics_client: AsyncClient) -> None:
    denied = await metrics_client.get("/metrics")
    assert denied.status_code == 401


@pytest.mark.asyncio
async def test_metrics_endpoint_exposes_http_and_db_series(
    metrics_client: AsyncClient,
) -> None:
    # Generate an HTTP series first.
    live = await metrics_client.get("/health/live")
    assert live.status_code == 200

    resp = await metrics_client.get(
        "/metrics", headers={"X-Prometheus-Token": "secret-token"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.text
    assert "http_requests_total" in body
    assert 'path="/health/live"' in body
    assert "http_request_duration_seconds_bucket" in body
    assert "process_uptime_seconds" in body
    assert 'queue_lag_seconds{queue="q.transcription.prepare"} 2' in body
    assert 'transcription_jobs{status="completed"} 3' in body
    assert 'transcription_jobs{status="processing"} 1' in body
