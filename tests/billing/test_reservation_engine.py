"""Real Docker-backed behavior tests for the pre-paid reservation lifecycle.

Task 7 (Req 2) — verifies reserve -> settle -> release end-to-end against a
**real, migrated** Postgres provided by the Docker harness
(``tests/fixtures/docker_harness.py``). These are true behavior tests: they
assert persisted, observable outcomes (balance totals, reservation state,
ledger rows), never internal call counts.

Because the harness applies Alembic migrations (``upgrade heads``), these tests
also exercise the new ``0019_credit_reservations`` migration on a real schema.

Covers (Task 7 TDD checklist):
* settle-less: settling less than reserved deducts the actual and returns the rest.
* release: releasing returns the full hold with no deduction.
* double-settle / double-release idempotency: repeat transitions are no-ops.
* over-reserve rejected: reserving more than available raises.
* property invariant: available == total - reserved >= 0 across the lifecycle.
"""

from __future__ import annotations

import asyncio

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
from sootak.modules.billing.infrastructure.repositories import BillingRepository
from sootak.platform.container.billing_adapters import (
    build_billing_repository,
)


pytestmark = [pytest.mark.billing, pytest.mark.integration]


@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    """Async engine bound to the migrated, Docker-backed Postgres."""
    eng = create_async_engine(migrated_postgres_dsn, pool_size=20, max_overflow=10)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine):
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


async def _seed_user(session_maker: async_sessionmaker[AsyncSession]) -> str:
    """Persist a fresh user row and return its id (FK target for the balance)."""
    user_id = f"bale:resv-{new_id('u')}"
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


async def _balance(session_maker, user_id: str) -> CreditBalanceModel:
    async with session_maker() as session:
        return (
            await session.execute(
                select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id)
            )
        ).scalar_one()


async def _reservation_state(session_maker, reservation_id: str) -> str:
    async with session_maker() as session:
        return (
            await session.execute(
                select(CreditReservationModel.state).where(
                    CreditReservationModel.idempotency_key == reservation_id
                )
            )
        ).scalar_one()


async def test_reserve_holds_credits_and_reduces_available(session_maker) -> None:
    """Reserving 30 of 100 leaves total=100, reserved=30, available=70; row persisted held."""
    user_id = await _seed_user(session_maker)
    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, 100, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
        )
    async with session_maker() as session:
        await build_billing_repository(session).reserve(user_id, "resv-hold", 30)

    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == 100
    assert bal.reserved_credits == 30
    assert bal.total_credits - bal.reserved_credits == 70
    assert await _reservation_state(session_maker, "resv-hold") == ReservationState.HELD.value


async def test_settle_less_deducts_actual_and_returns_remainder(session_maker) -> None:
    """Reserve 30, settle 18: total=82, reserved=0, available=82; one deduction ledger row of 18."""
    user_id = await _seed_user(session_maker)
    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, 100, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
        )
    async with session_maker() as session:
        await build_billing_repository(session).reserve(user_id, "resv-settle", 30)
    async with session_maker() as session:
        await build_billing_repository(session).settle("resv-settle", 18)

    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == 82, "actual_amount (18) must be deducted from total"
    assert bal.reserved_credits == 0, "the full hold must be released on settle"
    assert bal.total_credits - bal.reserved_credits == 82

    async with session_maker() as session:
        deduction_rows = (
            await session.execute(
                select(func.count())
                .select_from(CreditLedgerModel)
                .where(
                    CreditLedgerModel.user_id == user_id,
                    CreditLedgerModel.transaction_type == "deduction",
                )
            )
        ).scalar_one()
    assert deduction_rows == 1, "settle must write exactly one deduction ledger entry"
    assert await _reservation_state(session_maker, "resv-settle") == ReservationState.SETTLED.value


async def test_release_returns_reserved_with_no_deduction(session_maker) -> None:
    """Reserve 40, release: total=100, reserved=0, available=100; no deduction ledger rows."""
    user_id = await _seed_user(session_maker)
    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, 100, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
        )
    async with session_maker() as session:
        await build_billing_repository(session).reserve(user_id, "resv-rel", 40)
    async with session_maker() as session:
        await build_billing_repository(session).release("resv-rel")

    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == 100, "release must not deduct any credits"
    assert bal.reserved_credits == 0

    async with session_maker() as session:
        deduction_rows = (
            await session.execute(
                select(func.count())
                .select_from(CreditLedgerModel)
                .where(
                    CreditLedgerModel.user_id == user_id,
                    CreditLedgerModel.transaction_type == "deduction",
                )
            )
        ).scalar_one()
    assert deduction_rows == 0, "release must not write any deduction ledger entry"
    assert await _reservation_state(session_maker, "resv-rel") == ReservationState.RELEASED.value


