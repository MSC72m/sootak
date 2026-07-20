"""Real Docker-backed behavior tests for FIFO credit expiration (Task 8 / Req 3).

Verifies the FIFO expiration engine end-to-end against a **real, migrated**
Postgres provided by the Docker harness (``tests/fixtures/docker_harness.py``).
These are true behavior tests: they assert persisted, observable outcomes
(expiration-bucket rows, balance totals, ledger rows), never internal call
counts. Time is supplied through an injected ``ClockPort`` so the
scheduled-expiry behaviour is deterministic (Req 3.5).

Covers (Task 8 TDD checklist):
* FIFO order draw-down: a deduction consumes the earliest-expiring bucket first.
* Expired buckets are excluded from live-bucket queries / available balance.
* Scheduled expiry (clock-driven) zeroes past-due buckets, reduces the balance,
  and writes a compensating ``expiration`` ledger entry so ledger == balance.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from sootak.common.ids import new_id
from sootak.modules.billing.domain.enums import CreditSource
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditExpirationModel,
    CreditLedgerModel,
)
from sootak.modules.billing.infrastructure.repositories import BillingRepository
from sootak.modules.billing.workers.scheduled_jobs import expire_credits_job
from sootak.platform.container.billing_adapters import (
    build_billing_repository,
)


pytestmark = [pytest.mark.billing, pytest.mark.integration]


class FixedClock:
    """Deterministic ``ClockPort`` returning a fixed instant."""

    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    """Async engine bound to the migrated, Docker-backed Postgres."""
    eng = create_async_engine(migrated_postgres_dsn, pool_size=10, max_overflow=10)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine):
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


async def _seed_user(session_maker: async_sessionmaker[AsyncSession]) -> str:
    """Persist a fresh user row and return its id (FK target for balances)."""
    user_id = f"bale:exp-{new_id('u')}"
    async with session_maker() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, preferred_language, is_active, "
                "welcome_credits_granted) VALUES (:id, 'fa', true, false)"
            ),
            {"id": user_id},
        )
        await session.commit()
    return user_id


async def _live_buckets(session_maker, user_id: str) -> list[CreditExpirationModel]:
    async with session_maker() as session:
        rows = (
            (
                await session.execute(
                    select(CreditExpirationModel)
                    .where(CreditExpirationModel.user_id == user_id)
                    .order_by(CreditExpirationModel.expires_at.asc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)


async def _balance(session_maker, user_id: str) -> CreditBalanceModel:
    async with session_maker() as session:
        return (
            await session.execute(
                select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id)
            )
        ).scalar_one()


async def _expiration_ledger(session_maker, user_id: str) -> list[CreditLedgerModel]:
    async with session_maker() as session:
        rows = (
            (
                await session.execute(
                    select(CreditLedgerModel).where(
                        CreditLedgerModel.user_id == user_id,
                        CreditLedgerModel.source == CreditSource.EXPIRATION.value,
                    )
                )
            )
            .scalars()
            .all()
        )
        return list(rows)


async def test_fifo_deduct_draws_down_earliest_expiring_bucket_first(session_maker) -> None:
    """A deduction must consume the earliest-expiring live bucket first (FIFO)."""
    user_id = await _seed_user(session_maker)
    soon = datetime.now(UTC) + timedelta(days=5)
    later = datetime.now(UTC) + timedelta(days=30)

    async with session_maker() as session:
        repo = build_billing_repository(session)
        await repo.add_credits(user_id, 100, CreditSource.WELCOME, None, soon, "exp-fifo-soon")
        await repo.add_credits(user_id, 200, CreditSource.TOP_UP, None, later, "exp-fifo-later")

    async with session_maker() as session:
        repo = build_billing_repository(session)
        balance = await repo.deduct_credits(user_id, 120, "transcription", "exp-fifo-deduct")

    buckets = await _live_buckets(session_maker, user_id)
    # The soon bucket (100) is fully drained and dropped; only the later bucket remains at 180.
    assert len(buckets) == 1, "earliest bucket should be drained and removed"
    assert buckets[0].expires_at == later
    assert buckets[0].credits == 180, "later bucket should be reduced by the remainder (20)"
    assert balance.total_credits == 180
    live_sum = sum(b.credits for b in buckets)
    assert live_sum == balance.total_credits, "sum(live buckets) must reconcile with total_credits"


async def test_get_credit_expirations_excludes_expired_buckets(session_maker) -> None:
    """Buckets flagged expired must be excluded from the live-bucket query."""
    user_id = await _seed_user(session_maker)
    soon = datetime.now(UTC) + timedelta(days=5)
    later = datetime.now(UTC) + timedelta(days=30)

    async with session_maker() as session:
        repo = build_billing_repository(session)
        await repo.add_credits(user_id, 100, CreditSource.WELCOME, None, soon, "exp-excl-a")
        await repo.add_credits(user_id, 200, CreditSource.TOP_UP, None, later, "exp-excl-b")

    # Flag the earliest bucket as expired directly.
    async with session_maker() as session:
        row = (
            await session.execute(
                select(CreditExpirationModel).where(
                    CreditExpirationModel.user_id == user_id,
                    CreditExpirationModel.expires_at == soon,
                )
            )
        ).scalar_one()
        row.is_expired = True
        await session.commit()

    async with session_maker() as session:
        repo = build_billing_repository(session)
        live = await repo.get_credit_expirations(user_id)

    assert len(live) == 1, "expired bucket must be excluded from live buckets"
    assert live[0].expires_at == later


async def test_scheduled_expiry_reduces_balance_and_writes_ledger(session_maker) -> None:
    """Clock-driven expiry zeroes past-due buckets, reduces balance, writes ledger."""
    user_id = await _seed_user(session_maker)
    base = datetime.now(UTC)
    past = base - timedelta(days=1)
    future = base + timedelta(days=30)

    async with session_maker() as session:
        repo = build_billing_repository(session)
        # A bucket that is already past its expiry, and one still live.
        await repo.add_credits(user_id, 100, CreditSource.WELCOME, None, past, "exp-job-past")
        await repo.add_credits(user_id, 200, CreditSource.TOP_UP, None, future, "exp-job-future")

    before = await _balance(session_maker, user_id)
    assert before.total_credits == 300

    # Run the scheduled job with a clock fixed at "now" (past bucket is due).
    async with session_maker() as session:
        result = await expire_credits_job(session, clock=FixedClock(base))

    assert result["status"] == "success"
    assert result["expired_count"] == 1
    assert result["expired_credits"] == 100

    after = await _balance(session_maker, user_id)
    assert after.total_credits == 200, "balance must drop by the expired amount"

    ledger = await _expiration_ledger(session_maker, user_id)
    assert len(ledger) == 1, "a compensating expiration ledger entry must be written"
    assert ledger[0].transaction_type == "deduction"
    assert ledger[0].amount == 100
    assert ledger[0].balance_after == 200

    # Live buckets reconcile with the reduced balance.
    live = [
        b
        for b in await _live_buckets(session_maker, user_id)
        if not b.is_expired and b.credits > 0
    ]
    assert sum(b.credits for b in live) == after.total_credits == 200


async def test_scheduled_expiry_is_clock_driven_and_leaves_future_untouched(session_maker) -> None:
    """With the clock set before expiry, no bucket is expired (determinism via ClockPort)."""
    user_id = await _seed_user(session_maker)
    base = datetime.now(UTC)
    expires = base + timedelta(days=10)

    async with session_maker() as session:
        repo = build_billing_repository(session)
        await repo.add_credits(user_id, 150, CreditSource.TOP_UP, None, expires, "exp-clock-a")

    # Clock is 5 days before expiry -> nothing due.
    async with session_maker() as session:
        early = await expire_credits_job(session, clock=FixedClock(base + timedelta(days=5)))
    assert early["expired_count"] == 0
    assert (await _balance(session_maker, user_id)).total_credits == 150
    assert await _expiration_ledger(session_maker, user_id) == []

    # Advance the clock past expiry -> the bucket is now due and expires.
    async with session_maker() as session:
        late = await expire_credits_job(session, clock=FixedClock(base + timedelta(days=11)))
    assert late["expired_count"] == 1
    assert late["expired_credits"] == 150
    assert (await _balance(session_maker, user_id)).total_credits == 0
    assert len(await _expiration_ledger(session_maker, user_id)) == 1
