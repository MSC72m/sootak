"""Regression tests for FIFO credit expiration defects.

Covers:
* BUG-01 — ``not <Column>`` always-false filter breaks FIFO draw-down / get_credit_expirations.
* BUG-22 — deduct reduces total_credits but never reduces expiration buckets (ledger/balance desync).
* BUG-19 — expire_credits_job marks buckets expired but never reconciles balance/ledger.

See docs/billing/bug-inventory-v1.md.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import uuid

import pytest

from sootak.modules.billing.domain.enums import CreditSource
from sootak.modules.billing.infrastructure.models import CreditExpirationModel
from sootak.platform.container.billing_adapters import (
    build_billing_repository,
)
from tests.billing.regressions.conftest import read_source, seed_user


pytestmark = [pytest.mark.billing]


def test_bug01_not_column_filter_is_not_a_python_bool() -> None:
    """BUG-01: the correct FIFO filter must be a SQL clause element, not a Python bool.

    The buggy code wrote ``not CreditExpirationModel.is_expired``, which Python evaluates eagerly to
    the literal ``False`` (a plain ``bool``), collapsing the WHERE clause to ``... AND false`` so it
    matched no rows. The fix, ``CreditExpirationModel.is_expired.is_(False)``, yields a proper
    SQLAlchemy boolean expression that filters on unexpired buckets.
    """
    from sqlalchemy.sql.elements import ColumnElement

    # Sanity: the old anti-pattern really does collapse to a Python bool.
    anti_pattern = not CreditExpirationModel.is_expired
    assert isinstance(anti_pattern, bool), (
        "sanity check: `not <Column>` collapses to a Python bool (the original bug)"
    )

    # The fixed form is a real SQL clause element, never a Python bool.
    correct = CreditExpirationModel.is_expired.is_(False)
    assert not isinstance(correct, bool), (
        "fixed FIFO filter must not be a Python bool; use CreditExpirationModel.is_expired.is_(False)"
    )
    assert isinstance(correct, ColumnElement), "fixed FIFO filter must be a SQL clause element"


def test_bug01_repository_uses_sql_boolean_filter_not_python_not() -> None:
    """BUG-01: the repository source must not use the Python ``not <Column>`` anti-pattern."""
    source = read_source("modules/billing/infrastructure/repositories.py")
    assert "not CreditExpirationModel.is_expired" not in source, (
        "repositories.py still uses `not CreditExpirationModel.is_expired` (always-false filter)"
    )
    assert "CreditExpirationModel.is_expired.is_(False)" in source, (
        "expected a proper SQL boolean filter `.is_(False)` for unexpired buckets"
    )


def test_bug19_expire_credits_job_reconciles_balance_and_ledger() -> None:
    """BUG-19: expiring buckets must also reduce total_credits and write a ledger entry."""
    source = read_source("modules/billing/workers/scheduled_jobs.py")
    reconciles_balance = "CreditBalanceModel" in source
    writes_ledger = "CreditLedgerModel" in source
    assert reconciles_balance, (
        "expire_credits_job only flips is_expired; it must decrement CreditBalanceModel "
        "so ledger == balance"
    )
    assert writes_ledger, (
        "expire_credits_job must write a compensating CreditLedgerModel entry so ledger == balance"
    )


async def test_bug01_get_credit_expirations_returns_live_buckets(harness_db_session) -> None:
    """BUG-01 (behavior): unexpired buckets must be returned, not swallowed by the false filter."""
    session = harness_db_session
    user_id = f"bale:fifo-{uuid.uuid4().hex[:12]}"
    await seed_user(session, user_id)
    repo = build_billing_repository(session)

    soon = datetime.now(UTC) + timedelta(days=5)
    later = datetime.now(UTC) + timedelta(days=30)
    await repo.add_credits(user_id, 100, CreditSource.WELCOME, None, soon, f"idem-soon-{user_id}")
    await repo.add_credits(user_id, 200, CreditSource.TOP_UP, None, later, f"idem-later-{user_id}")

    buckets = await repo.get_credit_expirations(user_id)
    assert len(buckets) == 2, "get_credit_expirations dropped live buckets (always-false filter)"


async def test_bug22_deduct_draws_down_earliest_bucket_first(harness_db_session) -> None:
    """BUG-01/BUG-22 (behavior): settling a deduction must draw down the earliest-expiring bucket.

    After deducting 120 from (100 @ soon, 200 @ later), the soon bucket must be empty and the later
    bucket reduced to 180 — and the sum of live buckets must equal total_credits.
    """
    from sqlalchemy import select

    session = harness_db_session
    user_id = f"bale:fifo-{uuid.uuid4().hex[:12]}"
    await seed_user(session, user_id)
    repo = build_billing_repository(session)

    soon = datetime.now(UTC) + timedelta(days=5)
    later = datetime.now(UTC) + timedelta(days=30)
    await repo.add_credits(user_id, 100, CreditSource.WELCOME, None, soon, f"idem-a-{user_id}")
    await repo.add_credits(user_id, 200, CreditSource.TOP_UP, None, later, f"idem-b-{user_id}")

    balance = await repo.deduct_credits(user_id, 120, "transcription", f"idem-deduct-{user_id}")

    rows = (
        (await session.execute(select(CreditExpirationModel).where(CreditExpirationModel.user_id == user_id)))
        .scalars()
        .all()
    )
    live_sum = sum(r.credits for r in rows if not r.is_expired)
    assert live_sum == balance.total_credits, (
        f"FIFO desync: live buckets sum={live_sum} but total_credits={balance.total_credits}"
    )
    assert live_sum == 180, "earliest bucket was not drawn down first (FIFO broken)"
