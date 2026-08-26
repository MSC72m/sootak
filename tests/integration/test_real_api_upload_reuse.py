"""Upload → transcription reuse behavior (Task 21, Req 10.2).

Legacy note: this file previously drove a **live** running server over the
network (``SOOTAK_API_BASE``) and would silently skip when nothing was
listening — so it never actually guarded the reuse behavior in CI/local runs.
It is rewritten as a real-service behavior test: the app is exercised over its
HTTP surface (``httpx`` ASGI transport) against a **real, migrated** Postgres
provided by the Docker harness (``tests/fixtures/docker_harness.py``).

Behavior asserted (the original intent): creating a transcription twice for the
**same uploaded session** is idempotent — it returns the same transcription id
and reserves credits only once — while distinct uploads yield distinct jobs.

Only the un-owned queue transport is faked (an internal broker); persistence,
ownership, and the billing reservation are all real.
"""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, Any

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.api.dependencies import get_bale_auth_adapter, get_db_session
from sootak.app.api.main import app
from sootak.common.ids import new_id
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter
from sootak.modules.billing.domain.enums import CreditSource
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditReservationModel,
)
from sootak.modules.transcription.domain.enums import SourceChannel, UploadStatus
from sootak.modules.transcription.infrastructure.billing_adapter import reservation_id_for
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.container.billing_adapters import build_billing_service
from sootak.platform.container.providers import get_publisher
from tests.factories.auth_factories import create_valid_bale_init_data


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator


pytestmark = pytest.mark.integration

TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"
_uids = itertools.count(610000)


def _next_uid() -> int:
    return next(_uids)


class _FakePublisher:
    def __init__(self) -> None:
        self.prepare_calls: list[dict[str, Any]] = []

    async def publish_prepare(self, **kwargs: Any) -> None:
        self.prepare_calls.append(kwargs)

    async def publish_chunk(self, **kwargs: Any) -> None:
        return None

    async def publish_adapter_bale_orchestrate(self, **kwargs: Any) -> None:
        return None

    async def publish_adapter_bale_delivery(self, **kwargs: Any) -> None:
        return None

    async def publish_adapter_bale_media_ingest(self, **kwargs: Any) -> None:
        return None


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


