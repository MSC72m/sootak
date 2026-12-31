"""Integration tests for admin usage-cost + FX endpoints (real Postgres)."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.api.dependencies import get_db_session, get_settings
from sootak.app.api.main import app
from sootak.modules.billing.infrastructure.models import UsageCostRecordModel


pytestmark = pytest.mark.integration

ADMIN_SECRET = "test-internal-admin-secret-value"
HEADERS = {"X-Internal-Admin-Token": ADMIN_SECRET}


@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    eng = create_async_engine(migrated_postgres_dsn, pool_size=10, max_overflow=10)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def client(session_maker):
    async def _override_db():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_settings] = lambda: SimpleNamespace(
        internal_admin_secret=ADMIN_SECRET
    )
    app.dependency_overrides[get_db_session] = _override_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_usage_cost_list_and_aggregate(client: AsyncClient, session_maker) -> None:
    async with session_maker() as session:
        session.add(
            UsageCostRecordModel(
                id="ucr_admin_1",
                idempotency_key="cost:admin-test-1",
                user_id="bale:admin-user",
                feature_type="transcription",
                provider="fake",
                model="fake",
                audio_duration_sec=Decimal(60),
                input_tokens=100,
                output_tokens=50,
                cost_toman=Decimal("1234.50"),
                credits_charged=30,
            )
        )
        await session.commit()

    listed = await client.get(
        "/v1/internal/admin/usage-cost",
        params={"user_id": "bale:admin-user"},
        headers=HEADERS,
    )
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total_count"] == 1
    assert body["items"][0]["feature_type"] == "transcription"

    agg = await client.get("/v1/internal/admin/usage-cost/aggregate", headers=HEADERS)
    assert agg.status_code == 200, agg.text
    rows = agg.json()["items"]
    row = next(r for r in rows if r["feature_type"] == "transcription")
    assert row["record_count"] >= 1
    assert row["total_credits_charged"] >= 30


@pytest.mark.asyncio
async def test_fx_rates_upsert_and_list(client: AsyncClient) -> None:
    put = await client.put(
        "/v1/internal/admin/fx-rates",
        json={"currency_code": "USD", "rate_to_irr": 950000, "source": "manual"},
        headers=HEADERS,
    )
    assert put.status_code == 200, put.text
    assert put.json()["currency_code"] == "USD"

    listed = await client.get("/v1/internal/admin/fx-rates", headers=HEADERS)
    assert listed.status_code == 200, listed.text
    codes = {item["currency_code"] for item in listed.json()["items"]}
    assert "USD" in codes
