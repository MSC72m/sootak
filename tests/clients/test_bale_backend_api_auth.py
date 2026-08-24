"""Behavior tests for Bale backend-API-client authentication (P0 regression).

Task 24 (Wave 5) added bearer-token auth + per-user ownership to every
``/v1/uploads/*`` and ``/v1/transcriptions/*`` endpoint. The Bale bot's backend
client (:class:`BaleBackendApiClient`) only attached auth on its AI-feature
calls, so the entire bot transcription lifecycle (upload -> create -> status /
partial) and the "Continue" (``confirm_proceed``) button started returning 401.

These tests drive the **real** ``BaleBackendApiClient`` against the **real**
FastAPI app (via ``httpx`` ``ASGITransport``) so the genuine auth + ownership
dependencies run, backed by a **real, migrated** Docker Postgres
(``tests/fixtures/docker_harness.py`` — ``alembic upgrade heads``). The only
faked boundaries are systems we do not own: the queue publisher and S3 storage.

Contract verified:

* A full bot-origin flow — mint token -> initiate -> sign -> progress ->
  complete -> create -> status -> partial — succeeds with **no 401**, exercised
  both via the explicit ``chat_id`` argument and via the ``auth_scope`` binding
  the worker uses around the (un-owned) base ingest upload chain.
* A second Bale user cannot read the first user's transcription (**404**,
  existence never disclosed).
* **Regression proof:** with auth headers suppressed (the pre-fix behaviour),
  the write path 401s; with the fix in place it succeeds.
"""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING

import httpx
from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.api.dependencies import get_db_session
from sootak.app.api.main import app
from sootak.common.config import get_settings
from sootak.modules.billing.infrastructure.models import CreditBalanceModel, PlanModel
from sootak.modules.clients.bale.backend_api import BaleBackendApiClient
from sootak.modules.transcription.domain.enums import SourceChannel, TranscriptionStatus
from sootak.modules.transcription.infrastructure.models import TranscriptionModel, UserModel
from sootak.platform.container.providers import get_publisher, get_storage


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sootak.modules.transcription.application.upload_contracts import UploadPartETag


pytestmark = [pytest.mark.integration, pytest.mark.security]

# Non-empty internal secret shared by the client header and the endpoint check.
TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"

# Unique numeric Bale chat ids per test so committed rows never collide across
# tests sharing the ephemeral Postgres.
_chat_ids = itertools.count(900000)


def _next_chat_id() -> str:
    return str(next(_chat_ids))


class _FakePublisher:
    """No-op queue publisher (RabbitMQ is not the system under test here)."""

    async def publish_prepare(self, **_: object) -> None:
        return None

    async def publish_chunk(self, **_: object) -> None:
        return None

    async def publish_adapter_bale_orchestrate(self, **_: object) -> None:
        return None


class _FakeStorage:
    """In-memory S3 stand-in implementing ``UploadStoragePort``."""

    def build_raw_audio_key(self, *, upload_id: str, filename: str | None) -> str:
        return f"raw/{upload_id}/{filename or 'audio'}"

    async def create_multipart_upload(
        self, *, key: str, content_type: str, metadata: dict[str, str]
    ) -> str:
        return f"mpu-{key}"

    async def sign_upload_part(
        self,
        *,
        key: str,
        multipart_upload_id: str,
        part_number: int,
        expires_in_sec: int,
    ) -> str:
        return f"https://storage.local/{key}?part={part_number}"

    async def complete_multipart_upload(
        self,
        *,
        key: str,
        multipart_upload_id: str,
        parts: list[UploadPartETag],
    ) -> None:
        return None

    async def abort_multipart_upload(self, *, key: str, multipart_upload_id: str) -> None:
        return None


# --------------------------------------------------------------------------- #
# Engine / session bound to the migrated, Docker-backed Postgres
# --------------------------------------------------------------------------- #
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


@pytest.fixture
def configured_settings(monkeypatch: pytest.MonkeyPatch):
    """Ensure a non-empty internal secret so token minting is authorized.

    The client sends ``X-Internal-Bale-Token: settings.bale_bot_token`` and the
    endpoint verifies against the same (cached) settings instance.
    """
    settings = get_settings()
    monkeypatch.setattr(settings, "bale_bot_token", TEST_BOT_TOKEN)
    monkeypatch.setattr(settings, "bale_backend_api_base_url", "http://test")
    return settings


@pytest_asyncio.fixture
async def http_client(
    session_maker: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    """ASGI-transport httpx client bound to the real app + faked I/O boundaries."""

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_publisher] = lambda: _FakePublisher()
    app.dependency_overrides[get_storage] = lambda: _FakeStorage()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def backend(
    configured_settings,
    http_client: AsyncClient,
) -> BaleBackendApiClient:
    """Real backend client whose transport is the in-process FastAPI app."""
    return BaleBackendApiClient(http_client=http_client)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
async def _seed_user_with_credits(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    user_id: str,
    credits: int = 1_000_000,
) -> None:
    async with session_maker() as session:
        session.add(UserModel(id=user_id, preferred_language="fa", is_active=True))
        await session.flush()
        session.add(
            CreditBalanceModel(user_id=user_id, total_credits=credits, reserved_credits=0)
        )
        # The transcription creation path enforces the subscription policy
        # (active or grace subscription required); seed an active subscription
        # so this auth-focused test exercises the happy path.
        from datetime import UTC, datetime, timedelta

        from sootak.modules.billing.infrastructure.models import (
            SubscriptionModel as BillingSubscriptionModel,
        )

        plan = PlanModel(
            id=f"plan-auth-{user_id}",
            name="auth-test",
            name_fa="auth-test",
            tier="basic",
            credits=credits,
            price_toman=1_000_000,
            validity_period_days=30,
            features={"ai_features": False},
        )
        session.add(plan)
        session.add(
            BillingSubscriptionModel(
                id=f"sub-auth-{user_id}",
                user_id=user_id,
                plan_id=plan.id,
                status="active",
                started_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(days=30),
            )
        )
        await session.commit()