class _Ctx:
    def __init__(
        self,
        client: AsyncClient,
        session_maker: async_sessionmaker[AsyncSession],
        publisher: _FakePublisher,
    ) -> None:
        self.client = client
        self.session_maker = session_maker
        self.publisher = publisher

    async def authenticate(self, uid: int) -> tuple[str, str]:
        init_data = create_valid_bale_init_data(
            bot_token=TEST_BOT_TOKEN, user_id=uid, username=f"u{uid}"
        )
        resp = await self.client.post(
            "/v1/miniapp/auth/exchange", json={"init_data": init_data}
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["token"], resp.json()["user_id"]

    async def credit(self, internal_user_id: str, amount: int) -> None:
        async with self.session_maker() as session:
            await build_billing_service(session).add_credits(
                user_id=internal_user_id,
                amount=amount,
                source=CreditSource.TOP_UP,
                transaction_id=f"seed-{internal_user_id}-{amount}",
            )
            # Transcription creation enforces the subscription policy; seed an
            # active subscription so these upload-reuse tests exercise the
            # happy path.
            from datetime import UTC, datetime, timedelta

            from sootak.modules.billing.infrastructure.models import (
                PlanModel,
                SubscriptionModel as BillingSubscriptionModel,
            )

            plan = PlanModel(
                id=f"plan-{internal_user_id}",
                name="reuse-test",
                name_fa="reuse-test",
                tier="basic",
                credits=amount,
                price_toman=1_000_000,
                validity_period_days=30,
                features={"ai_features": False},
            )
            session.add(plan)
            session.add(
                BillingSubscriptionModel(
                    id=f"sub-{internal_user_id}",
                    user_id=internal_user_id,
                    plan_id=plan.id,
                    status="active",
                    started_at=datetime.now(UTC),
                    expires_at=datetime.now(UTC) + timedelta(days=30),
                )
            )
            await session.commit()

    async def seed_uploaded_session(self, internal_user_id: str, size_bytes: int) -> str:
        upload_id = new_id("upl")
        async with self.session_maker() as session:
            repo = SqlAlchemyTranscriptionRepository(session)
            await repo.create_upload_session(
                upload_id=upload_id,
                user_id=internal_user_id,
                source_channel=SourceChannel.WEB,
                object_key=f"raw/{upload_id}.wav",
                bucket_name="voice-messages",
                content_type="audio/wav",
                expected_size_bytes=size_bytes,
                multipart_upload_id="mp-1",
                total_parts=1,
                idempotency_key=None,
            )
            await repo.set_upload_progress(
                upload_id=upload_id,
                uploaded_parts=1,
                uploaded_bytes=size_bytes,
                progress_percentage=100,
                status=UploadStatus.UPLOADED,
            )
        return upload_id

    async def create_transcription(self, token: str, upload_id: str):
        return await self.client.post(
            "/v1/transcriptions",
            headers={"Authorization": f"Bearer {token}"},
            json={"upload_id": upload_id, "language_hint": "fa", "single_speaker_mode": False},
        )


@pytest_asyncio.fixture
async def ctx(
    session_maker: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[_Ctx, None]:
    publisher = _FakePublisher()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_bale_auth_adapter] = lambda: BaleAuthAdapter(
        bot_token=TEST_BOT_TOKEN, max_init_data_age=3600
    )
    app.dependency_overrides[get_publisher] = lambda: publisher

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield _Ctx(client, session_maker, publisher)

    app.dependency_overrides.clear()


async def test_reused_upload_yields_same_transcription_and_reserves_once(ctx: _Ctx) -> None:
    """Two creates for one uploaded session return the same job and reserve once."""
    token, user_id = await ctx.authenticate(_next_uid())
    await ctx.credit(user_id, 100)
    upload_id = await ctx.seed_uploaded_session(user_id, 720_000)  # ~180s => 30 credits

    first = await ctx.create_transcription(token, upload_id)
    assert first.status_code == 202, first.text
    transcription_id_1 = first.json()["transcription_id"]
    assert first.json()["poll"]["status_url"].endswith(transcription_id_1)

    second = await ctx.create_transcription(token, upload_id)
    assert second.status_code == 202, second.text
    transcription_id_2 = second.json()["transcription_id"]

    # Reuse: same upload => same transcription id (idempotent).
    assert transcription_id_1 == transcription_id_2

    # Credits reserved exactly once (30), not twice.
    async with ctx.session_maker() as session:
        bal = (
            await session.execute(
                select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id)
            )
        ).scalar_one()
        reservation_count = await session.scalar(
            select(func.count())
            .select_from(CreditReservationModel)
            .where(
                CreditReservationModel.idempotency_key
                == reservation_id_for(transcription_id_1)
            )
        )
    # Content-aware estimate: the declared size is a WAV => ~22.5s => 3 credits.
    assert bal.reserved_credits == 3
    assert reservation_count == 1


async def test_distinct_uploads_yield_distinct_transcriptions(ctx: _Ctx) -> None:
    token, user_id = await ctx.authenticate(_next_uid())
    await ctx.credit(user_id, 100)
    upload_a = await ctx.seed_uploaded_session(user_id, 720_000)
    upload_b = await ctx.seed_uploaded_session(user_id, 720_000)

    resp_a = await ctx.create_transcription(token, upload_a)
    resp_b = await ctx.create_transcription(token, upload_b)
    assert resp_a.status_code == 202
    assert resp_b.status_code == 202
    assert resp_a.json()["transcription_id"] != resp_b.json()["transcription_id"]
