"""Security tests for the internal admin auth gate.

Covers ``/v1/internal/admin/*`` (``X-Internal-Admin-Token``):
- no header -> 401
- wrong token -> 401
- correct token -> passes the gate (200 against a fake metrics store)
- unset ``INTERNAL_ADMIN_SECRET`` -> fail closed (401 even with a header)

Follows the httpx ASGITransport + dependency-override style used in
``tests/security/test_api_security.py``; only the metrics store (an un-owned
boundary for this gate) is substituted with a lightweight fake.
"""

from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

from sootak.app.api.dependencies import get_db_metrics_store
from sootak.app.api.main import app
from sootak.common.config import get_settings


pytestmark = pytest.mark.security

ADMIN_SECRET = "test-internal-admin-secret-value"
ADMIN_HEADER = "X-Internal-Admin-Token"
METRICS_PATH = "/v1/internal/admin/metrics"


class _FakeMetricsStore:
    async def list_recent(
        self, *, metric_name: str | None = None, limit: int = 200
    ) -> list[dict[str, object]]:
        return []


@pytest_asyncio.fixture
async def admin_client():
    """ASGI client with a configurable admin secret + fake metrics store."""
    settings = SimpleNamespace(internal_admin_secret=ADMIN_SECRET)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db_metrics_store] = lambda: _FakeMetricsStore()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, settings
    finally:
        app.dependency_overrides.clear()


async def test_missing_admin_token_rejected(admin_client) -> None:
    client, _settings = admin_client
    response = await client.get(METRICS_PATH)
    assert response.status_code == 401


async def test_empty_admin_token_rejected(admin_client) -> None:
    client, _settings = admin_client
    response = await client.get(METRICS_PATH, headers={ADMIN_HEADER: ""})
    assert response.status_code == 401


async def test_wrong_admin_token_rejected(admin_client) -> None:
    client, _settings = admin_client
    response = await client.get(METRICS_PATH, headers={ADMIN_HEADER: "not-the-secret"})
    assert response.status_code == 401


async def test_correct_admin_token_passes_gate(admin_client) -> None:
    client, _settings = admin_client
    response = await client.get(METRICS_PATH, headers={ADMIN_HEADER: ADMIN_SECRET})
    assert response.status_code == 200
    assert response.json() == {"items": []}


async def test_unset_admin_secret_fails_closed(admin_client) -> None:
    client, settings = admin_client
    settings.internal_admin_secret = ""
    # Even a well-formed header must not authenticate when no secret is set.
    response = await client.get(METRICS_PATH, headers={ADMIN_HEADER: "anything"})
    assert response.status_code == 401
    response = await client.get(METRICS_PATH, headers={ADMIN_HEADER: ""})
    assert response.status_code == 401


async def test_admin_gate_applies_to_other_admin_routes(admin_client) -> None:
    """The gate is router-level, so every /internal/admin/* route requires it.

    Unauthenticated calls must 401 before any handler/DB dependency runs.
    """
    client, _settings = admin_client
    for method, path in (
        ("GET", "/v1/internal/admin/fx-rates"),
        ("PUT", "/v1/internal/admin/fx-rates"),
        ("PUT", "/v1/internal/admin/asr-limits"),
        ("GET", "/v1/internal/admin/usage-cost"),
    ):
        response = await client.request(method, path)
        assert response.status_code == 401, f"{method} {path}: {response.status_code}"
