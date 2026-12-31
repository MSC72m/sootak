"""Integration tests for miniapp transcription list/detail/patch/AI endpoints."""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, Any

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.api.dependencies import (
    get_bale_auth_adapter,
    get_chapters_service,
    get_db_session,
    get_summary_service,
    get_tasks_service,
    get_translation_service,
)
from sootak.app.api.main import app
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter
from sootak.modules.transcription.domain.enums import SourceChannel, TranscriptionStatus
from sootak.modules.transcription.infrastructure.models import TranscriptionModel
from tests.factories.auth_factories import create_valid_bale_init_data


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

pytestmark = pytest.mark.integration

TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"
_user_ids = itertools.count(860000)


class _FakeAiService:
    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        self.created: list[dict[str, Any]] = []

    async def create_summary(self, **kwargs: Any) -> dict[str, Any]:
        self.created.append(kwargs)
        return {"ai_run_id": "air_1", "status": "queued", "output_type": "summary"}

    async def create_tasks(self, **kwargs: Any) -> dict[str, Any]:
        self.created.append(kwargs)
        return {"ai_run_id": "air_2", "status": "queued", "output_type": "tasks"}

    async def create_translation(self, **kwargs: Any) -> dict[str, Any]:
        self.created.append(kwargs)
        return {"ai_run_id": "air_3", "status": "queued", "output_type": "translation"}

    async def create_chapters(self, **kwargs: Any) -> dict[str, Any]:
        self.created.append(kwargs)
        return {"ai_run_id": "air_4", "status": "queued", "output_type": "chapters"}

    async def get_summary(self, **kwargs: Any) -> dict[str, Any]:
        return {"ai_run_id": "air_1", "status": "completed", "text": "خلاصه"}

    async def get_tasks(self, **kwargs: Any) -> dict[str, Any]:
        return {"ai_run_id": "air_2", "status": "completed", "text": "tasks"}

    async def get_translation(self, **kwargs: Any) -> dict[str, Any]:
        return {"ai_run_id": "air_3", "status": "completed", "text": "hello"}

    async def get_chapters(self, **kwargs: Any) -> dict[str, Any]:
        return {"ai_run_id": "air_4", "status": "completed", "text": "chapters"}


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
    fake_ai = _FakeAiService("ai")

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_bale_auth_adapter] = lambda: BaleAuthAdapter(
        bot_token=TEST_BOT_TOKEN, max_init_data_age=3600
    )
    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_summary_service] = lambda: fake_ai
    app.dependency_overrides[get_tasks_service] = lambda: fake_ai
    app.dependency_overrides[get_translation_service] = lambda: fake_ai
    app.dependency_overrides[get_chapters_service] = lambda: fake_ai
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        ac._fake_ai = fake_ai  # type: ignore[attr-defined]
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
    title: str | None = None,
) -> None:
    async with session_maker() as session:
        session.add(
            TranscriptionModel(
                id=transcription_id,
                user_id=user_id,
                source_channel=SourceChannel.BALE,
                status=TranscriptionStatus.COMPLETED,
                audio_object_key=f"raw/{transcription_id}.wav",
                title=title,
                progress_percentage=100,
                chunk_total=1,
                chunk_done=1,
                chunk_failed=0,
                assembled_until_chunk=0,
                partial_revision=1,
                raw_complete_text="متن کامل تست",
            )
        )
        await session.commit()


@pytest.mark.asyncio
async def test_list_detail_and_patch_title(client: AsyncClient, session_maker) -> None:
    user_id, token = await _make_user(client)
    await _seed(session_maker, user_id=user_id, transcription_id="trn_list_1", title="جلسه")

    listing = await client.get("/v1/miniapp/transcriptions", headers=_auth(token))
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["total"] == 1
    assert body["transcriptions"][0]["title"] == "جلسه"

    detail = await client.get("/v1/miniapp/transcriptions/trn_list_1", headers=_auth(token))
    assert detail.status_code == 200, detail.text
    assert detail.json()["transcript_text"] == "متن کامل تست"

    patched = await client.patch(
        "/v1/miniapp/transcriptions/trn_list_1",
        json={"title": "عنوان جدید"},
        headers=_auth(token),
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["title"] == "عنوان جدید"

    missing = await client.get("/v1/miniapp/transcriptions/trn_nope", headers=_auth(token))
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_ai_trigger_and_result_endpoints(client: AsyncClient, session_maker) -> None:
    user_id, token = await _make_user(client)
    await _seed(session_maker, user_id=user_id, transcription_id="trn_ai_1")

    for feature in ("summary", "tasks", "translation", "chapters"):
        created = await client.post(
            f"/v1/miniapp/transcriptions/trn_ai_1/{feature}", headers=_auth(token)
        )
        assert created.status_code == 202, (feature, created.text)
        fetched = await client.get(
            f"/v1/miniapp/transcriptions/trn_ai_1/{feature}", headers=_auth(token)
        )
        assert fetched.status_code == 200, (feature, fetched.text)

    fake_ai = client._fake_ai  # type: ignore[attr-defined]
    assert len(fake_ai.created) == 4
