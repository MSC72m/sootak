"""Regression tests for atomic, concurrency-safe balance mutations.

Covers:
* BUG-02 — no row-lock/versioning + mid-op commits on read-modify-write -> lost updates / negative.
* BUG-03 — non-atomic idempotency check-then-insert -> duplicate apply or unhandled IntegrityError.

See docs/billing/bug-inventory-v1.md.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from sootak.modules.billing.domain.entities import InsufficientCreditsError
from sootak.modules.billing.domain.enums import CreditSource
from sootak.modules.billing.infrastructure.models import CreditBalanceModel, CreditLedgerModel
from sootak.platform.container.billing_adapters import (
    build_billing_repository,
)
from tests.billing.regressions.conftest import read_source, seed_user


pytestmark = [pytest.mark.billing, pytest.mark.concurrency]


def test_bug02_repository_uses_row_locking_or_versioning() -> None:
    """BUG-02: balance mutations must serialize via FOR UPDATE, a version column, or atomic UPDATE."""
    repo_src = read_source("modules/billing/infrastructure/repositories.py")
    model_src = read_source("modules/billing/infrastructure/models.py")

    has_row_lock = "with_for_update" in repo_src
    has_version = "version" in model_src.lower()
    # An atomic conditional update would subtract in-SQL rather than writing a Python-computed total.
    has_atomic_update = "total_credits=CreditBalanceModel.total_credits" in repo_src.replace(" ", "")

    assert has_row_lock or has_version or has_atomic_update, (
        "add_credits/deduct_credits use read-modify-write with no SELECT ... FOR UPDATE, "
        "no `version` column, and no atomic conditional UPDATE -> lost updates under concurrency"
    )


async def test_bug02_concurrent_deductions_never_lose_updates_or_go_negative(
    regression_concurrency_engine,
) -> None:
    """BUG-02 (behavior): 10 concurrent 20-credit deductions on a 100 balance settle exactly.

    Correct outcome: exactly 5 deductions succeed, final total_credits == 0, never negative.
    """
    engine = regression_concurrency_engine
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id = f"bale:conc-{uuid.uuid4().hex[:12]}"

    async with maker() as s:
        await seed_user(s, user_id)
        await build_billing_repository(s).add_credits(
            user_id, 100, CreditSource.TOP_UP, None, None, f"seed-{user_id}"
        )

    async def deduct(i: int) -> bool:
        async with maker() as s:
            try:
                await build_billing_repository(s).deduct_credits(
                    user_id, 20, "transcription", f"k-{user_id}-{i}"
                )
                return True
            except InsufficientCreditsError:
                return False

    results = await asyncio.gather(*[deduct(i) for i in range(10)], return_exceptions=True)
    raised = [r for r in results if isinstance(r, Exception)]
    assert not raised, f"deductions raised unexpectedly (no serialization): {raised}"

    async with maker() as s:
        total = (
            await s.execute(select(CreditBalanceModel.total_credits).where(CreditBalanceModel.user_id == user_id))
        ).scalar_one()
    succeeded = sum(1 for r in results if r is True)
    assert total >= 0, f"balance went negative under concurrency: {total}"
    assert succeeded == 5, (
        f"lost update: {succeeded} deductions succeeded (expected 5)"
    )
    assert total == 0, f"lost update: final total={total} (expected 0)"


async def test_bug03_concurrent_duplicate_idempotency_key_applies_once(
    regression_concurrency_engine,
) -> None:
    """BUG-03 (behavior): two concurrent adds with the same idempotency key credit exactly once."""
    engine = regression_concurrency_engine
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id = f"bale:conc-{uuid.uuid4().hex[:12]}"
    dupe_key = f"dupe-key-{user_id}"
    async with maker() as s:
        await seed_user(s, user_id)

    async def add() -> None:
        async with maker() as s:
            await build_billing_repository(s).add_credits(
                user_id, 50, CreditSource.TOP_UP, None, None, dupe_key
            )

    results = await asyncio.gather(add(), add(), return_exceptions=True)
    raised = [r for r in results if isinstance(r, Exception)]
    assert not raised, f"duplicate idempotency key raised instead of no-op: {raised}"

    async with maker() as s:
        ledger_rows = (
            await s.execute(
                select(func.count()).select_from(CreditLedgerModel).where(CreditLedgerModel.idempotency_key == dupe_key)
            )
        ).scalar_one()
        total = (
            await s.execute(select(CreditBalanceModel.total_credits).where(CreditBalanceModel.user_id == user_id))
        ).scalar_one()
    assert ledger_rows == 1, f"expected exactly one ledger entry for idempotency key, got {ledger_rows}"
    assert total == 50, f"credited more than once under concurrency: total={total}"
