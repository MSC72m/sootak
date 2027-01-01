"""Task 19 (Req 9.3 / 9.5) — billing as a drop-in, standalone module.

This harness proves the module is genuinely reusable:

* It imports **only** the billing package's *public API*
  (``from sootak.modules.billing import ...``) plus hand-built fakes for the
  injected ports. No app router, no app config, no sibling feature module, no ORM
  model, no repository — nothing but the curated surface and fakes.
* It builds the billing schema from the module's **own migration namespace**
  (``sootak/modules/billing/migrations``) applied to a *fresh, empty* database
  that has none of the host's tables (no ``users`` / ``transcriptions``). This is
  the concrete demonstration that "the module can carry its own schema" and that
  the schema is self-contained (no cross-module foreign keys).
* It then exercises the public services against the real Docker-backed Postgres
  and asserts *observable outcomes* through public read methods only.

Only systems billing does not own are faked (clock, id generation, config, the
event publisher, and the un-owned payment gateway) — behavior over mocks.
"""

from __future__ import annotations

import asyncio

# The ENTIRE dependency on billing is this single public-surface import.
from datetime import UTC, datetime
import os
from pathlib import Path
import subprocess
import sys
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.modules.billing import (
    BillingConfig,
    BillingService,
    CreditSource,
    DeductionReason,
    LowBalanceDetected,
    PaymentCallbackResult,
    PaymentInitiationResult,
    PaymentService,
    PaymentVerificationResult,
)


if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator


pytestmark = [pytest.mark.billing, pytest.mark.integration]

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BILLING_MIGRATIONS = _REPO_ROOT / "src" / "sootak" / "modules" / "billing" / "migrations"


# --------------------------------------------------------------------------- #
# Fakes for every injected port billing owns nothing behind.
# --------------------------------------------------------------------------- #
class FakeClock:
    def __init__(self, moment: datetime) -> None:
        self._moment = moment

    def now(self) -> datetime:
        return self._moment


class FakeIdGenerator:
    def __init__(self) -> None:
        self.count = 0

    def new_id(self, prefix: str) -> str:
        self.count += 1
        return f"reuse-{prefix}-{self.count}-{uuid.uuid4().hex[:12]}"


class FakePublisher:
    def __init__(self) -> None:
        self.events: list[object] = []

    async def publish(self, event: object) -> None:
        self.events.append(event)


class FakeGateway:
    """A fake :class:`PaymentGatewayPort` (Zarinpal is a system billing doesn't own)."""

    def get_gateway_name(self) -> str:
        return "zarinpal"

    def supports_pre_checkout(self) -> bool:
        return False

    async def initiate_payment(self, request) -> PaymentInitiationResult:
        return PaymentInitiationResult(
            success=True,
            transaction_id=request.transaction_id,
            gateway_payment_id=f"AUTH-{uuid.uuid4().hex[:10]}",
            payment_url="https://sandbox.example/pay",
        )

    async def handle_callback(self, request) -> PaymentCallbackResult:
        return PaymentCallbackResult(success=True, should_complete_transaction=True)

    async def verify_payment(self, request) -> PaymentVerificationResult:
        return PaymentVerificationResult(
            verified=True,
            ref_id=f"REF-{uuid.uuid4().hex[:8]}",
            gateway_response={"ref_id": f"REF-{uuid.uuid4().hex[:8]}"},
        )


def _reuse_config() -> BillingConfig:
    return BillingConfig(
        billing_enabled=True,
        billing_welcome_credits=100,
        billing_welcome_credits_expire_days=30,
        billing_low_balance_threshold=5,
        billing_transcription_cost_per_minute=10,
        billing_topup_credits_expire_days=365,
        billing_top_up_options={100: 12000},
        zarinpal_callback_url="https://reuse.example/callback",
    )


