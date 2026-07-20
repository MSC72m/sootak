"""Regression tests for exactly-once welcome-credit grants.

Covers:
* BUG-07 — welcome-credit idempotency key falls back to a random id -> double grant.
* BUG-08 — welcome grant check-then-set race in the Bale worker.

See docs/billing/bug-inventory-v1.md.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from sootak.common.ids import new_id
from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.infrastructure.models import CreditLedgerModel
from sootak.platform.container.billing_adapters import (
    build_billing_service,
)
from tests.billing.regressions.conftest import (
    read_source,
    seed_user,
)


pytestmark = [pytest.mark.billing]


def test_bug07_welcome_grant_key_is_deterministic_not_random() -> None:
    """BUG-07: the credit-add idempotency key must not fall back to a random id."""
    source = read_source("modules/billing/application/services.py")
    assert "new_id('add')" not in source, (
        "add_credits idempotency key falls back to new_id('add') (random) -> welcome double-grant"
    )
    assert 'new_id("add")' not in source, (
        'add_credits idempotency key falls back to new_id("add") (random) -> welcome double-grant'
    )


def test_bug07_repository_has_no_random_idempotency_fallback() -> None:
    """BUG-07: repository must not synthesize a random idempotency key when one is absent."""
    source = read_source("modules/billing/infrastructure/repositories.py")
    assert 'new_id("idem")' not in source, (
        'add_credits synthesizes a random idempotency key -> idempotency defeated'
    )
    assert "new_id('idem')" not in source, (
        "add_credits synthesizes a random idempotency key -> idempotency defeated"
    )


async def test_bug07_double_welcome_grant_credits_once(harness_db_session) -> None:
    """BUG-07 (behavior): calling grant_welcome_credits twice credits the user exactly once."""
    session = harness_db_session
    user_id = f"bale:welcome-{new_id('u')}"
    await seed_user(session, user_id)

    service = build_billing_service(session)
    await service.grant_welcome_credits(user_id)
    await service.grant_welcome_credits(user_id)

    additions = (
        await session.execute(
            select(func.count())
            .select_from(CreditLedgerModel)
            .where(CreditLedgerModel.user_id == user_id, CreditLedgerModel.source == "welcome")
        )
    ).scalar_one()
    balance = await service.get_credit_balance(user_id)
    settings_amount = service._settings.billing_welcome_credits
    assert additions == 1, f"welcome credits granted {additions} times (expected exactly 1)"
    assert balance["total_credits"] == settings_amount, (
        f"welcome credits double-granted: total={balance['total_credits']}"
    )


async def test_bug08_concurrent_welcome_grants_credit_once(
    regression_concurrency_engine,
) -> None:
    """BUG-08 (behavior): concurrent welcome grants for one user credit exactly once.

    Two grants run on independent sessions/connections that genuinely contend
    for the same balance row (``SELECT ... FOR UPDATE``). Exactly-once must be
    guaranteed by the deterministic ledger idempotency key + DB uniqueness — not
    by a check-then-set on ``users.welcome_credits_granted``.
    """
    engine = regression_concurrency_engine
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id = f"bale:welcome-concurrent-{new_id('u')}"
    async with maker() as seed_session:
        await seed_user(seed_session, user_id)

    async def _grant() -> None:
        async with maker() as session:
            await build_billing_service(session).grant_welcome_credits(user_id)

    # Fire both grants concurrently; at most one may credit.
    await asyncio.gather(_grant(), _grant())

    async with maker() as session:
        additions = (
            await session.execute(
                select(func.count())
                .select_from(CreditLedgerModel)
                .where(
                    CreditLedgerModel.user_id == user_id,
                    CreditLedgerModel.source == "welcome",
                )
            )
        ).scalar_one()
        balance = await build_billing_service(session).get_credit_balance(user_id)
        settings_amount = build_billing_service(session)._settings.billing_welcome_credits

    assert additions == 1, (
        f"concurrent welcome grants produced {additions} credit events (expected exactly 1)"
    )
    assert balance["total_credits"] == settings_amount, (
        f"concurrent welcome grants double-credited: total={balance['total_credits']}"
    )
