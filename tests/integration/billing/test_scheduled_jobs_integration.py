"""Integration tests for scheduled billing jobs (real migrated Postgres).

Covers expire_subscriptions_job (active -> grace -> expired),
cleanup_expired_tokens_job, and send_expiration_warnings_job publishing —
the cron paths that previously had no coverage.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.modules.billing.domain.enums import SubscriptionStatus
from sootak.modules.billing.infrastructure.models import (
    PlanModel,
    SubscriptionModel as BillingSubscriptionModel,
)
from sootak.modules.billing.workers import scheduled_jobs
from sootak.modules.transcription.infrastructure.models import UserModel


pytestmark = pytest.mark.integration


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


async def _seed_user(session: AsyncSession, user_id: str) -> None:
    session.add(UserModel(id=user_id, preferred_language="fa"))
    await session.flush()


async def _seed_plan(session: AsyncSession, plan_id: str) -> None:
    session.add(
        PlanModel(
            id=plan_id,
            name="basic",
            name_fa="پایه",
            tier="basic",
            credits=1000,
            price_toman=50000,
            validity_period_days=30,
            features={},
        )
    )
    await session.flush()


@pytest.mark.asyncio
async def test_expire_subscriptions_moves_active_to_grace_then_expired(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    async with session_maker() as session:
        await _seed_user(session, "bale:sched-user-1")
        await _seed_plan(session, "plan-sched-1")
        session.add(
            BillingSubscriptionModel(
                id="sub-sched-1",
                user_id="bale:sched-user-1",
                plan_id="plan-sched-1",
                status=SubscriptionStatus.ACTIVE.value,
                started_at=now - timedelta(days=31),
                expires_at=now - timedelta(days=1),
            )
        )
        session.add(
            BillingSubscriptionModel(
                id="sub-sched-2",
                user_id="bale:sched-user-1",
                plan_id="plan-sched-1",
                status=SubscriptionStatus.GRACE_PERIOD.value,
                started_at=now - timedelta(days=40),
                expires_at=now - timedelta(days=10),
                grace_period_until=now - timedelta(days=1),
            )
        )
        await session.commit()

    async with session_maker() as session:
        result = await scheduled_jobs.expire_subscriptions_job(session)
    assert result["status"] == "success"
    assert result["moved_to_grace_period"] == 1
    assert result["moved_to_expired"] == 1

    async with session_maker() as session:
        sub1 = await session.get(BillingSubscriptionModel, "sub-sched-1")
        sub2 = await session.get(BillingSubscriptionModel, "sub-sched-2")
        assert sub1 is not None
        assert sub1.status == SubscriptionStatus.GRACE_PERIOD.value
        assert sub1.grace_period_until is not None
        assert sub1.grace_period_until > now
        assert sub2 is not None
        assert sub2.status == SubscriptionStatus.EXPIRED.value


@pytest.mark.asyncio
async def test_cleanup_expired_tokens_deletes_only_expired(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    from sootak.modules.billing.infrastructure.models import AuthTokenModel

    now = datetime.now(UTC)
    async with session_maker() as session:
        await _seed_user(session, "bale:sched-user-2")
        session.add(
            AuthTokenModel(
                id="tok-expired-1",
                token_hash="expired-hash-1",
                user_id="bale:sched-user-2",
                expires_at=now - timedelta(hours=1),
            )
        )
        session.add(
            AuthTokenModel(
                id="tok-valid-1",
                token_hash="valid-hash-1",
                user_id="bale:sched-user-2",
                expires_at=now + timedelta(hours=1),
            )
        )
        await session.commit()

    async with session_maker() as session:
        result = await scheduled_jobs.cleanup_expired_tokens_job(session)
    assert result["status"] == "success"
    assert result["deleted_count"] == 1

    async with session_maker() as session:
        remaining = (await session.execute(select(AuthTokenModel.token_hash))).scalars().all()
        # The harness DB is shared across tests: assert on our own rows only.
        assert "valid-hash-1" in remaining
        assert "expired-hash-1" not in remaining


@pytest.mark.asyncio
async def test_send_expiration_warnings_publishes_for_expiring_credits(
    session_maker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    from sootak.modules.billing.infrastructure.models import CreditExpirationModel

    now = datetime.now(UTC)
    published: list[dict[str, object]] = []

    async def _capture(notification: dict[str, object]) -> None:
        published.append(notification)

    monkeypatch.setattr(scheduled_jobs, "_publish_notification", _capture)

    async with session_maker() as session:
        await _seed_user(session, "bale:sched-user-3")
        session.add(
            CreditExpirationModel(
                id="exp-sched-1d",
                user_id="bale:sched-user-3",
                credits=50,
                expires_at=now + timedelta(hours=12),
                source="welcome",
                is_expired=False,
            )
        )
        session.add(
            CreditExpirationModel(
                id="exp-sched-7d",
                user_id="bale:sched-user-3",
                credits=30,
                expires_at=now + timedelta(days=6, hours=12),
                source="welcome",
                is_expired=False,
            )
        )
        await session.commit()

    async with session_maker() as session:
        result = await scheduled_jobs.send_expiration_warnings_job(session)
    assert result["status"] == "success"
    assert result["warnings_sent"] == 2
    assert {p.get("expiring_credits") for p in published} == {30, 50}
    assert all(p.get("user_id") == "bale:sched-user-3" for p in published)