# --------------------------------------------------------------------------- #
# A fresh, empty database migrated with ONLY the billing module namespace.
# --------------------------------------------------------------------------- #
def _swap_db(url: str, new_db: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{new_db}", parts.query, parts.fragment))


async def _run_maintenance(admin_dsn: str, statement: str) -> None:
    engine = create_async_engine(admin_dsn, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.exec_driver_sql(statement)
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def standalone_billing_dsn(postgres_container) -> Iterator[str]:
    """Create a brand-new DB and migrate it with the billing module's own env.

    Returns the asyncpg DSN of a database whose ONLY schema comes from
    ``sootak/modules/billing/migrations`` (the module namespace). The host app's
    tables are deliberately absent.
    """
    base_url = postgres_container.get_connection_url()  # +asyncpg URL to sootak_test
    admin_dsn = _swap_db(base_url, "postgres")  # maintenance DB
    db_name = f"billing_reuse_{uuid.uuid4().hex[:8]}"
    target_dsn = _swap_db(base_url, db_name)

    asyncio.run(_run_maintenance(admin_dsn, f'CREATE DATABASE "{db_name}"'))

    # Apply the module's OWN migration namespace in a subprocess (its env.py runs
    # its own asyncio loop) — proving billing carries and applies its own schema.
    script = (
        "from alembic.config import Config;"
        "from alembic import command;"
        "cfg=Config();"
        f"cfg.set_main_option('script_location', {str(_BILLING_MIGRATIONS)!r});"
        f"cfg.set_main_option('sqlalchemy.url', {target_dsn!r});"
        "command.upgrade(cfg, 'heads')"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PYTHONPATH": str(_REPO_ROOT / "src")},
    )
    if result.returncode != 0:
        asyncio.run(_run_maintenance(admin_dsn, f'DROP DATABASE IF EXISTS "{db_name}"'))
        raise RuntimeError(
            "billing module migration failed:\n"
            f"STDOUT:\n{result.stdout}\n\nSTDERR:\n{result.stderr}"
        )

    try:
        yield target_dsn
    finally:
        asyncio.run(
            _run_maintenance(admin_dsn, f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
        )


@pytest_asyncio.fixture
async def reuse_session_maker(standalone_billing_dsn: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(standalone_billing_dsn, pool_size=5, max_overflow=5)
    try:
        yield async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    finally:
        await engine.dispose()


# --------------------------------------------------------------------------- #
# Tests — public API only, against the module-owned schema.
# --------------------------------------------------------------------------- #
async def test_billing_service_add_reserve_settle_on_module_schema(reuse_session_maker) -> None:
    """add -> reserve -> settle works using only the public API + module schema."""
    user_id = f"external-user-{uuid.uuid4().hex[:10]}"
    config = _reuse_config()
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    ids = FakeIdGenerator()
    publisher = FakePublisher()

    async with reuse_session_maker() as session:
        service = BillingService(
            session, event_publisher=publisher, config=config, clock=clock, id_generator=ids
        )
        await service.add_credits(
            user_id=user_id, amount=100, source=CreditSource.TOP_UP, idempotency_key="reuse-add"
        )

    async with reuse_session_maker() as session:
        service = BillingService(
            session, event_publisher=publisher, config=config, clock=clock, id_generator=ids
        )
        snap = await service.reserve(user_id=user_id, reservation_id="reuse-resv", amount=40)
    assert snap["reserved_credits"] == 40
    assert snap["available_credits"] == 60

    async with reuse_session_maker() as session:
        service = BillingService(
            session, event_publisher=publisher, config=config, clock=clock, id_generator=ids
        )
        snap = await service.settle(
            reservation_id="reuse-resv", actual_amount=25, reason=DeductionReason.TRANSCRIPTION
        )
    assert snap["total_credits"] == 75
    assert snap["reserved_credits"] == 0

    # Read back through the PUBLIC service method (no ORM/repository import).
    async with reuse_session_maker() as session:
        service = BillingService(session, config=config, clock=clock, id_generator=ids)
        balance = await service.get_credit_balance(user_id)
    assert balance["total_credits"] == 75
    assert balance["available_credits"] == 75

    # Injected id generator reached persistence (proves our fakes, not defaults).
    assert ids.count > 0
    assert not any(isinstance(e, LowBalanceDetected) for e in publisher.events)


async def test_payment_topup_credits_once_on_module_schema(reuse_session_maker) -> None:
    """A full top-up pay->callback credits exactly once, idempotently."""
    user_id = f"external-user-{uuid.uuid4().hex[:10]}"
    config = _reuse_config()
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    ids = FakeIdGenerator()
    publisher = FakePublisher()
    gateway = FakeGateway()

    async with reuse_session_maker() as session:
        service = PaymentService(
            session,
            payment_gateways={"zarinpal": gateway},
            config=config,
            clock=clock,
            id_generator=ids,
            event_publisher=publisher,
        )
        with pytest.raises(Exception, match="active or grace"):
            await service.initiate_zarinpal_top_up(user_id=user_id, credits=100)

        plan_id = f"reuse-plan-{uuid.uuid4().hex[:12]}"
        await session.execute(
            text(
                "INSERT INTO plans "
                "(id, name, name_fa, tier, credits, price_toman, validity_period_days, features) "
                "VALUES (:id, 'Reuse Plan', 'پلن استفاده مجدد', 'basic', 100, 12000, 30, '{}'::jsonb)"
            ),
            {"id": plan_id},
        )
        await session.execute(
            text(
                "INSERT INTO subscriptions "
                "(id, user_id, plan_id, status, started_at, expires_at) "
                "VALUES (:id, :user_id, :plan_id, 'active', now(), now() + interval '30 days')"
            ),
            {"id": f"reuse-sub-{uuid.uuid4().hex[:12]}", "user_id": user_id, "plan_id": plan_id},
        )
        await session.flush()
        initiated = await service.initiate_zarinpal_top_up(user_id=user_id, credits=100)
    authority = initiated["authority"]
    assert authority

    async with reuse_session_maker() as session:
        service = PaymentService(
            session,
            payment_gateways={"zarinpal": gateway},
            config=config,
            clock=clock,
            id_generator=ids,
            event_publisher=publisher,
        )
        result = await service.verify_zarinpal_callback(authority=authority, status="OK")
    assert result["status"] == "completed"

    async with reuse_session_maker() as session:
        service = BillingService(session, config=config, clock=clock, id_generator=ids)
        assert (await service.get_credit_balance(user_id))["total_credits"] == 100

    # Duplicate callback must not double-credit.
    async with reuse_session_maker() as session:
        service = PaymentService(
            session,
            payment_gateways={"zarinpal": gateway},
            config=config,
            clock=clock,
            id_generator=ids,
            event_publisher=publisher,
        )
        again = await service.verify_zarinpal_callback(authority=authority, status="OK")
    assert again["status"] == "already_completed"

    async with reuse_session_maker() as session:
        service = BillingService(session, config=config, clock=clock, id_generator=ids)
        assert (await service.get_credit_balance(user_id))["total_credits"] == 100
