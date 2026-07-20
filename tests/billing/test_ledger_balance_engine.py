"""Real Docker-backed behavior tests for the atomic credit ledger + balance engine.

Task 6 (Req 1) — verifies the concurrency-safe, atomic credit ledger/balance
engine end-to-end against a **real, migrated** Postgres provided by the Docker
harness (``tests/fixtures/docker_harness.py``). These are true behavior tests:
they assert persisted, observable outcomes (row totals, ledger sums, exactly-once
application), never internal call counts.

Covers the Task 6 invariants:
* 50+ concurrent deductions on a small balance settle exactly, never negative,
  and apply exactly-once (BUG-02).
* A repeated idempotency key applies its effect exactly once (BUG-02 / BUG-03).
* The ledger sum reconciles with the stored balance after a mixed sequence of
  additions and deductions (Req 1.5 — ledger/balance reconciliation).

The harness applies Alembic migrations (``upgrade heads``), so these tests also
exercise the new ``0018_credit_balance_version`` migration (``version`` column +
``credit_balances_available_check`` constraint) on a real schema.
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
from sootak.modules.billing.domain.enums import CreditSource
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    CreditLedgerModel,
)
from sootak.modules.billing.infrastructure.repositories import BillingRepository
from sootak.platform.container.billing_adapters import (
    build_billing_repository,
)


pytestmark = [pytest.mark.billing, pytest.mark.integration, pytest.mark.concurrency]


@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    """Async engine bound to the migrated, Docker-backed Postgres.

    A real connection pool is used (not a single shared connection) so the
    concurrency tests can open genuinely independent transactions that contend
    for the same balance row via ``SELECT ... FOR UPDATE``.
    """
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
    user_id = f"bale:ledger-{new_id('u')}"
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


async def _total_credits(session_maker: async_sessionmaker[AsyncSession], user_id: str) -> int:
    async with session_maker() as session:
        return (
            await session.execute(
                select(CreditBalanceModel.total_credits).where(
                    CreditBalanceModel.user_id == user_id
                )
            )
        ).scalar_one()


async def test_ledger_engine_50_concurrent_deductions_exactly_once_and_non_negative(
    session_maker,
) -> None:
    """50 concurrent 1-credit deductions on a 30-credit balance settle exactly.

    Correct outcome: exactly 30 deductions succeed, 20 fail with
    InsufficientCreditsError, final total == 0, balance never negative, and the
    number of deduction ledger rows equals the number of successes (exactly-once).
    """
    user_id = await _seed_user(session_maker)

    async with session_maker() as session:
        await build_billing_repository(session).add_credits(
            user_id, 30, CreditSource.TOP_UP, None, None, "seed-30"
        )

    async def deduct(i: int) -> bool:
        async with session_maker() as session:
            try:
                await build_billing_repository(session).deduct_credits(
                    user_id, 1, "transcription", f"dedu-{i}"
                )
            except InsufficientCreditsError:
                return False
            else:
                return True

    results = await asyncio.gather(*[deduct(i) for i in range(50)], return_exceptions=True)

    raised = [r for r in results if isinstance(r, Exception)]
    assert not raised, f"deductions raised unexpectedly (no serialization): {raised}"

    succeeded = sum(1 for r in results if r is True)
    total = await _total_credits(session_maker, user_id)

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

    assert total >= 0, f"balance went negative under concurrency: {total}"
    assert succeeded == 30, f"expected exactly 30 successful deductions, got {succeeded}"
    assert total == 0, f"lost update under concurrency: final total={total} (expected 0)"
    assert deduction_rows == 30, (
        f"exactly-once violated: {deduction_rows} deduction ledger rows for 30 successes"
    )


async def test_ledger_engine_idempotent_add_applies_once_under_concurrency(
    session_maker,
) -> None:
    """Concurrent adds sharing one idempotency key credit the balance exactly once."""
    user_id = await _seed_user(session_maker)

    async def add() -> None:
        async with session_maker() as session:
            await build_billing_repository(session).add_credits(
                user_id, 50, CreditSource.TOP_UP, None, None, "dupe-add-key"
            )

    results = await asyncio.gather(*[add() for _ in range(8)], return_exceptions=True)
    raised = [r for r in results if isinstance(r, Exception)]
    assert not raised, f"duplicate idempotency key raised instead of no-op: {raised}"

    async with session_maker() as session:
        ledger_rows = (
            await session.execute(
                select(func.count())
                .select_from(CreditLedgerModel)
                .where(CreditLedgerModel.idempotency_key == "dupe-add-key")
            )
        ).scalar_one()
    total = await _total_credits(session_maker, user_id)

    assert ledger_rows == 1, f"idempotency key applied {ledger_rows} times (expected 1)"
    assert total == 50, f"credited more than once under concurrency: total={total}"


async def test_ledger_sum_reconciles_with_stored_balance(session_maker) -> None:
    """Property: sum(additions) - sum(deductions) in the ledger == stored balance.

    Runs a deterministic mixed sequence of additions and deductions and asserts
    the append-only ledger reconciles exactly with the stored balance, and that
    available credits never went negative.
    """
    user_id = await _seed_user(session_maker)

    # A mixed, deterministic sequence of add/deduct operations.
    operations = [
        ("add", 100),
        ("deduct", 30),
        ("add", 50),
        ("deduct", 45),
        ("deduct", 20),
        ("add", 25),
        ("deduct", 60),
        ("add", 10),
    ]

    for idx, (kind, amount) in enumerate(operations):
        async with session_maker() as session:
            repo = build_billing_repository(session)
            if kind == "add":
                await repo.add_credits(
                    user_id, amount, CreditSource.TOP_UP, None, None, f"prop-add-{idx}"
                )
            else:
                await repo.deduct_credits(user_id, amount, "transcription", f"prop-ded-{idx}")

    async with session_maker() as session:
        additions = (
            await session.execute(
                select(func.coalesce(func.sum(CreditLedgerModel.amount), 0)).where(
                    CreditLedgerModel.user_id == user_id,
                    CreditLedgerModel.transaction_type == "addition",
                )
            )
        ).scalar_one()
        deductions = (
            await session.execute(
                select(func.coalesce(func.sum(CreditLedgerModel.amount), 0)).where(
                    CreditLedgerModel.user_id == user_id,
                    CreditLedgerModel.transaction_type == "deduction",
                )
            )
        ).scalar_one()
        balance_row = (
            await session.execute(
                select(CreditBalanceModel).where(CreditBalanceModel.user_id == user_id)
            )
        ).scalar_one()

    ledger_sum = additions - deductions
    assert ledger_sum == balance_row.total_credits, (
        f"ledger desync: ledger_sum={ledger_sum} but total_credits={balance_row.total_credits}"
    )
    assert balance_row.total_credits - balance_row.reserved_credits >= 0, (
        "available credits invariant violated (went negative)"
    )
    # Every successful mutation bumped the optimistic-concurrency version.
    assert balance_row.version >= 1, "version column was not incremented on mutations"
