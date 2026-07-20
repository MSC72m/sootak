"""Integration tests for the mini-app auth API (Task 21, Req 10.2).

Exercises ``/v1/miniapp/auth/*`` over the real HTTP surface (``httpx`` ASGI
transport) against a **real, migrated** Postgres provided by the Docker harness
(``tests/fixtures/docker_harness.py``). Init-data is signed with real HMAC and
the issued JWTs are validated/revoked against real ``auth_tokens`` rows — the
only thing configured for the test is the bot token the adapter trusts.

Legacy note: this file previously relied on the app's configured DSN and errored
with ``database "sootak" does not exist``; it is now migrated onto the harness.
"""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.api.dependencies import get_bale_auth_adapter, get_db_session
from sootak.app.api.main import app
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter
from tests.factories.auth_factories import create_valid_bale_init_data


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator


pytestmark = pytest.mark.integration

TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"

# Unique numeric ids per test so committed users/tokens never collide across
# tests sharing the ephemeral Postgres.
_uids = itertools.count(710000)


def _next_uid() -> int:
    return next(_uids)


@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    eng = create_async_engine(migrated_postgres_dsn, pool_size=5, max_overflow=5)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def client(
    session_maker: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_bale_auth_adapter] = lambda: BaleAuthAdapter(
        bot_token=TEST_BOT_TOKEN, max_init_data_age=3600
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


# --------------------------------------------------------------------------- #
# POST /v1/miniapp/auth/exchange
# --------------------------------------------------------------------------- #
class TestAuthExchangeEndpoint:
    async def test_exchange_with_valid_init_data(self, client: AsyncClient) -> None:
        uid = _next_uid()
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN, user_id=uid, username="testuser"
        )
        resp = await client.post(
            "/v1/miniapp/auth/exchange", json={"init_data": init_data}
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["token"]
        assert data["user_id"] == f"bale:{uid}"
        assert data["bale_user_id"] == str(uid)

    async def test_exchange_with_invalid_signature(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": "user_id=123456&auth_date=1234567890&hash=invalid_hash"},
        )
        assert resp.status_code == 401
        assert "error" in resp.json()

    async def test_exchange_with_expired_init_data(self, client: AsyncClient) -> None:
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN,
            user_id=_next_uid(),
            username="testuser",
            auth_date_offset=-7200,  # 2 hours ago (> max_init_data_age)
        )
        resp = await client.post(
            "/v1/miniapp/auth/exchange", json={"init_data": init_data}
        )
        assert resp.status_code == 403
        assert "error" in resp.json()

    async def test_exchange_with_missing_hash(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": "user_id=123456&auth_date=1234567890"},
        )
        assert resp.status_code == 401

    async def test_exchange_with_missing_user_data(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/v1/miniapp/auth/exchange",
            json={"init_data": "auth_date=1234567890&hash=somehash"},
        )
        assert resp.status_code == 401


# --------------------------------------------------------------------------- #
# POST /v1/miniapp/auth/validate
# --------------------------------------------------------------------------- #
class TestTokenValidationEndpoint:
    async def _issue_token(self, client: AsyncClient) -> str:
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN, user_id=_next_uid(), username="testuser"
        )
        resp = await client.post(
            "/v1/miniapp/auth/exchange", json={"init_data": init_data}
        )
        assert resp.status_code == 200
        return resp.json()["token"]

    async def test_validate_valid_token(self, client: AsyncClient) -> None:
        token = await self._issue_token(client)
        resp = await client.post(
            "/v1/miniapp/auth/validate",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["valid"] is True
        assert data["user_id"]

    async def test_validate_invalid_token(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/v1/miniapp/auth/validate",
            headers={"Authorization": "Bearer invalid_token_xyz"},
        )
        assert resp.status_code == 401

    async def test_validate_malformed_token(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/v1/miniapp/auth/validate",
            headers={"Authorization": "Bearer not.a.jwt"},
        )
        assert resp.status_code == 401


# --------------------------------------------------------------------------- #
# POST /v1/miniapp/auth/revoke
# --------------------------------------------------------------------------- #
class TestTokenRevokeEndpoint:
    async def test_revoke_valid_token_then_rejected(self, client: AsyncClient) -> None:
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN, user_id=_next_uid(), username="testuser"
        )
        exchange = await client.post(
            "/v1/miniapp/auth/exchange", json={"init_data": init_data}
        )
        assert exchange.status_code == 200
        token = exchange.json()["token"]

        revoke = await client.post(
            "/v1/miniapp/auth/revoke",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert revoke.status_code == 200
        assert revoke.json()["success"] is True

        # The token no longer validates once revoked.
        validate = await client.post(
            "/v1/miniapp/auth/validate",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert validate.status_code == 401

    async def test_revoke_unknown_token_is_idempotent(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/v1/miniapp/auth/revoke",
            headers={"Authorization": "Bearer invalid_token_xyz"},
        )
        # Revoke only requires a bearer *scheme*; revoking an unknown token hash
        # is a harmless idempotent no-op that still returns 200.
        assert resp.status_code == 200

    async def test_revoke_failure_returns_5xx_error_envelope(
        self, client: AsyncClient
    ) -> None:
        """D3: a genuine revocation failure must NOT masquerade as HTTP 200.

        Previously ``revoke_token`` swallowed every exception and returned
        ``200 {"success": false}``, so clients could not tell success from
        failure by status code. It now surfaces a 5xx through the app's error
        envelope (``{"error": {"code", "message", ...}, "trace_id"}``).
        """
        from sootak.app.api.dependencies import get_auth_service

        class _BrokenAuthService:
            async def revoke_token(self, token, session):
                raise RuntimeError("db is down")

        app.dependency_overrides[get_auth_service] = lambda: _BrokenAuthService()
        try:
            resp = await client.post(
                "/v1/miniapp/auth/revoke",
                headers={"Authorization": "Bearer some-real-looking-token"},
            )
        finally:
            app.dependency_overrides.pop(get_auth_service, None)

        assert resp.status_code == 500
        body = resp.json()
        # Structured error envelope, not a 200 success:false body.
        assert "success" not in body
        assert body["error"]["code"] == "INTERNAL_ERROR"
        assert "trace_id" in body
        # The underlying exception detail is not leaked to the caller.
        assert "db is down" not in resp.text


# --------------------------------------------------------------------------- #
# Error handling
# --------------------------------------------------------------------------- #
class TestAuthErrorHandling:
    async def test_exchange_with_empty_init_data(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/v1/miniapp/auth/exchange", json={"init_data": ""}
        )
        assert resp.status_code == 422

    async def test_exchange_with_malformed_json(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/v1/miniapp/auth/exchange",
            content="not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code in {400, 422}

    async def test_validate_with_missing_token(self, client: AsyncClient) -> None:
        resp = await client.post("/v1/miniapp/auth/validate")
        assert resp.status_code == 401

    async def test_revoke_with_missing_token(self, client: AsyncClient) -> None:
        resp = await client.post("/v1/miniapp/auth/revoke")
        assert resp.status_code == 401
