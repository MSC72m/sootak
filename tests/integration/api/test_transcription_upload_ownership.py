"""Behavior tests for transcription/upload authentication + per-user ownership.

Task 24 (Wave 5, P0 — app audit ``docs/release/readiness-audit-v1.md``): close
the IDOR / missing-auth holes on the public transcription and upload endpoints.

Every test runs against a **real, migrated** Postgres provided by the Docker
harness (``tests/fixtures/docker_harness.py`` — ``alembic upgrade heads``) and
asserts *observable* HTTP outcomes (status codes, persisted owner). The only
mocked boundaries are systems we do not own: the Bale bot API (auth adapter),
the queue publisher, and S3 storage.

Authorization contract verified here:

* No / invalid bearer token  -> 401.
* Valid token, another user's resource -> 404 (existence is never disclosed
  across accounts).
* Valid token, own resource -> success.
* ``POST /v1/uploads/initiate`` derives the owner from the token and ignores any
  ``user_id`` supplied in the request body.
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
from sootak.modules.billing.infrastructure.models import CreditBalanceModel
from sootak.modules.transcription.domain.enums import (
    SourceChannel,
    TranscriptionStatus,
    UploadStatus,
)
from sootak.modules.transcription.infrastructure.models import (
    TranscriptionModel,
    UploadSessionModel,
)
from sootak.platform.container.providers import get_publisher, get_storage
from tests.factories.auth_factories import create_valid_bale_init_data


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sootak.modules.transcription.application.upload_contracts import UploadPartETag


pytestmark = [pytest.mark.integration, pytest.mark.security]

TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"

# Unique numeric Bale user ids per test so committed rows never collide across
# tests sharing the ephemeral Postgres.
_user_ids = itertools.count(700000)


def _next_user_int() -> int:
    return next(_user_ids)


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


@pytest_asyncio.fixture
async def client(
    session_maker: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_bale_auth_adapter] = lambda: BaleAuthAdapter(
        bot_token=TEST_BOT_TOKEN,
        max_init_data_age=3600,
    )
    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_publisher] = lambda: _FakePublisher()
    app.dependency_overrides[get_storage] = lambda: _FakeStorage()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
async def _make_user(client: AsyncClient) -> tuple[str, str]:
    """Exchange fresh Bale init-data for a session token.

    Returns ``(user_id, bearer_token)``. Also creates the ``users`` row as a
    side effect of the exchange, so seeded rows can reference it via FK.
    """
    user_int = _next_user_int()
    init_data = create_valid_bale_init_data(bot_token=TEST_BOT_TOKEN, user_id=user_int)
    resp = await client.post("/v1/miniapp/auth/exchange", json={"init_data": init_data})
    assert resp.status_code == 200, resp.text
    return f"bale:{user_int}", resp.json()["token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _seed_transcription(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    user_id: str,
    transcription_id: str,
    status: TranscriptionStatus = TranscriptionStatus.COMPLETED,
) -> None:
    async with session_maker() as session:
        session.add(
            TranscriptionModel(
                id=transcription_id,
                user_id=user_id,
                source_channel=SourceChannel.WEB,
                status=status,
                audio_object_key=f"raw/{transcription_id}.wav",
                progress_percentage=100 if status == TranscriptionStatus.COMPLETED else 10,
                chunk_total=1,
                chunk_done=1 if status == TranscriptionStatus.COMPLETED else 0,
                chunk_failed=0,
                assembled_until_chunk=0 if status == TranscriptionStatus.COMPLETED else -1,
                partial_revision=1,
                partial_text="hello world",
                raw_complete_text=(
                    "hello world" if status == TranscriptionStatus.COMPLETED else None
                ),
            )
        )
        await session.commit()


async def _seed_upload_session(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    user_id: str,
    upload_id: str,
    status: UploadStatus = UploadStatus.UPLOADING,
    transcription_id: str | None = None,
    expected_size_bytes: int = 1024,
) -> None:
    async with session_maker() as session:
        session.add(
            UploadSessionModel(
                id=upload_id,
                transcription_id=transcription_id,
                user_id=user_id,
                source_channel=SourceChannel.WEB,
                object_key=f"raw/{upload_id}/audio.wav",
                bucket_name="voice-messages",
                content_type="audio/wav",
                expected_size_bytes=expected_size_bytes,
                multipart_upload_id=f"mpu-{upload_id}",
                total_parts=1,
                uploaded_parts=0,
                uploaded_bytes=0,
                progress_percentage=10,
                status=status,
            )
        )
        await session.commit()


async def _seed_credit_balance(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    user_id: str,
    credits: int = 100000,
) -> None:
    from datetime import UTC, datetime, timedelta

    from sootak.modules.billing.infrastructure.models import (
        PlanModel,
        SubscriptionModel as BillingSubscriptionModel,
    )

    async with session_maker() as session:
        existing = await session.get(CreditBalanceModel, user_id)
        if existing is None:
            session.add(
                CreditBalanceModel(
                    user_id=user_id, total_credits=credits, reserved_credits=0
                )
            )
        else:
            existing.total_credits = credits
            existing.reserved_credits = 0
        # Transcription creation enforces the subscription policy (active or
        # grace subscription required); seed one so these ownership-focused
        # tests exercise the happy path.
        plan = PlanModel(
            id=f"plan-owner-{user_id}",
            name="owner-test",
            name_fa="owner-test",
            tier="basic",
            credits=credits,
            price_toman=1_000_000,
            validity_period_days=30,
            features={"ai_features": False},
        )
        session.add(plan)
        session.add(
            BillingSubscriptionModel(
                id=f"sub-owner-{user_id}",
                user_id=user_id,
                plan_id=plan.id,
                status="active",
                started_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(days=30),
            )
        )
        await session.commit()


async def _owner_upload_user_id(
    session_maker: async_sessionmaker[AsyncSession], *, upload_id: str
) -> str | None:
    async with session_maker() as session:
        row = await session.get(UploadSessionModel, upload_id)
        return None if row is None else row.user_id


# --------------------------------------------------------------------------- #
# GET transcription status by id
# --------------------------------------------------------------------------- #
async def test_get_transcription_status_requires_authentication(
    client: AsyncClient, session_maker
) -> None:
    owner, _token = await _make_user(client)
    await _seed_transcription(session_maker, user_id=owner, transcription_id="trn_auth_1")

    resp = await client.get("/v1/transcriptions/trn_auth_1")
    assert resp.status_code == 401, resp.text


async def test_get_transcription_status_rejects_non_owner(
    client: AsyncClient, session_maker
) -> None:
    owner, _owner_token = await _make_user(client)
    _other, other_token = await _make_user(client)
    await _seed_transcription(session_maker, user_id=owner, transcription_id="trn_auth_2")

    resp = await client.get("/v1/transcriptions/trn_auth_2", headers=_auth(other_token))
    assert resp.status_code == 404, resp.text


async def test_get_transcription_status_succeeds_for_owner(
    client: AsyncClient, session_maker
) -> None:
    owner, token = await _make_user(client)
    await _seed_transcription(session_maker, user_id=owner, transcription_id="trn_auth_3")

    resp = await client.get("/v1/transcriptions/trn_auth_3", headers=_auth(token))
    assert resp.status_code == 200, resp.text
    assert resp.json()["transcription_id"] == "trn_auth_3"


# --------------------------------------------------------------------------- #
# GET /v1/transcriptions/{id}/result and /partial
# --------------------------------------------------------------------------- #
async def test_get_result_rejects_non_owner_and_allows_owner(
    client: AsyncClient, session_maker
) -> None:
    owner, owner_token = await _make_user(client)
    _other, other_token = await _make_user(client)
    await _seed_transcription(session_maker, user_id=owner, transcription_id="trn_result_1")

    unauth = await client.get("/v1/transcriptions/trn_result_1/result")
    assert unauth.status_code == 401, unauth.text

    forbidden = await client.get(
        "/v1/transcriptions/trn_result_1/result", headers=_auth(other_token)
    )
    assert forbidden.status_code == 404, forbidden.text

    ok = await client.get(
        "/v1/transcriptions/trn_result_1/result", headers=_auth(owner_token)
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["text"] == "hello world"


async def test_get_partial_rejects_non_owner(client: AsyncClient, session_maker) -> None:
    owner, _owner_token = await _make_user(client)
    _other, other_token = await _make_user(client)
    await _seed_transcription(session_maker, user_id=owner, transcription_id="trn_partial_1")

    resp = await client.get(
        "/v1/transcriptions/trn_partial_1/partial", headers=_auth(other_token)
    )
    assert resp.status_code == 404, resp.text


# --------------------------------------------------------------------------- #
# Cancel a transcription
# --------------------------------------------------------------------------- #
async def test_cancel_requires_auth_rejects_non_owner_allows_owner(
    client: AsyncClient, session_maker
) -> None:
    owner, owner_token = await _make_user(client)
    _other, other_token = await _make_user(client)
    await _seed_transcription(
        session_maker,
        user_id=owner,
        transcription_id="trn_cancel_1",
        status=TranscriptionStatus.PROCESSING,
    )

    unauth = await client.post("/v1/transcriptions/trn_cancel_1/cancel")
    assert unauth.status_code == 401, unauth.text

    forbidden = await client.post(
        "/v1/transcriptions/trn_cancel_1/cancel", headers=_auth(other_token)
    )
    assert forbidden.status_code == 404, forbidden.text

    ok = await client.post(
        "/v1/transcriptions/trn_cancel_1/cancel", headers=_auth(owner_token)
    )
    assert ok.status_code == 202, ok.text
    assert ok.json()["status"] == "canceled"


# --------------------------------------------------------------------------- #
# POST /v1/transcriptions (create) — upload ownership is enforced
# --------------------------------------------------------------------------- #
async def test_create_transcription_requires_auth(
    client: AsyncClient, session_maker
) -> None:
    owner, _token = await _make_user(client)
    await _seed_upload_session(
        session_maker,
        user_id=owner,
        upload_id="upl_create_1",
        status=UploadStatus.UPLOADED,
    )
    resp = await client.post(
        "/v1/transcriptions", json={"upload_id": "upl_create_1"}
    )
    assert resp.status_code == 401, resp.text


async def test_create_transcription_rejects_other_users_upload(
    client: AsyncClient, session_maker
) -> None:
    owner, _owner_token = await _make_user(client)
    _other, other_token = await _make_user(client)
    await _seed_upload_session(
        session_maker,
        user_id=owner,
        upload_id="upl_create_2",
        status=UploadStatus.UPLOADED,
    )
    resp = await client.post(
        "/v1/transcriptions",
        json={"upload_id": "upl_create_2"},
        headers=_auth(other_token),
    )
    assert resp.status_code == 404, resp.text


async def test_create_transcription_succeeds_for_owner(
    client: AsyncClient, session_maker
) -> None:
    owner, token = await _make_user(client)
    await _seed_credit_balance(session_maker, user_id=owner)
    await _seed_upload_session(
        session_maker,
        user_id=owner,
        upload_id="upl_create_3",
        status=UploadStatus.UPLOADED,
    )
    resp = await client.post(
        "/v1/transcriptions",
        json={"upload_id": "upl_create_3"},
        headers={**_auth(token), "Idempotency-Key": "create-owner-3"},
    )
    assert resp.status_code == 202, resp.text
    assert resp.json()["status"] in {"queued", "processing"}


# --------------------------------------------------------------------------- #
# POST /v1/uploads/initiate — identity derived from token, body ignored
# --------------------------------------------------------------------------- #
async def test_initiate_upload_requires_auth(client: AsyncClient) -> None:
    resp = await client.post(
        "/v1/uploads/initiate",
        json={
            "source_channel": "web",
            "filename": "a.wav",
            "content_type": "audio/wav",
            "size_bytes": 1024,
        },
    )
    assert resp.status_code == 401, resp.text


async def test_initiate_upload_ignores_body_user_id(
    client: AsyncClient, session_maker
) -> None:
    owner, token = await _make_user(client)
    _victim, _victim_token = await _make_user(client)

    resp = await client.post(
        "/v1/uploads/initiate",
        headers=_auth(token),
        json={
            "source_channel": "web",
            "filename": "a.wav",
            "content_type": "audio/wav",
            "size_bytes": 1024,
            # Spoofed identity in the body must be ignored.
            "user_id": "bale:999999",
        },
    )
    assert resp.status_code == 202, resp.text
    upload_id = resp.json()["upload_id"]

    persisted_owner = await _owner_upload_user_id(session_maker, upload_id=upload_id)
    assert persisted_owner == owner
    assert persisted_owner != "bale:999999"


# --------------------------------------------------------------------------- #
# Upload sub-resources (sign / complete / progress) — ownership enforced
# --------------------------------------------------------------------------- #
async def test_sign_parts_requires_auth_rejects_non_owner_allows_owner(
    client: AsyncClient, session_maker
) -> None:
    owner, owner_token = await _make_user(client)
    _other, other_token = await _make_user(client)
    await _seed_upload_session(
        session_maker,
        user_id=owner,
        upload_id="upl_sign_1",
        status=UploadStatus.UPLOADING,
    )

    unauth = await client.post(
        "/v1/uploads/upl_sign_1/parts/sign", json={"part_numbers": [1]}
    )
    assert unauth.status_code == 401, unauth.text

    forbidden = await client.post(
        "/v1/uploads/upl_sign_1/parts/sign",
        json={"part_numbers": [1]},
        headers=_auth(other_token),
    )
    assert forbidden.status_code == 404, forbidden.text

    ok = await client.post(
        "/v1/uploads/upl_sign_1/parts/sign",
        json={"part_numbers": [1]},
        headers=_auth(owner_token),
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["upload_id"] == "upl_sign_1"


async def test_complete_upload_rejects_non_owner_allows_owner(
    client: AsyncClient, session_maker
) -> None:
    owner, owner_token = await _make_user(client)
    _other, other_token = await _make_user(client)
    await _seed_upload_session(
        session_maker,
        user_id=owner,
        upload_id="upl_complete_1",
        status=UploadStatus.UPLOADED,
    )

    body = {"parts": [{"part_number": 1, "etag": "etag-1"}]}

    forbidden = await client.post(
        "/v1/uploads/upl_complete_1/complete", json=body, headers=_auth(other_token)
    )
    assert forbidden.status_code == 404, forbidden.text

    ok = await client.post(
        "/v1/uploads/upl_complete_1/complete", json=body, headers=_auth(owner_token)
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "uploaded"


async def test_report_progress_rejects_non_owner_allows_owner(
    client: AsyncClient, session_maker
) -> None:
    owner, owner_token = await _make_user(client)
    _other, other_token = await _make_user(client)
    await _seed_upload_session(
        session_maker,
        user_id=owner,
        upload_id="upl_progress_1",
        status=UploadStatus.UPLOADING,
    )

    unauth = await client.post(
        "/v1/uploads/upl_progress_1/progress", json={"uploaded_parts": 1}
    )
    assert unauth.status_code == 401, unauth.text

    forbidden = await client.post(
        "/v1/uploads/upl_progress_1/progress",
        json={"uploaded_parts": 1},
        headers=_auth(other_token),
    )
    assert forbidden.status_code == 404, forbidden.text

    ok = await client.post(
        "/v1/uploads/upl_progress_1/progress",
        json={"uploaded_parts": 1},
        headers=_auth(owner_token),
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["upload_id"] == "upl_progress_1"
