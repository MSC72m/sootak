"""Admin endpoint success-path tests (authenticated with the admin secret).

Uses dependency overrides for the ASR-limit provider and metrics store;
no database required.
"""

from __future__ import annotations

from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

from sootak.app.api.dependencies import (
    get_asr_limit_provider,
    get_db_metrics_store,
    get_settings,
)
from sootak.app.api.main import app


pytestmark = pytest.mark.integration

ADMIN_SECRET = "test-internal-admin-secret-value"
HEADERS = {"X-Internal-Admin-Token": ADMIN_SECRET}


class _FakeLimitProvider:
    def __init__(self) -> None:
        self.store: dict[str, SimpleNamespace] = {}

    async def upsert_limits(self, *, provider: str, **kwargs: object) -> None:
        self.store[provider] = SimpleNamespace(provider=provider, **kwargs)

    async def get_effective_limits(self, *, provider: str) -> SimpleNamespace:
        return self.store.get(
            provider,
            SimpleNamespace(
                provider=provider,
                requests_per_minute=500,
                tokens_per_minute=500000,
                burst_requests=20,
                is_enabled=True,
            ),
        )

    async def delete_limits(self, *, provider: str) -> None:
        self.store.pop(provider, None)


class _FakeMetricsStore:
    async def list_recent(
        self, *, metric_name: str | None = None, limit: int = 200
    ) -> list[dict[str, object]]:
        del metric_name, limit
        return [
            {
                "metric_name": "queue_lag_ms",
                "bucket_start": "2026-01-01T00:00:00Z",
                "tags": {"queue": "q.transcription.prepare"},
                "sample_count": 3,
                "sum_value": 30.0,
                "avg_value": 10.0,
                "min_value": 5.0,
                "max_value": 15.0,
            }
        ]


@pytest_asyncio.fixture
async def admin_client():
    settings = SimpleNamespace(internal_admin_secret=ADMIN_SECRET)
    provider = _FakeLimitProvider()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_asr_limit_provider] = lambda: provider
    app.dependency_overrides[get_db_metrics_store] = lambda: _FakeMetricsStore()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, provider
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_asr_limits_upsert_get_delete(admin_client) -> None:
    client, provider = admin_client
    put = await client.put(
        "/v1/internal/admin/asr-limits",
        json={
            "provider": "openai_whisper",
            "requests_per_minute": 111,
            "tokens_per_minute": 22222,
            "burst_requests": 7,
            "is_enabled": True,
        },
        headers=HEADERS,
    )
    assert put.status_code == 200, put.text
    assert put.json()["requests_per_minute"] == 111

    get = await client.get("/v1/internal/admin/asr-limits/openai_whisper", headers=HEADERS)
    assert get.status_code == 200, get.text
    assert get.json()["tokens_per_minute"] == 22222

    delete = await client.delete("/v1/internal/admin/asr-limits/openai_whisper", headers=HEADERS)
    assert delete.status_code == 200, delete.text
    assert delete.json()["deleted"] is True
    assert provider.store == {}


@pytest.mark.asyncio
async def test_metrics_list_success(admin_client) -> None:
    client, _provider = admin_client
    resp = await client.get("/v1/internal/admin/metrics", headers=HEADERS)
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["metric_name"] == "queue_lag_ms"
    assert items[0]["sample_count"] == 3
    assert items[0]["avg_value"] == 10.0


@pytest.mark.asyncio
async def test_admin_endpoints_require_token(admin_client) -> None:
    client, _provider = admin_client
    resp = await client.get("/v1/internal/admin/asr-limits/openai_whisper")
    assert resp.status_code == 401
