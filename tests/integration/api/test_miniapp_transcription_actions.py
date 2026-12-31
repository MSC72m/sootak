"""Behavior tests for miniapp transcription cancel/delete + transaction-by-id.

Runs against the real migrated Postgres Docker harness. Verifies owner-only
authorization (foreign user gets 403 and the row is unchanged), cancel of a
processing job, hard delete of a completed job (row + children gone), and
single-transaction fetch for purchase-status polling.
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
from sootak.modules.billing.infrastructure.models import TransactionModel
from sootak.modules.transcription.domain.enums import SourceChannel, TranscriptionStatus
from sootak.modules.transcription.infrastructure.models import TranscriptionModel
from sootak.platform.container.providers import get_publisher, get_storage
from tests.factories.auth_factories import create_valid_bale_init_data


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

pytestmark = [pytest.mark.integration, pytest.mark.security]

TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"
_user_ids = itertools.count(850000)


class _FakePublisher:
    async def publish_prepare(self, **_: object) -> None:
        return None

    async def publish_chunk(self, **_: object) -> None:
        return None

    async def publish_adapter_bale_orchestrate(self, **_: object) -> None:
        return None


class _FakeStorage:
    def build_raw_audio_key(self, *, upload_id: str, filename: str | None) -> str:
        return f"raw/{upload_id}/{filename or 'audio'}"

    async def create_multipart_upload(self, **_: object) -> str:
        return "mpu-x"

    async def sign_upload_part(self, **_: object) -> str:
        return "https://storage.local/x"

    async def complete_multipart_upload(self, **_: object) -> None:
        return None

    async def abort_multipart_upload(self, **_: object) -> None:
        return None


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
async def client(
    session_maker: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_bale_auth_adapter] = lambda: BaleAuthAdapter(
        bot_token=TEST_BOT_TOKEN, max_init_data_age=3600
    )
    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_publisher] = lambda: _FakePublisher()
    app.dependency_overrides[get_storage] = lambda: _FakeStorage()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


async def _make_user(client: AsyncClient) -> tuple[str, str]:
    user_int = next(_user_ids)
    init_data = create_valid_bale_init_data(bot_token=TEST_BOT_TOKEN, user_id=user_int)
    resp = await client.post("/v1/miniapp/auth/exchange", json={"init_data": init_data})
    assert resp.status_code == 200, resp.text
    return f"bale:{user_int}", resp.json()["token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _seed(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    user_id: str,
    transcription_id: str,
    status: TranscriptionStatus,
) -> None:
    async with session_maker() as session:
        session.add(
            TranscriptionModel(
                id=transcription_id,
                user_id=user_id,
                source_channel=SourceChannel.WEB,
                status=status,
                audio_object_key=f"raw/{transcription_id}.wav",
                progress_percentage=10,
                chunk_total=1,
                chunk_done=0,
                chunk_failed=0,
                assembled_until_chunk=-1,
                partial_revision=0,
            )
        )
        await session.commit()


async def test_exchange_grants_welcome_credits(client, session_maker):
    """WebApp-only users (no bot /start) must start with welcome credits."""
    user_id, token = await _make_user(client)
    assert user_id.startswith("bale:")
    resp = await client.get("/v1/miniapp/balance", headers=_auth(token))
    assert resp.status_code == 200, resp.text
    assert resp.json()["balance"]["available_credits"] > 0


async def test_owner_can_cancel_processing_transcription(client, session_maker):
    user_id, token = await _make_user(client)
    await _seed(
        session_maker,
        user_id=user_id,
        transcription_id="trn_cancel_own_1",
        status=TranscriptionStatus.PROCESSING,
    )
    resp = await client.post(
        "/v1/miniapp/transcriptions/trn_cancel_own_1/cancel", headers=_auth(token)
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "canceled"


async def test_foreign_user_cannot_cancel_or_delete(client, session_maker):
    owner_id, _ = await _make_user(client)
    _, foreign_token = await _make_user(client)
    await _seed(
        session_maker,
        user_id=owner_id,
        transcription_id="trn_foreign_1",
        status=TranscriptionStatus.PROCESSING,
    )
    cancel = await client.post(
        "/v1/miniapp/transcriptions/trn_foreign_1/cancel", headers=_auth(foreign_token)
    )
    assert cancel.status_code == 403, cancel.text
    delete = await client.delete(
        "/v1/miniapp/transcriptions/trn_foreign_1", headers=_auth(foreign_token)
    )
    assert delete.status_code == 403, delete.text
    async with session_maker() as session:
        row = await session.get(TranscriptionModel, "trn_foreign_1")
        assert row is not None
        assert row.status == TranscriptionStatus.PROCESSING


async def test_owner_can_delete_completed_transcription(client, session_maker):
    user_id, token = await _make_user(client)
    await _seed(
        session_maker,
        user_id=user_id,
        transcription_id="trn_delete_own_1",
        status=TranscriptionStatus.COMPLETED,
    )
    resp = await client.delete(
        "/v1/miniapp/transcriptions/trn_delete_own_1", headers=_auth(token)
    )
    assert resp.status_code == 204, resp.text
    async with session_maker() as session:
        assert await session.get(TranscriptionModel, "trn_delete_own_1") is None
    detail = await client.get(
        "/v1/miniapp/transcriptions/trn_delete_own_1", headers=_auth(token)
    )
    assert detail.status_code == 404, detail.text


async def test_get_transaction_by_id_owner_only(client, session_maker):
    user_id, token = await _make_user(client)
    _, foreign_token = await _make_user(client)
    async with session_maker() as session:
        session.add(
            TransactionModel(
                id="txn_poll_1",
                user_id=user_id,
                type="top_up",
                amount_toman=12000,
                credits_added=100,
                payment_method="zarinpal",
                status="pending",
            )
        )
        await session.commit()
    own = await client.get("/v1/miniapp/transactions/txn_poll_1", headers=_auth(token))
    assert own.status_code == 200, own.text
    assert own.json()["id"] == "txn_poll_1"
    assert own.json()["status"] == "pending"
    foreign = await client.get(
        "/v1/miniapp/transactions/txn_poll_1", headers=_auth(foreign_token)
    )
    assert foreign.status_code == 404, foreign.text
