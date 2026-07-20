"""Concurrent, exactly-once payment-callback settlement against a real Postgres.

Task 12 / Req 6.6, Req 4.3 — the Zarinpal callback/verify completion path must
be concurrency-safe: two duplicate callbacks for the same authority (Zarinpal
retries, a user double-submit, or the async completion worker racing a callback)
must complete the transaction EXACTLY once and credit EXACTLY once. A
failed/cancelled callback must mark the transaction FAILED and credit nothing.

These are behavior tests on a real Docker-backed Postgres (harness ``migrated_
postgres_dsn``); only the Zarinpal HTTP transport — an un-owned system — is
faked, replaying the captured fixtures in ``tests/fixtures/zarinpal/``. Two
independent sessions on separate connections create genuine ``SELECT ... FOR
UPDATE`` row-lock contention. Skips cleanly when Docker is unavailable.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.domain.entities import Transaction
from sootak.modules.billing.domain.enums import (
    PaymentMethod,
    TransactionStatus,
    TransactionType,
)
from sootak.modules.billing.infrastructure.repositories import TransactionRepository
from sootak.modules.transcription.infrastructure.models import UserModel
from sootak.platform.container.billing_adapters import (
    build_billing_service,
    build_payment_service,
    build_transaction_repository,
)
from tests.integration.payment.test_zarinpal_fake_offline import (
    FakeZarinpalTransport,
    _adapter,
    _load,
)


pytestmark = [pytest.mark.payment]


async def _seed_pending_top_up(
    maker: async_sessionmaker[AsyncSession],
    *,
    user_id: str,
    txn_id: str,
    authority: str,
    amount_toman: int,
    credits: int,
) -> None:
    """Insert a user + a PENDING Zarinpal top-up transaction (committed)."""
    async with maker() as session:
        session.add(
            UserModel(
                id=user_id,
                preferred_language="fa",
                is_active=True,
                welcome_credits_granted=False,
            )
        )
        await session.commit()

        repo = build_transaction_repository(session)
        await repo.create_transaction(
            Transaction(
                id=txn_id,
                user_id=user_id,
                type=TransactionType.TOP_UP,
                amount_toman=amount_toman,
                credits_added=credits,
                payment_method=PaymentMethod.ZARINPAL,
                status=TransactionStatus.PENDING,
            )
        )
        await repo.update_transaction(
            transaction_id=txn_id, updates={"payment_gateway_id": authority}
        )
        await session.commit()


async def _cleanup(maker: async_sessionmaker[AsyncSession], user_id: str) -> None:
    """Remove all rows seeded/produced for ``user_id`` (child tables first)."""
    async with maker() as session:
        for table in (
            "credit_ledger",
            "credit_expirations",
            "transactions",
            "subscriptions",
            "credit_balances",
        ):
            await session.execute(
                text(f"DELETE FROM {table} WHERE user_id = :uid"), {"uid": user_id}
            )
        # The users table's primary key is ``id`` (not ``user_id``).
        await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
        await session.commit()


def _new_authority(seed: str) -> str:
    return ("S" + seed + uuid.uuid4().hex.upper())[:36]


async def test_concurrent_duplicate_callbacks_complete_once_and_credit_once(
    migrated_postgres_dsn: str,
) -> None:
    """Two concurrent callbacks: exactly one completes, credits are added once."""
    engine = create_async_engine(migrated_postgres_dsn, pool_size=5, max_overflow=5)
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    user_id = f"bale:{uuid.uuid4().hex[:12]}"
    txn_id = f"txn_{uuid.uuid4().hex[:12]}"
    authority = _new_authority("00")

    try:
        await _seed_pending_top_up(
            maker,
            user_id=user_id,
            txn_id=txn_id,
            authority=authority,
            amount_toman=1000,
            credits=100,
        )

        async def run_callback() -> dict:
            async with maker() as session:
                transport = FakeZarinpalTransport(
                    verify_queue=[(_load("verify_success_code_100.json"), 200)]
                )
                service = build_payment_service(
                    session=session,
                    zarinpal_adapter=_adapter(transport),
                )
                return await service.verify_zarinpal_callback(
                    authority=authority, status="OK"
                )

        results = await asyncio.gather(
            run_callback(), run_callback(), return_exceptions=True
        )

        # Neither concurrent callback may raise.
        assert all(not isinstance(r, Exception) for r in results), results
        # Exactly one performed the completion; the other observed the completed
        # row under the FOR UPDATE lock and no-op'd.
        statuses = sorted(r["status"] for r in results)
        assert statuses == ["already_completed", "completed"], statuses
        completed = next(r for r in results if r["status"] == "completed")
        duplicate = next(r for r in results if r["status"] == "already_completed")
        assert isinstance(completed["completion"], dict)
        assert duplicate["completion"] is None

        async with maker() as session:
            balance = await build_billing_service(session).get_credit_balance(user_id)
            assert balance["total_credits"] == 100, balance

            txn = await build_transaction_repository(session).get_transaction_by_gateway_id(
                authority
            )
            assert txn is not None
            assert txn.status == TransactionStatus.COMPLETED
            assert txn.ref_id == "275350001"

        # Exactly one ledger addition row exists for this transaction.
        async with maker() as session:
            count = await session.scalar(
                text(
                    "SELECT count(*) FROM credit_ledger "
                    "WHERE user_id = :uid AND transaction_type = 'addition'"
                ),
                {"uid": user_id},
            )
            assert count == 1, f"expected exactly one credit addition, got {count}"
    finally:
        await _cleanup(maker, user_id)
        await engine.dispose()


async def test_failed_callback_marks_failed_and_credits_nothing(
    migrated_postgres_dsn: str,
) -> None:
    """A cancelled/failed callback (Status=NOK) marks FAILED and adds no credit."""
    engine = create_async_engine(migrated_postgres_dsn, pool_size=5, max_overflow=5)
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    user_id = f"bale:{uuid.uuid4().hex[:12]}"
    txn_id = f"txn_{uuid.uuid4().hex[:12]}"
    authority = _new_authority("11")

    try:
        await _seed_pending_top_up(
            maker,
            user_id=user_id,
            txn_id=txn_id,
            authority=authority,
            amount_toman=1000,
            credits=100,
        )

        async with maker() as session:
            # Empty verify queue: a NOK callback must fail before any verify call.
            service = build_payment_service(
                session=session,
                zarinpal_adapter=_adapter(FakeZarinpalTransport()),
            )
            result = await service.verify_zarinpal_callback(
                authority=authority, status="NOK"
            )

        assert result["status"] == "failed"
        assert result["verified"] is False

        async with maker() as session:
            txn = await build_transaction_repository(session).get_transaction_by_gateway_id(
                authority
            )
            assert txn is not None
            assert txn.status == TransactionStatus.FAILED

            balance = await build_billing_service(session).get_credit_balance(user_id)
            assert balance["total_credits"] == 0, balance

        async with maker() as session:
            count = await session.scalar(
                text("SELECT count(*) FROM credit_ledger WHERE user_id = :uid"),
                {"uid": user_id},
            )
            assert count == 0, f"failed callback must not write ledger rows, got {count}"
    finally:
        await _cleanup(maker, user_id)
        await engine.dispose()
