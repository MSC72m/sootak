"""Property / invariant + concurrency suite over the full billing lifecycle.

Task 20 (Req 10.4). This suite drives **randomized interleavings** of the whole
credit lifecycle — ``add`` / ``pay`` / ``reserve`` / ``settle`` / ``release`` /
``deduct`` / ``expire`` — against a **real, migrated** Postgres provided by the
Docker harness (``tests/fixtures/docker_harness.py``) and asserts a fixed set of
global invariants that MUST hold after every mutation and after real concurrent
mutations, regardless of the exact operation order.

Invariants asserted (Req 10.4):

1. ``available == total_credits - reserved_credits`` is ALWAYS ``>= 0``.
2. ``total_credits`` is never negative (and ``reserved_credits`` never negative).
3. The credit ledger reconciles with the stored balance:
   ``total_credits == sum(additions) - sum(deductions)``.
4. Reservations are conserved: ``reserved_credits == sum(held reservations)`` and
   every reservation ends in exactly one of ``held`` / ``settled`` / ``released``
   (settled + released + held partitions the full set — nothing is lost).
5. Every mutation is idempotent by its key: replaying the same call with the same
   idempotency key / reservation id applies the effect exactly once.
6. Ids are unique: ledger ids, ledger idempotency keys, reservation ids, and
   reservation idempotency keys each have no duplicates.

Rather than a full deterministic shadow model (which the FIFO-expiry + partial
settle semantics make brittle), these are true *property* tests: the invariants
above are re-derived from the DB's own consistent sources (balance row, ledger,
reservation rows) after each randomized step, so they hold for any interleaving.

These are behavior tests (Req 10): only observable persisted state is asserted,
never internal call counts. The only randomness source is a seeded
``random.Random`` so any failure is reproducible from its parametrized seed.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import random

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from sootak.common.ids import new_id
from sootak.modules.billing.domain.entities import InsufficientCreditsError
from sootak.modules.billing.domain.enums import CreditSource, ReservationState
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditLedgerModel,
    CreditReservationModel,
)
from sootak.modules.billing.workers.scheduled_jobs import expire_credits_job
from sootak.platform.container.billing_adapters import build_billing_repository


pytestmark = [pytest.mark.billing, pytest.mark.integration, pytest.mark.concurrency]


# --------------------------------------------------------------------------- #
# Fixtures — a real engine bound to the migrated, Docker-backed Postgres.
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    """Async engine bound to the migrated, Docker-backed Postgres.

    A generous pool lets the concurrency cases open many independent sessions
    that genuinely race on the same balance row (serialized by ``FOR UPDATE``).
    """
    eng = create_async_engine(migrated_postgres_dsn, pool_size=25, max_overflow=25)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine):
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


class FixedClock:
    """Deterministic ``ClockPort`` returning a fixed instant (Req 3.5)."""

    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


# --------------------------------------------------------------------------- #
# Seed + query helpers (each opens its own short-lived session).
# --------------------------------------------------------------------------- #
async def _seed_user(session_maker: async_sessionmaker[AsyncSession]) -> str:
    """Persist a fresh user row and return its id (FK target for the balance)."""
    user_id = f"bale:prop-{new_id('u')}"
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


async def _balance_row(
    session_maker: async_sessionmaker[AsyncSession], user_id: str
) -> CreditBalanceModel:
    async with session_maker() as session:
        return (
            await session.execute(
                select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id)
            )
        ).scalar_one()


async def _available(
    session_maker: async_sessionmaker[AsyncSession], user_id: str
) -> int:
    bal = await _balance_row(session_maker, user_id)
    return bal.total_credits - bal.reserved_credits


async def _assert_invariants(
    session_maker: async_sessionmaker[AsyncSession], user_id: str
) -> None:
    """Assert the six billing invariants for ``user_id`` directly against the DB."""
    async with session_maker() as session:
        bal = (
            await session.execute(
                select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id)
            )
        ).scalar_one()

        addition_sum = (
            await session.execute(
                select(func.coalesce(func.sum(CreditLedgerModel.amount), 0)).where(
                    CreditLedgerModel.user_id == user_id,
                    CreditLedgerModel.transaction_type == "addition",
                )
            )
        ).scalar_one()
        deduction_sum = (
            await session.execute(
                select(func.coalesce(func.sum(CreditLedgerModel.amount), 0)).where(
                    CreditLedgerModel.user_id == user_id,
                    CreditLedgerModel.transaction_type == "deduction",
                )
            )
        ).scalar_one()

        held_sum = (
            await session.execute(
                select(
                    func.coalesce(func.sum(CreditReservationModel.amount_reserved), 0)
                ).where(
                    CreditReservationModel.user_id == user_id,
                    CreditReservationModel.state == ReservationState.HELD.value,
                )
            )
        ).scalar_one()

        state_counts = dict(
            (
                await session.execute(
                    select(
                        CreditReservationModel.state, func.count()
                    )
                    .where(CreditReservationModel.user_id == user_id)
                    .group_by(CreditReservationModel.state)
                )
            ).all()
        )

        ledger_ids = (
            (
                await session.execute(
                    select(CreditLedgerModel.id).where(
                        CreditLedgerModel.user_id == user_id
                    )
                )
            )
            .scalars()
            .all()
        )
        ledger_keys = (
            (
                await session.execute(
                    select(CreditLedgerModel.idempotency_key).where(
                        CreditLedgerModel.user_id == user_id
                    )
                )
            )
            .scalars()
            .all()
        )
        resv_ids = (
            (
                await session.execute(
                    select(CreditReservationModel.id).where(
                        CreditReservationModel.user_id == user_id
                    )
                )
            )
            .scalars()
            .all()
        )
        resv_keys = (
            (
                await session.execute(
                    select(CreditReservationModel.idempotency_key).where(
                        CreditReservationModel.user_id == user_id
                    )
                )
            )
            .scalars()
            .all()
        )

    # (2) total / reserved never negative.
    assert bal.total_credits >= 0, f"total_credits negative: {bal.total_credits}"
    assert bal.reserved_credits >= 0, f"reserved_credits negative: {bal.reserved_credits}"
    # (1) available == total - reserved, always >= 0.
    available = bal.total_credits - bal.reserved_credits
    assert available >= 0, f"available invariant violated: {available}"
    # (3) ledger reconciles with the stored balance.
    assert bal.total_credits == addition_sum - deduction_sum, (
        f"ledger does not reconcile: total={bal.total_credits}, "
        f"additions={addition_sum}, deductions={deduction_sum}"
    )
    # (4) reservations conserved: reserved == sum(held) and states partition the set.
    assert bal.reserved_credits == held_sum, (
        f"reserved_credits ({bal.reserved_credits}) != sum(held reservations) ({held_sum})"
    )
    allowed_states = {
        ReservationState.HELD.value,
        ReservationState.SETTLED.value,
        ReservationState.RELEASED.value,
    }
    assert set(state_counts).issubset(allowed_states), (
        f"reservation in unexpected state: {set(state_counts) - allowed_states}"
    )
    # (6) unique ids / idempotency keys.
    assert len(ledger_ids) == len(set(ledger_ids)), "duplicate ledger ids"
    assert len(ledger_keys) == len(set(ledger_keys)), "duplicate ledger idempotency keys"
    assert len(resv_ids) == len(set(resv_ids)), "duplicate reservation ids"
    assert len(resv_keys) == len(set(resv_keys)), "duplicate reservation idempotency keys"


# --------------------------------------------------------------------------- #
# Single-mutation helpers used by the randomized driver.
# --------------------------------------------------------------------------- #
async def _pay(session_maker, user_id: str, amount: int, key: str) -> None:
    """A completed top-up payment: grants credits via the ledger (TOP_UP)."""
    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, amount, CreditSource.TOP_UP, key, None, key
        )


async def _add(session_maker, user_id: str, amount: int, key: str) -> None:
    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, amount, CreditSource.WELCOME, None, None, key
        )


async def _reserve(session_maker, user_id: str, rid: str, amount: int) -> bool:
    """Reserve credits; returns True if held, False if rejected (insufficient)."""
    async with session_maker() as session:
        try:
            await build_billing_repository(session).reserve(user_id, rid, amount)
        except InsufficientCreditsError:
            return False
    return True


async def _settle(session_maker, rid: str, actual: int) -> None:
    async with session_maker() as session:
        await build_billing_repository(session).settle(rid, actual)


async def _release(session_maker, rid: str) -> None:
    async with session_maker() as session:
        await build_billing_repository(session).release(rid)


async def _deduct(session_maker, user_id: str, amount: int, key: str) -> bool:
    async with session_maker() as session:
        try:
            await build_billing_repository(session).deduct_credits(
                user_id, amount, "transcription", key
            )
        except InsufficientCreditsError:
            return False
    return True


# --------------------------------------------------------------------------- #
# (1)-(4),(6) Randomized sequential interleavings.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("seed", [1, 7, 13, 42, 101])
async def test_randomized_lifecycle_preserves_invariants(session_maker, seed: int) -> None:
    """Randomized add/pay/reserve/settle/release/deduct sequence keeps all invariants.

    After every single mutation the six invariants are re-derived from the DB and
    asserted, so a violation is caught at the exact step that introduced it.
    """
    rng = random.Random(seed)
    user_id = await _seed_user(session_maker)
    await _pay(session_maker, user_id, 500, f"seed-{user_id}")
    await _assert_invariants(session_maker, user_id)

    held: dict[str, int] = {}

    for counter in range(1, 71):
        op = rng.choice(["pay", "add", "reserve", "settle", "release", "deduct"])

        if op == "pay":
            await _pay(session_maker, user_id, rng.randint(10, 200), f"pay-{user_id}-{counter}")
        elif op == "add":
            await _add(session_maker, user_id, rng.randint(10, 200), f"add-{user_id}-{counter}")
        elif op == "reserve":
            available = await _available(session_maker, user_id)
            # Deliberately sometimes exceed available to exercise rejection.
            amount = rng.randint(1, max(1, available + 50))
            rid = f"resv-{user_id}-{counter}"
            if await _reserve(session_maker, user_id, rid, amount):
                held[rid] = amount
        elif op == "settle" and held:
            rid, amount = rng.choice(list(held.items()))
            await _settle(session_maker, rid, rng.randint(0, amount))
            del held[rid]
        elif op == "release" and held:
            rid = rng.choice(list(held))
            await _release(session_maker, rid)
            del held[rid]
        elif op == "deduct":
            available = await _available(session_maker, user_id)
            amount = rng.randint(1, max(1, available + 50))
            await _deduct(session_maker, user_id, amount, f"ded-{user_id}-{counter}")

        await _assert_invariants(session_maker, user_id)

    # Final reservation conservation: reserved must equal the still-held amount.
    bal = await _balance_row(session_maker, user_id)
    assert bal.reserved_credits == sum(held.values()), (
        f"final reserved ({bal.reserved_credits}) != sum(held) ({sum(held.values())})"
    )


# --------------------------------------------------------------------------- #
# (5) Idempotency — every mutation replayed by its key is a no-op.
# --------------------------------------------------------------------------- #
async def test_every_mutation_is_idempotent_by_its_key(session_maker) -> None:
    """Replaying add/pay/deduct/reserve/settle/release by key applies exactly once."""
    user_id = await _seed_user(session_maker)

    # add + pay: repeated key credits once.
    await _add(session_maker, user_id, 300, f"add-{user_id}")
    await _add(session_maker, user_id, 300, f"add-{user_id}")  # replay
    await _pay(session_maker, user_id, 200, f"pay-{user_id}")
    await _pay(session_maker, user_id, 200, f"pay-{user_id}")  # replay
    bal = await _balance_row(session_maker, user_id)
    assert bal.total_credits == 500, f"add/pay not idempotent: total={bal.total_credits}"

    # deduct: repeated key deducts once.
    await _deduct(session_maker, user_id, 100, f"ded-{user_id}")
    await _deduct(session_maker, user_id, 100, f"ded-{user_id}")  # replay
    bal = await _balance_row(session_maker, user_id)
    assert bal.total_credits == 400, f"deduct not idempotent: total={bal.total_credits}"

    # reserve: repeated id holds once.
    await _reserve(session_maker, user_id, f"resv-{user_id}", 120)
    await _reserve(session_maker, user_id, f"resv-{user_id}", 120)  # replay
    bal = await _balance_row(session_maker, user_id)
    assert bal.reserved_credits == 120, f"reserve not idempotent: reserved={bal.reserved_credits}"

    # settle: repeated settle deducts the actual once and releases the hold once.
    await _settle(session_maker, f"resv-{user_id}", 50)
    await _settle(session_maker, f"resv-{user_id}", 50)  # replay
    bal = await _balance_row(session_maker, user_id)
    assert bal.total_credits == 350, f"settle not idempotent: total={bal.total_credits}"
    assert bal.reserved_credits == 0, f"settle left a hold: reserved={bal.reserved_credits}"

    # release: repeated release returns the hold once.
    await _reserve(session_maker, user_id, f"resv2-{user_id}", 90)
    await _release(session_maker, f"resv2-{user_id}")
    await _release(session_maker, f"resv2-{user_id}")  # replay
    bal = await _balance_row(session_maker, user_id)
    assert bal.reserved_credits == 0, f"release not idempotent: reserved={bal.reserved_credits}"
    assert bal.total_credits == 350, "release must not deduct"

    # A single deduction ledger row exists per distinct deduction key (unique keys).
    async with session_maker() as session:
        ded_key_rows = (
            await session.execute(
                select(func.count()).select_from(CreditLedgerModel).where(
                    CreditLedgerModel.user_id == user_id,
                    CreditLedgerModel.idempotency_key == f"ded-{user_id}",
                )
            )
        ).scalar_one()
    assert ded_key_rows == 1, "duplicate deduction ledger row for one key"

    await _assert_invariants(session_maker, user_id)


# --------------------------------------------------------------------------- #
# expiration — clock-driven expiry preserves the invariants.
# --------------------------------------------------------------------------- #
async def test_expiration_preserves_invariants(session_maker) -> None:
    """FIFO expiry reduces the balance, writes a compensating ledger, keeps invariants."""
    user_id = await _seed_user(session_maker)
    base = datetime.now(UTC)
    soon = base + timedelta(days=10)
    later = base + timedelta(days=90)

    async with session_maker() as session:
        repo = build_billing_repository(session)
        await repo.add_credits(user_id, 100, CreditSource.WELCOME, None, soon, f"exp-a-{user_id}")
        await repo.add_credits(user_id, 200, CreditSource.TOP_UP, None, later, f"exp-b-{user_id}")

    await _assert_invariants(session_maker, user_id)
    before = await _balance_row(session_maker, user_id)
    assert before.total_credits == 300

    # Advance the clock past the earliest bucket only: 100 must expire, 200 survive.
    async with session_maker() as session:
        await expire_credits_job(session, clock=FixedClock(base + timedelta(days=20)))

    after = await _balance_row(session_maker, user_id)
    assert after.total_credits == 200, "expired bucket must leave the balance"
    await _assert_invariants(session_maker, user_id)

    # Advance past everything: the remaining bucket expires; balance reconciles at 0.
    async with session_maker() as session:
        await expire_credits_job(session, clock=FixedClock(base + timedelta(days=120)))

    after = await _balance_row(session_maker, user_id)
    assert after.total_credits == 0, "all past-due buckets must expire"
    await _assert_invariants(session_maker, user_id)


async def test_expiration_never_touches_reserved_credits(session_maker) -> None:
    """Expiry may not drive available negative even when a hold is outstanding."""
    user_id = await _seed_user(session_maker)
    base = datetime.now(UTC)
    past_ish = base + timedelta(days=5)

    async with session_maker() as session:
        repo = build_billing_repository(session)
        await repo.add_credits(user_id, 100, CreditSource.TOP_UP, None, past_ish, f"exp-r-{user_id}")
    async with session_maker() as session:
        await build_billing_repository(session).reserve(user_id, f"resv-{user_id}", 80)

    await _assert_invariants(session_maker, user_id)

    # Everything is past-due, but 80 is reserved; expiry can only take available (20).
    async with session_maker() as session:
        await expire_credits_job(session, clock=FixedClock(base + timedelta(days=10)))

    bal = await _balance_row(session_maker, user_id)
    assert bal.reserved_credits == 80, "expiry must not release a hold"
    assert bal.total_credits - bal.reserved_credits >= 0, "expiry drove available negative"
    await _assert_invariants(session_maker, user_id)


# --------------------------------------------------------------------------- #
# Concurrency — real concurrent tasks racing on the same balance row.
# --------------------------------------------------------------------------- #
async def test_concurrent_interleavings_preserve_invariants(session_maker) -> None:
    """Many real concurrent add/reserve/deduct tasks keep every invariant intact.

    Duplicate idempotency keys / reservation ids are fired concurrently to prove
    exactly-once application and id uniqueness under a genuine race.
    """
    user_id = await _seed_user(session_maker)
    await _pay(session_maker, user_id, 100_000, f"seed-{user_id}")

    tasks = []
    # Unique adds — each must land exactly once.
    tasks += [_add(session_maker, user_id, 50, f"c-add-{i}") for i in range(20)]
    # Concurrent duplicate-key adds — must collapse to a single application.
    tasks += [_pay(session_maker, user_id, 100, f"c-dup-add-{user_id}") for _ in range(10)]
    # Unique reserves — plenty of funding so all hold.
    tasks += [_reserve(session_maker, user_id, f"c-resv-{i}", 30) for i in range(15)]
    # Concurrent duplicate reservation id — must hold exactly once.
    tasks += [_reserve(session_maker, user_id, f"c-dup-resv-{user_id}", 40) for _ in range(8)]
    # Unique deducts.
    tasks += [_deduct(session_maker, user_id, 20, f"c-ded-{i}") for i in range(15)]

    rng = random.Random(2024)
    rng.shuffle(tasks)
    results = await asyncio.gather(*tasks, return_exceptions=True)

    raised = [r for r in results if isinstance(r, Exception)]
    assert not raised, f"a concurrent op raised instead of no-op/reject: {raised}"

    await _assert_invariants(session_maker, user_id)

    # Duplicate-key operations applied exactly once.
    async with session_maker() as session:
        dup_add_rows = (
            await session.execute(
                select(func.count()).select_from(CreditLedgerModel).where(
                    CreditLedgerModel.idempotency_key == f"c-dup-add-{user_id}"
                )
            )
        ).scalar_one()
        dup_resv_rows = (
            await session.execute(
                select(func.count()).select_from(CreditReservationModel).where(
                    CreditReservationModel.idempotency_key == f"c-dup-resv-{user_id}"
                )
            )
        ).scalar_one()
    assert dup_add_rows == 1, f"duplicate-key add applied {dup_add_rows} times, expected 1"
    assert dup_resv_rows == 1, f"duplicate reservation id held {dup_resv_rows} times, expected 1"


async def test_concurrent_deducts_never_oversell(session_maker) -> None:
    """20 concurrent 20-credit deducts on a 100 balance settle exactly, never negative."""
    user_id = await _seed_user(session_maker)
    await _pay(session_maker, user_id, 100, f"seed-{user_id}")

    results = await asyncio.gather(
        *[_deduct(session_maker, user_id, 20, f"os-ded-{i}") for i in range(20)],
        return_exceptions=True,
    )
    raised = [r for r in results if isinstance(r, Exception)]
    assert not raised, f"deduction raised under concurrency: {raised}"

    succeeded = sum(1 for r in results if r is True)
    bal = await _balance_row(session_maker, user_id)
    assert bal.total_credits >= 0, f"balance went negative: {bal.total_credits}"
    assert succeeded == 5, f"expected exactly 5 deductions to win, got {succeeded}"
    assert bal.total_credits == 0, f"exactly 100 credits should be consumed, total={bal.total_credits}"
    await _assert_invariants(session_maker, user_id)


async def test_concurrent_settle_and_release_transition_once(session_maker) -> None:
    """A held reservation raced by concurrent settle+release resolves exactly once."""
    user_id = await _seed_user(session_maker)
    await _pay(session_maker, user_id, 1000, f"seed-{user_id}")
    rid = f"race-resv-{user_id}"
    await _reserve(session_maker, user_id, rid, 200)

    # Fire concurrent settle(120) and release against the same held reservation.
    results = await asyncio.gather(
        _settle(session_maker, rid, 120),
        _release(session_maker, rid),
        _settle(session_maker, rid, 120),
        _release(session_maker, rid),
        return_exceptions=True,
    )
    raised = [r for r in results if isinstance(r, Exception)]
    assert not raised, f"settle/release race raised: {raised}"

    # The hold is returned exactly once (reserved back to 0) and, depending on
    # which transition won, at most one deduction of 120 was applied.
    bal = await _balance_row(session_maker, user_id)
    assert bal.reserved_credits == 0, "the hold must be returned exactly once"
    assert bal.total_credits in (880, 1000), (
        f"settle/release must resolve to one terminal state, total={bal.total_credits}"
    )

    async with session_maker() as session:
        state = (
            await session.execute(
                select(CreditReservationModel.state).where(
                    CreditReservationModel.idempotency_key == rid
                )
            )
        ).scalar_one()
    assert state in (ReservationState.SETTLED.value, ReservationState.RELEASED.value)
    await _assert_invariants(session_maker, user_id)
