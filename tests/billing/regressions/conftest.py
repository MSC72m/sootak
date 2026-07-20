"""Shared helpers for billing regression tests.

The remediation was TDD/regression-first: these tests failed before the fix and pass after.

Two categories of test live here:

* **DB-independent** tests assert defects using fakes, model introspection, or targeted source
  guards. They are reliably red without any external service.
* **Real-DB behavior** tests exercise concurrency/persistence invariants against the real
  Docker-backed Postgres harness (``tests/fixtures/docker_harness.py``). Single-session behavior
  tests use the ``harness_db_session`` fixture (per-test SAVEPOINT rollback isolation). Concurrency
  tests need several genuinely-contending connections, so they use the
  :func:`regression_concurrency_engine` fixture (a real engine bound to the migrated ephemeral
  Postgres) together with per-test unique ids — avoiding the fixed-id, no-cleanup pollution that
  originally pushed the author onto a separate localhost harness.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest_asyncio


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


SRC_ROOT = Path(__file__).resolve().parents[3] / "src" / "sootak"


def read_source(relative_path: str) -> str:
    """Return the text of a source file under ``src/sootak`` for targeted source guards."""
    return (SRC_ROOT / relative_path).read_text(encoding="utf-8")


@pytest_asyncio.fixture
async def regression_concurrency_engine(
    migrated_postgres_dsn: str,
) -> AsyncGenerator[AsyncEngine, None]:
    """Real async engine bound to the migrated ephemeral Postgres for concurrency tests.

    Unlike :func:`harness_db_session` (single connection + SAVEPOINT rollback), concurrency
    regressions open several independent sessions that must genuinely contend for the same balance
    row via ``SELECT ... FOR UPDATE``. Each session checks out its own pooled connection from this
    engine and commits real rows; tests use per-test unique ids so the ephemeral, session-scoped DB
    is never polluted across tests.
    """
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(migrated_postgres_dsn, pool_pre_ping=False)
    try:
        yield engine
    finally:
        await engine.dispose()


async def seed_user(session: AsyncSession, user_id: str) -> None:
    """Insert and commit a minimal user row (FK target for balances/ledger).

    The row is committed so that separate sessions/connections opened by the concurrency
    regressions (each on its own transaction) can satisfy the ``credit_balances.user_id`` /
    ``credit_ledger.user_id`` foreign keys. On the ``harness_db_session`` this commit is a SAVEPOINT
    release that the outer transaction rolls back on teardown.
    """
    from sootak.modules.transcription.infrastructure.models import UserModel

    session.add(
        UserModel(
            id=user_id,
            preferred_language="fa",
            is_active=True,
            welcome_credits_granted=False,
        )
    )
    await session.commit()
