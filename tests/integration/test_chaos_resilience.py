"""Chaos/failure-injection tests against real infrastructure (Docker harness).

Each test injects a real failure at an un-owned boundary and asserts the
observable recovery contract:

* broker publish failure after billing reservation -> transcription is
  canceled and the reservation is released (no zombie charged job);
* Redis unreachable -> billing rate limiter fails OPEN and notification
  cooldown fails OPEN (outage never blocks billing or suppresses alerts);
* settlement failure mid-completion (plan deleted after initiation) ->
  whole settlement rolls back: balance unchanged, transaction not completed.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
import pytest_asyncio
import redis.asyncio as redis_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.app.bootstrap.billing_adapters import (
    RedisNotificationCooldown,
    build_billing_repository,
    build_billing_service,
    build_payment_service,
    build_transaction_repository,
)
from sootak.common.ids import new_id
from sootak.modules.billing.domain.enums import CreditSource, ReservationState, TransactionStatus
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditReservationModel,
    PlanModel,
)
from sootak.modules.billing.infrastructure.rate_limiter import RedisRateLimiter
from sootak.modules.transcription.application.schemas import CreateTranscriptionRequest
from sootak.modules.transcription.application.transcription_service import TranscriptionService
from sootak.modules.transcription.domain.enums import SourceChannel, UploadStatus
from sootak.modules.transcription.infrastructure.billing_adapter import TranscriptionBillingAdapter
from sootak.modules.transcription.infrastructure.models import TranscriptionModel
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.redis.client import RedisClient
from tests.factories.billing_factories import create_test_transaction
from tests.integration.payment.test_zarinpal_fake_offline import (
    FakeZarinpalTransport,
    _adapter,
    _load,
)


pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    eng = create_async_engine(migrated_postgres_dsn, pool_size=20, max_overflow=10)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine):
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


class _FailingPublisher:
    async def publish_prepare(self, **_kwargs: object) -> None:
        raise RuntimeError("broker unavailable")


async def _seed_user(session_maker, credits: int) -> str:
    user_id = f"web:chaos-{new_id('u')}"
    async with session_maker() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, preferred_language, is_active, "
                "welcome_credits_granted) VALUES (:id, 'fa', true, false)"
            ),
            {"id": user_id},
        )
        await session.commit()
    if credits > 0:
        async with session_maker() as session:
            await build_billing_repository(session).add_credits(
                user_id, credits, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
            )
    return user_id


async def _create_uploaded_session(session_maker, user_id: str) -> str:
    upload_id = new_id("upl")
    async with session_maker() as session:
        repo = SqlAlchemyTranscriptionRepository(session)
        await repo.create_upload_session(
            upload_id=upload_id,
            user_id=user_id,
            source_channel=SourceChannel.WEB,
            object_key=f"raw/{upload_id}.wav",
            bucket_name="voice-messages",
            content_type="audio/wav",
            expected_size_bytes=720_000,
            multipart_upload_id="mp-1",
            total_parts=1,
            idempotency_key=None,
        )
        await repo.set_upload_progress(
            upload_id=upload_id,
            uploaded_parts=1,
            uploaded_bytes=720_000,
            progress_percentage=100,
            status=UploadStatus.UPLOADED,
        )
    return upload_id


@pytest.mark.asyncio
async def test_broker_publish_failure_cancels_and_releases_reservation(session_maker) -> None:
    user_id = await _seed_user(session_maker, credits=100)
    upload_id = await _create_uploaded_session(session_maker, user_id)

    async with session_maker() as session:
        service = TranscriptionService(
            repository=SqlAlchemyTranscriptionRepository(session),
            queue_publisher=_FailingPublisher(),  # type: ignore[arg-type]
            billing=TranscriptionBillingAdapter(
                build_billing_service(session), cost_per_minute=10
            ),
        )
        with pytest.raises(RuntimeError, match="broker unavailable"):
            await service.create_transcription(
                data=CreateTranscriptionRequest(upload_id=upload_id),
                idempotency_key=None,
            )

    async with session_maker() as session:
        balance = (
            await session.execute(
                select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id)
            )
        ).scalar_one()
        assert balance.reserved_credits == 0
        assert balance.total_credits == 100
        reservations = (
            await session.execute(
                select(CreditReservationModel).where(CreditReservationModel.user_id == user_id)
            )
        ).scalars().all()
        assert reservations
        assert all(r.state != ReservationState.HELD.value for r in reservations)
        row = (
            await session.execute(
                select(TranscriptionModel).where(TranscriptionModel.user_id == user_id)
            )
        ).scalar_one()
        assert row.status.value == "canceled"


@pytest.mark.asyncio
async def test_redis_outage_fails_open_for_limiter_and_cooldown() -> None:
    dead_client = RedisClient(
        client=redis_asyncio.Redis(host="127.0.0.1", port=6399, decode_responses=True)
    )
    limiter = RedisRateLimiter(redis_client=dead_client)
    assert await limiter.hit(identity="chaos-user", window_sec=60) is None

    cooldown = RedisNotificationCooldown(client=dead_client)
    assert await cooldown.try_acquire("chaos-key", ttl_sec=60) is True
    await cooldown.release("chaos-key")  # must not raise


@pytest.mark.asyncio
async def test_settlement_failure_rolls_back_balance_and_status(session_maker) -> None:
    user_id = await _seed_user(session_maker, credits=0)
    async with session_maker() as session:
        now = datetime.now(UTC)
        plan = PlanModel(
            id=f"plan-{new_id('p')}",
            name="Chaos Plan",
            name_fa="پلن آشوب",
            tier="basic",
            credits=1000,
            price_toman=50000,
            validity_period_days=30,
            features={},
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        session.add(plan)
        await session.flush()
        transaction = create_test_transaction(
            user_id=user_id,
            plan_id=plan.id,
            amount_toman=100_000,
            credits_added=500,
            status="pending",
            payment_gateway_id="AUTH-CHAOS-1",
        )
        session.add(transaction)
        await session.commit()
        transaction_id = transaction.id

    # Chaos: the plan vanishes between initiation and settlement. The FK
    # rightly forbids deleting the row, so simulate the vanish at the
    # repository seam the settlement actually reads.
    transport = FakeZarinpalTransport(
        verify_queue=[(_load("verify_success_code_100.json"), 200)]
    )
    async with session_maker() as session:
        service = build_payment_service(session, zarinpal_adapter=_adapter(transport))

        async def _missing_plan(_plan_id: str) -> None:
            return None

        service._plan_repo.get_plan = _missing_plan  # type: ignore[method-assign]
        with pytest.raises(ValueError, match="Plan not found"):
            await service.verify_zarinpal_callback(authority="AUTH-CHAOS-1", status="OK")

    async with session_maker() as session:
        repo = build_transaction_repository(session)
        row = await repo.get_transaction(transaction_id)
        assert row is not None
        assert row.status == TransactionStatus.PENDING.value
        balance = (
            await session.execute(
                select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id)
            )
        ).scalar_one_or_none()
        assert balance is None or balance.total_credits == 0
        assert datetime.now(UTC) is not None  # sanity: clock import used