async def _seed_transcription(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    user_id: str,
    transcription_id: str,
) -> None:
    async with session_maker() as session:
        session.add(
            TranscriptionModel(
                id=transcription_id,
                user_id=user_id,
                source_channel=SourceChannel.BALE,
                status=TranscriptionStatus.COMPLETED,
                audio_object_key=f"raw/{transcription_id}.ogg",
                progress_percentage=100,
                chunk_total=1,
                chunk_done=1,
                chunk_failed=0,
                assembled_until_chunk=0,
                partial_revision=1,
                partial_text="سلام دنیا",
                raw_complete_text="سلام دنیا",
            )
        )
        await session.commit()


# --------------------------------------------------------------------------- #
# Full bot-origin lifecycle succeeds (no 401) — via auth_scope + explicit chat_id
# --------------------------------------------------------------------------- #
async def test_full_bot_flow_authenticates_end_to_end(
    backend: BaleBackendApiClient, session_maker
) -> None:
    chat_id = _next_chat_id()
    user_id = f"bale:{chat_id}"
    await _seed_user_with_credits(session_maker, user_id=user_id)

    # The upload chain (initiate/sign/progress/complete/create) runs through the
    # shared, un-owned base ingest service without an explicit chat_id. The
    # worker binds identity via auth_scope; mirror that here (no chat_id args).
    with backend.auth_scope(chat_id):
        init = await backend.initiate_upload(
            filename="voice.ogg", size_bytes=2048, user_id=user_id
        )
        assert init.upload_id
        assert init.total_parts >= 1

        parts = await backend.sign_upload_parts(
            upload_id=init.upload_id, total_parts=init.total_parts
        )
        assert len(parts) == init.total_parts

        for part in parts:
            await backend.report_upload_progress(
                upload_id=init.upload_id, uploaded_parts=part.part_number
            )

        await backend.complete_upload(
            upload_id=init.upload_id,
            completed_parts=[
                {"part_number": p.part_number, "etag": f"etag-{p.part_number}"}
                for p in parts
            ],
        )

        created = await backend.create_transcription(upload_id=init.upload_id)
        assert created.transcription_id

    transcription_id = created.transcription_id

    # Read path: the status/stream flows pass chat_id explicitly (as the worker
    # call sites now do). No 401 / no exception == authenticated + authorized.
    view = await backend.get_transcription_status(
        transcription_id=transcription_id, chat_id=chat_id
    )
    assert view.transcription_id == transcription_id

    revision, partial_text = await backend.get_transcription_partial_text(
        transcription_id=transcription_id, chat_id=chat_id
    )
    assert revision >= 0
    assert partial_text is None or isinstance(partial_text, str)


# --------------------------------------------------------------------------- #
# Per-user ownership: a second user cannot read the first user's transcription
# --------------------------------------------------------------------------- #
async def test_second_user_cannot_read_first_users_transcription(
    backend: BaleBackendApiClient, session_maker
) -> None:
    owner_chat = _next_chat_id()
    owner_user = f"bale:{owner_chat}"
    other_chat = _next_chat_id()

    await _seed_user_with_credits(session_maker, user_id=owner_user)
    await _seed_transcription(
        session_maker, user_id=owner_user, transcription_id="trn_owned_by_first"
    )

    # Owner can read it.
    owner_view = await backend.get_transcription_status(
        transcription_id="trn_owned_by_first", chat_id=owner_chat
    )
    assert owner_view.transcription_id == "trn_owned_by_first"

    # A different Bale user is denied — 404 (existence never disclosed).
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        await backend.get_transcription_status(
            transcription_id="trn_owned_by_first", chat_id=other_chat
        )
    assert exc_info.value.response.status_code == 404


# --------------------------------------------------------------------------- #
# Regression proof: the write path 401s WITHOUT auth (pre-fix), succeeds WITH it
# --------------------------------------------------------------------------- #
async def test_write_path_401s_without_auth_header(
    backend: BaleBackendApiClient,
    session_maker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat_id = _next_chat_id()
    user_id = f"bale:{chat_id}"
    await _seed_user_with_credits(session_maker, user_id=user_id)

    # Simulate the pre-fix client, which sent NO Authorization header on the
    # upload/transcription write path.
    async def _no_auth(self: BaleBackendApiClient, _chat_id: str) -> dict[str, str]:
        return {}

    monkeypatch.setattr(BaleBackendApiClient, "_auth_headers", _no_auth)

    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        await backend.initiate_upload(
            filename="voice.ogg", size_bytes=1024, user_id=user_id, chat_id=chat_id
        )
    assert exc_info.value.response.status_code == 401


async def test_write_path_succeeds_with_auth_header(
    backend: BaleBackendApiClient, session_maker
) -> None:
    # The mirror of the regression test: with the fix (real _auth_headers), the
    # same initiate call is accepted (202 -> parsed response, no exception).
    chat_id = _next_chat_id()
    user_id = f"bale:{chat_id}"
    await _seed_user_with_credits(session_maker, user_id=user_id)

    init = await backend.initiate_upload(
        filename="voice.ogg", size_bytes=1024, user_id=user_id, chat_id=chat_id
    )
    assert init.upload_id