async def test_double_settle_is_idempotent(session_maker) -> None:
    """Settling twice deducts the actual once; the second settle is a no-op."""
    user_id = await _seed_user(session_maker)
    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, 100, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
        )
    async with session_maker() as session:
        await build_billing_repository(session).reserve(user_id, "resv-dbl", 50)
    async with session_maker() as session:
        await build_billing_repository(session).settle("resv-dbl", 20)
    async with session_maker() as session:
        await build_billing_repository(session).settle("resv-dbl", 20)  # no-op

    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == 80, "double-settle must deduct the actual amount only once"
    assert bal.reserved_credits == 0

    async with session_maker() as session:
        deduction_rows = (
            await session.execute(
                select(func.count())
                .select_from(CreditLedgerModel)
                .where(
                    CreditLedgerModel.user_id == user_id,
                    CreditLedgerModel.transaction_type == "deduction",
                )
            )
        ).scalar_one()
    assert deduction_rows == 1, "double-settle must not duplicate the deduction ledger entry"


async def test_double_release_is_idempotent(session_maker) -> None:
    """Releasing twice returns the hold once; the second release is a no-op."""
    user_id = await _seed_user(session_maker)
    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, 100, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
        )
    async with session_maker() as session:
        await build_billing_repository(session).reserve(user_id, "resv-dblrel", 40)
    async with session_maker() as session:
        await build_billing_repository(session).release("resv-dblrel")
    async with session_maker() as session:
        await build_billing_repository(session).release("resv-dblrel")  # no-op

    bal = await _balance(session_maker, user_id)
    assert bal.reserved_credits == 0, "double-release must not drive reserved negative"
    assert bal.total_credits == 100


async def test_settle_after_release_is_noop(session_maker) -> None:
    """Once released, a subsequent settle must not deduct (state guard)."""
    user_id = await _seed_user(session_maker)
    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, 100, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
        )
    async with session_maker() as session:
        await build_billing_repository(session).reserve(user_id, "resv-relthensettle", 30)
    async with session_maker() as session:
        await build_billing_repository(session).release("resv-relthensettle")
    async with session_maker() as session:
        await build_billing_repository(session).settle("resv-relthensettle", 30)  # no-op

    bal = await _balance(session_maker, user_id)
    assert bal.total_credits == 100, "settle after release must not deduct"
    assert bal.reserved_credits == 0


async def test_over_reserve_is_rejected(session_maker) -> None:
    """Reserving more than available raises and persists no reservation/hold."""
    user_id = await _seed_user(session_maker)
    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, 50, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
        )
    async with session_maker() as session:
        with pytest.raises(InsufficientCreditsError):
            await build_billing_repository(session).reserve(user_id, "resv-over", 80)

    bal = await _balance(session_maker, user_id)
    assert bal.reserved_credits == 0, "a rejected reservation must not hold any credits"

    async with session_maker() as session:
        resv_rows = (
            await session.execute(
                select(func.count())
                .select_from(CreditReservationModel)
                .where(CreditReservationModel.idempotency_key == "resv-over")
            )
        ).scalar_one()
    assert resv_rows == 0, "a rejected reservation must not persist a reservation row"


async def test_available_invariant_never_negative_across_lifecycle(session_maker) -> None:
    """Property: available == total - reserved and stays >= 0 through many operations."""
    user_id = await _seed_user(session_maker)
    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, 100, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
        )

    # A deterministic mixed sequence exercising reserve/settle/release/deduct.
    async with session_maker() as session:
        await build_billing_repository(session).reserve(user_id, "p1", 40)
    async with session_maker() as session:
        await build_billing_repository(session).reserve(user_id, "p2", 30)
    async with session_maker() as session:
        await build_billing_repository(session).settle("p1", 25)  # deduct 25, release 40
    async with session_maker() as session:
        await build_billing_repository(session).release("p2")  # release 30
    async with session_maker() as session:
        await build_billing_repository(session).reserve(user_id, "p3", 20)
    async with session_maker() as session:
        await build_billing_repository(session).settle("p3", 20)  # deduct 20, release 20

    bal = await _balance(session_maker, user_id)
    available = bal.total_credits - bal.reserved_credits
    assert bal.reserved_credits == 0
    assert bal.total_credits == 55, "100 - 25 - 20 == 55"
    assert available == 55
    assert available >= 0, "available credits invariant violated"


async def test_concurrent_reserve_same_id_holds_once(session_maker) -> None:
    """Concurrent reserves sharing one reservation id hold credits exactly once."""
    user_id = await _seed_user(session_maker)
    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, 100, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
        )

    async def reserve() -> None:
        async with session_maker() as session:
            await build_billing_repository(session).reserve(user_id, "dupe-resv", 30)

    results = await asyncio.gather(*[reserve() for _ in range(8)], return_exceptions=True)
    raised = [r for r in results if isinstance(r, Exception)]
    assert not raised, f"duplicate reservation id raised instead of no-op: {raised}"

    bal = await _balance(session_maker, user_id)
    assert bal.reserved_credits == 30, "shared reservation id must hold exactly once"

    async with session_maker() as session:
        resv_rows = (
            await session.execute(
                select(func.count())
                .select_from(CreditReservationModel)
                .where(CreditReservationModel.idempotency_key == "dupe-resv")
            )
        ).scalar_one()
    assert resv_rows == 1, "shared reservation id must persist exactly one row"
