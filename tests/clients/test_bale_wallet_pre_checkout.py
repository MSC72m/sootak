"""Behavior tests for the Bale wallet pre-checkout / successful-payment wiring.

Regression guard for the P0 payment bug: ``BaleCommandService.handle_pre_checkout_query``
and ``handle_successful_payment`` must build the :class:`PaymentService` WITH a
``bale_wallet`` gateway wired to the live bot (exactly like
``purchase_plan_bale_wallet``). Without it, ``PaymentService.handle_pre_checkout_query``
cannot find the ``bale_wallet`` gateway and auto-REJECTS every payment (approved=False),
and ``handle_successful_payment`` can never credit the user.

TESTING POLICY (spec Req 10): behavior over mocks. Billing state (transaction,
credit ledger, subscription) is exercised against the **real Docker-backed
Postgres** harness. The ONLY faked boundary is the system we do not own: the
Bale bot HTTP API (send_invoice / answer_pre_checkout_query / send_message) and
the aiogram-delivered pre_checkout_query / successful_payment objects.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import random
from typing import TYPE_CHECKING, Any

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiohttp import web
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.common.ids import new_id
from sootak.modules.billing.domain.entities import Plan
from sootak.modules.billing.domain.enums import PlanTier
from sootak.modules.billing.domain.value_objects import Price
from sootak.modules.billing.infrastructure.models import TransactionModel
from sootak.modules.billing.infrastructure.repositories import SubscriptionRepository
from sootak.modules.clients.bale import worker_services
from sootak.modules.clients.bale.delivery import BaleDelivery
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.clients.bale.worker_services import BaleCommandService
from sootak.platform.container.billing_adapters import (
    billing_clock,
    build_billing_service,
    build_plan_repository,
)


if TYPE_CHECKING:
    from collections.abc import AsyncIterator


pytestmark = [pytest.mark.billing, pytest.mark.payment, pytest.mark.integration]

TOKEN = "2077700068:test-token"


# --------------------------------------------------------------------------- #
# Un-owned boundary fakes: the aiogram-delivered update payloads. Their
# ``answer`` call is the observable pre-checkout decision surfaced back to Bale.
# --------------------------------------------------------------------------- #
class _FakePreCheckoutQuery:
    def __init__(self, *, query_id: str, payload: str, total_amount: int) -> None:
        self.id = query_id
        self.from_user = {"id": 1, "is_bot": False, "first_name": "Test"}
        self.currency = "IRR"
        self.total_amount = total_amount
        self.invoice_payload = payload
        self.answers: list[dict[str, Any]] = []

    async def answer(self, *, ok: bool, error_message: str | None = None) -> None:
        self.answers.append({"ok": ok, "error_message": error_message})


class _FakeSuccessfulPayment:
    def __init__(self, *, payload: str, total_amount: int) -> None:
        self.invoice_payload = payload
        self.telegram_payment_charge_id = "tg-charge-1"
        self.provider_payment_charge_id = "prov-charge-1"
        self.total_amount = total_amount
        self.currency = "IRR"


# --------------------------------------------------------------------------- #
# Real Docker-backed Postgres fixtures (mirrors test_bale_billing_ux.py).
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def engine(migrated_postgres_dsn: str):
    eng = create_async_engine(migrated_postgres_dsn, pool_size=5, max_overflow=5)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session_maker(engine):
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


async def _seed_user(session_maker: async_sessionmaker[AsyncSession]) -> str:
    """Insert a Bale user (billing user_id == ``bale:{chat_id}``); returns chat_id."""
    chat_id = str(random.randint(10**9, 10**15))
    user_id = f"bale:{chat_id}"
    async with session_maker() as session:
        from sqlalchemy import text

        await session.execute(
            text(
                "INSERT INTO users (id, preferred_language, is_active, "
                "welcome_credits_granted) VALUES (:id, 'fa', true, false)"
            ),
            {"id": user_id},
        )
        await session.commit()
    return chat_id


async def _seed_plan(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    tier: PlanTier,
    credits: int,
    price_toman: int,
) -> str:
    plan_id = new_id("plan")
    async with session_maker() as session:
        await build_plan_repository(session).create_plan(
            Plan(
                id=plan_id,
                name=f"{tier.value}-plan",
                name_fa=f"پلن {tier.value}",
                tier=tier,
                credits=credits,
                price=Price(amount=price_toman),
                validity_period_days=30,
                features={
                    "ai_features_enabled": False,
                    "requests_per_hour": 20,
                    "concurrent_jobs": 1,
                    "priority_processing": False,
                },
            )
        )
    return plan_id


async def _fetch_transaction(
    session_maker: async_sessionmaker[AsyncSession], user_id: str
) -> TransactionModel:
    async with session_maker() as session:
        rows = await session.execute(
            select(TransactionModel).where(TransactionModel.user_id == user_id)
        )
        txns = list(rows.scalars().all())
    assert len(txns) == 1, f"expected exactly one transaction, got {len(txns)}"
    return txns[0]


async def _available_credits(
    session_maker: async_sessionmaker[AsyncSession], user_id: str
) -> int:
    async with session_maker() as session:
        billing = build_billing_service(session)
        balance = await billing.get_credit_balance(user_id)
    return int(balance["available_credits"])


def _patch_session(monkeypatch: pytest.MonkeyPatch, session_maker) -> None:
    """Point the command surfaces' ``get_async_session`` at the harness DB.

    Note: ``build_payment_service`` is deliberately NOT patched — the real
    gateway wiring is the code under test.
    """

    async def _fake_get_async_session():
        async with session_maker() as session:
            yield session

    monkeypatch.setattr(worker_services, "get_async_session", _fake_get_async_session)


@asynccontextmanager
async def _fake_bale_runtime() -> AsyncIterator[tuple[Bot, dict[str, list]]]:
    """A fake Bale bot HTTP API (the only un-owned boundary)."""
    calls: dict[str, list] = {"send_invoice": [], "answer_pre_checkout": [], "send_message": []}

    async def get_me(_: web.Request) -> web.Response:
        return web.json_response(
            {"ok": True, "result": {"id": 2077700068, "is_bot": True, "username": "sootakbot"}}
        )

    async def send_invoice(request: web.Request) -> web.Response:
        form = await request.post()
        calls["send_invoice"].append(dict(form))
        return web.json_response(
            {
                "ok": True,
                "result": {
                    "message_id": len(calls["send_invoice"]),
                    "date": 0,
                    "chat": {"id": 1, "type": "private"},
                },
            }
        )

    async def answer_pre_checkout_query(request: web.Request) -> web.Response:
        form = await request.post()
        calls["answer_pre_checkout"].append(dict(form))
        return web.json_response({"ok": True, "result": True})

    async def send_message(request: web.Request) -> web.Response:
        form = await request.post()
        calls["send_message"].append(dict(form))
        return web.json_response(
            {
                "ok": True,
                "result": {
                    "message_id": len(calls["send_message"]),
                    "date": 0,
                    "chat": {"id": 1, "type": "private"},
                },
            }
        )

    app = web.Application()
    app.router.add_post("/bot{token}/getMe", get_me)
    app.router.add_post("/bot{token}/sendInvoice", send_invoice)
    app.router.add_post("/bot{token}/answerPreCheckoutQuery", answer_pre_checkout_query)
    app.router.add_post("/bot{token}/sendMessage", send_message)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    server = TelegramAPIServer(
        base=f"{base_url}/bot{{token}}/{{method}}",
        file=f"{base_url}/file/bot{{token}}/{{path}}",
    )
    bot = Bot(token=TOKEN, session=AiohttpSession(api=server))
    try:
        yield bot, calls
    finally:
        await bot.session.close()
        await runner.cleanup()


def _make_service(bot: Bot) -> BaleCommandService:
    adapter = BaleAdapterService(
        state_store=object(),  # type: ignore[arg-type]
        delivery=BaleDelivery(bot=bot),
        backend_api=object(),  # type: ignore[arg-type]
    )
    return BaleCommandService(adapter=adapter)


# --------------------------------------------------------------------------- #
# Pre-checkout: a valid PENDING transaction MUST be answered EXACTLY ONCE with
# ok=True.
#
# P0 regression: the pre-checkout used to be answered TWICE — once by the
# ``BaleWalletAdapter`` callback (via ``bot.answer_pre_checkout_query`` -> the
# fake ``answerPreCheckoutQuery`` HTTP endpoint) and once by this worker handler
# (via ``pre_checkout_query.answer``). Bale rejects the second answer ("query is
# too old / invalid"), the charge is never captured and the transaction stays
# PENDING. We therefore count the TOTAL number of answers reaching Bale across
# BOTH paths and assert it is exactly one.
# --------------------------------------------------------------------------- #
def _total_bale_answers(query: _FakePreCheckoutQuery, calls: dict[str, list]) -> int:
    """Total pre-checkout answers delivered to Bale across both code paths.

    ``query.answers``           -> the worker handler's ``pre_checkout_query.answer``.
    ``calls["answer_pre_checkout"]`` -> the adapter's ``bot.answer_pre_checkout_query``
    hitting the fake ``answerPreCheckoutQuery`` HTTP endpoint (the second,
    duplicate answer that caused the P0 bug).
    """
    return len(query.answers) + len(calls["answer_pre_checkout"])


async def test_pre_checkout_approves_valid_pending_transaction(
    monkeypatch, session_maker
) -> None:
    chat_id = await _seed_user(session_maker)
    user_id = f"bale:{chat_id}"
    plan_id = await _seed_plan(
        session_maker, tier=PlanTier.BASIC, credits=500, price_toman=50_000
    )
    _patch_session(monkeypatch, session_maker)

    async with _fake_bale_runtime() as (bot, calls):
        service = _make_service(bot)
        # Create a real PENDING bale_wallet transaction via the wired purchase path.
        await service.purchase_plan_bale_wallet(chat_id=chat_id, plan_id=plan_id)
        txn = await _fetch_transaction(session_maker, user_id)
        assert txn.status == "pending"

        query = _FakePreCheckoutQuery(
            query_id="pcq-1", payload=txn.id, total_amount=50_000 * 10
        )
        await service.handle_pre_checkout_query(query)

        total_answers = _total_bale_answers(query, calls)

    # Observable outcome: Bale is answered EXACTLY ONCE, approving the charge.
    assert total_answers == 1, (
        f"pre-checkout must be answered exactly once, got {total_answers} "
        f"(worker={query.answers}, adapter={calls['answer_pre_checkout']}) — "
        "the double-answer P0 bug is present"
    )
    assert query.answers == [{"ok": True, "error_message": None}], (
        "valid PENDING transaction must be approved at pre-checkout"
    )


# --------------------------------------------------------------------------- #
# Pre-checkout: an invalid/unknown transaction MUST be answered EXACTLY ONCE
# with ok=False so Bale never charges the user for it.
# --------------------------------------------------------------------------- #
async def test_pre_checkout_rejects_invalid_transaction_exactly_once(
    monkeypatch, session_maker
) -> None:
    _patch_session(monkeypatch, session_maker)

    async with _fake_bale_runtime() as (bot, calls):
        service = _make_service(bot)

        query = _FakePreCheckoutQuery(
            query_id="pcq-invalid", payload="txn_does_not_exist", total_amount=10_000
        )
        await service.handle_pre_checkout_query(query)

        total_answers = _total_bale_answers(query, calls)

    # Answered exactly once, rejecting the charge (ok=False).
    assert total_answers == 1, (
        f"invalid pre-checkout must be answered exactly once, got {total_answers} "
        f"(worker={query.answers}, adapter={calls['answer_pre_checkout']})"
    )
    assert len(query.answers) == 1
    assert query.answers[0]["ok"] is False


# --------------------------------------------------------------------------- #
# Successful payment: credits the user exactly once, activates the plan, and is
# idempotent on a duplicate callback.
# --------------------------------------------------------------------------- #
async def test_successful_payment_credits_once_and_activates_plan_idempotently(
    monkeypatch, session_maker
) -> None:
    chat_id = await _seed_user(session_maker)
    user_id = f"bale:{chat_id}"
    plan_id = await _seed_plan(
        session_maker, tier=PlanTier.PRO, credits=2000, price_toman=180_000
    )
    _patch_session(monkeypatch, session_maker)

    async with _fake_bale_runtime() as (bot, _calls):
        service = _make_service(bot)
        await service.purchase_plan_bale_wallet(chat_id=chat_id, plan_id=plan_id)
        txn = await _fetch_transaction(session_maker, user_id)
        assert txn.status == "pending"

        assert await _available_credits(session_maker, user_id) == 0

        payment = _FakeSuccessfulPayment(payload=txn.id, total_amount=180_000 * 10)
        await service.handle_successful_payment(chat_id, payment)

        # Credited exactly once.
        assert await _available_credits(session_maker, user_id) == 2000

        # Duplicate callback must be idempotent (no double credit).
        await service.handle_successful_payment(chat_id, payment)
        assert await _available_credits(session_maker, user_id) == 2000

    # Transaction is COMPLETED and the plan/subscription is activated.
    completed = await _fetch_transaction(session_maker, user_id)
    assert completed.status == "completed"

    async with session_maker() as session:
        subscription = await SubscriptionRepository(
            session, clock=billing_clock()
        ).get_user_subscription(user_id)
    assert subscription is not None, "successful payment must activate a subscription"
    assert subscription.plan_id == plan_id
    assert subscription.status.value == "active"
