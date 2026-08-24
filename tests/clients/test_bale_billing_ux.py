"""Behavior tests for the Bale bot billing UX (Task 16, Req 5 & 8).

Wires the Bale command/worker surfaces to the corrected billing/payment
services and events:

* balance display and plans listing render against the Wave 1/2 billing
  entities (regression: ``Plan.credits`` is now a plain ``int``);
* the purchase flow reaches :class:`PaymentService`, creating a *real*
  transaction and returning a working Zarinpal payment link / Bale wallet
  invoice;
* a low-balance notification delivered through the notifier actually appears in
  the user's Bale chat.

TESTING POLICY (spec Req 10): behavior over mocks. Billing state is exercised
against the **real Docker-backed Postgres** harness. The ONLY faked boundaries
are systems we do not own: the Zarinpal / Bale-wallet payment *gateways* and the
Bale bot HTTP API.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
import random
from typing import TYPE_CHECKING, Any

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.types import Update
from aiohttp import web
import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.domain.entities import Plan
from sootak.modules.billing.domain.enums import CreditSource, DeductionReason, PlanTier
from sootak.modules.billing.domain.ports import PaymentCallbackResult, PaymentInitiationResult
from sootak.modules.billing.domain.value_objects import Price
from sootak.modules.billing.infrastructure.models import SubscriptionModel, TransactionModel
from sootak.modules.billing.infrastructure.repositories import PlanRepository
from sootak.modules.billing.workers import notification_worker
from sootak.modules.billing.workers.notification_worker import handle_notification_message
from sootak.modules.clients.bale import worker_services
from sootak.modules.clients.bale.delivery import BaleDelivery
from sootak.modules.clients.bale.ingress import _dispatcher
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.clients.bale.worker_services import BaleCommandService
from sootak.platform.container.billing_adapters import (
    BaleNotifierAdapter,
    QueueEventPublisher,
    billing_config,
    billing_identity,
    build_billing_service,
    build_payment_service,
    build_plan_repository,
)


if TYPE_CHECKING:
    from sootak.modules.billing.domain.ports import PaymentInitiationRequest


pytestmark = [pytest.mark.billing, pytest.mark.integration]

TOKEN = "2077700068:test-token"


# --------------------------------------------------------------------------- #
# Owned test doubles (Bale transport recording) + un-owned gateway fakes.
# --------------------------------------------------------------------------- #
class RecordingDelivery:
    """Records messages the command surfaces render (no real Bale API)."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_message(self, *, chat_id: str, text: str, markup: Any | None = None) -> str:
        self.sent.append({"chat_id": chat_id, "text": text, "markup": markup})
        return str(len(self.sent))

    async def edit_message(
        self, *, chat_id: str, message_id: str, text: str, markup: Any | None = None
    ) -> None:
        self.sent.append({"chat_id": chat_id, "text": text, "markup": markup, "edit": message_id})

    @property
    def last(self) -> dict[str, Any]:
        return self.sent[-1]

    def actions(self) -> list[str]:
        """Flatten every button action across every rendered message."""
        found: list[str] = []
        for msg in self.sent:
            markup = msg.get("markup")
            if markup is None:
                continue
            for row in markup.rows:
                for button in row:
                    found.append(button.action)
        return found


class _FakeGateway:
    """A payment gateway fake for an un-owned provider (Zarinpal / Bale wallet)."""

    def __init__(self, name: str, *, payment_url: str | None) -> None:
        self._name = name
        self._payment_url = payment_url
        self.requests: list[PaymentInitiationRequest] = []

    def get_gateway_name(self) -> str:
        return self._name

    def supports_pre_checkout(self) -> bool:
        return self._name == "bale_wallet"

    async def initiate_payment(self, request: PaymentInitiationRequest) -> PaymentInitiationResult:
        self.requests.append(request)
        return PaymentInitiationResult(
            success=True,
            transaction_id=request.transaction_id,
            gateway_payment_id=f"A{new_id('auth')}",
            payment_url=self._payment_url,
        )

    async def handle_callback(self, request: Any) -> PaymentCallbackResult:
        return PaymentCallbackResult(success=True, should_complete_transaction=True)


# --------------------------------------------------------------------------- #
# Real Docker-backed Postgres fixtures (mirrors the Task 9 events test).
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
    """Insert a Bale user (billing user_id == ``bale:{chat_id}``); returns chat_id.

    Bale chat ids are numeric, so a unique numeric id is used (the purchase and
    callback paths convert it via ``int(chat_id)``).
    """
    chat_id = str(random.randint(10**9, 10**15))
    user_id = f"bale:{chat_id}"
    async with session_maker() as session:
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
    ai: bool = False,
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
                    "ai_features_enabled": ai,
                    "requests_per_hour": 20,
                    "concurrent_jobs": 1,
                    "priority_processing": False,
                },
            )
        )
    return plan_id


async def _fetch_transactions(
    session_maker: async_sessionmaker[AsyncSession], user_id: str
) -> list[TransactionModel]:
    async with session_maker() as session:
        rows = await session.execute(
            select(TransactionModel).where(TransactionModel.user_id == user_id)
        )
        return list(rows.scalars().all())


@pytest.fixture(autouse=True)
def _reset_notification_cooldowns():
    notification_worker._inprocess_cooldowns.clear()
    yield
    notification_worker._inprocess_cooldowns.clear()


def _patch_session(monkeypatch: pytest.MonkeyPatch, session_maker) -> None:
    """Point the command surfaces' ``get_async_session`` at the harness DB."""

    async def _fake_get_async_session():
        async with session_maker() as session:
            yield session

    monkeypatch.setattr(worker_services, "get_async_session", _fake_get_async_session)


def _patch_payment_service(monkeypatch: pytest.MonkeyPatch, **gateways) -> None:
    """Inject fake payment gateways (the only un-owned payment boundary)."""

    def _factory(session, *args, **kwargs):
        return build_payment_service(session, gateways=dict(gateways))

    monkeypatch.setattr(worker_services, "build_payment_service", _factory)


def _make_service(delivery: RecordingDelivery) -> BaleCommandService:
    adapter = BaleAdapterService(
        state_store=object(),  # type: ignore[arg-type]
        delivery=delivery,  # type: ignore[arg-type]
        backend_api=object(),  # type: ignore[arg-type]
    )
    return BaleCommandService(adapter=adapter)


# --------------------------------------------------------------------------- #
# Plans + balance rendering (regression against the new billing entities).
# --------------------------------------------------------------------------- #
async def test_plans_command_renders_plans_with_purchase_buttons(
    monkeypatch, session_maker
) -> None:
    chat_id = await _seed_user(session_maker)
    basic = await _seed_plan(session_maker, tier=PlanTier.BASIC, credits=500, price_toman=50_000)
    pro = await _seed_plan(
        session_maker, tier=PlanTier.PRO, credits=2000, price_toman=180_000, ai=True
    )
    _patch_session(monkeypatch, session_maker)

    delivery = RecordingDelivery()
    await _make_service(delivery).plans(chat_id=chat_id)

    body = delivery.last["text"]
    # Regression: rendering must not blow up on ``Plan.credits`` (now an int) and
    # must show credits + price for each active plan.
    assert "500" in body
    assert "50,000" in body
    assert "2,000" in body
    assert "180,000" in body
    actions = delivery.actions()
    assert f"purchase_plan:{basic}" in actions
    assert f"purchase_plan:{pro}" in actions


async def test_balance_command_shows_balance_and_purchase_entry(monkeypatch, session_maker) -> None:
    chat_id = await _seed_user(session_maker)
    user_id = f"bale:{chat_id}"
    async with session_maker() as session:
        await build_billing_service(session).add_credits(user_id, 320, CreditSource.TOP_UP)
    _patch_session(monkeypatch, session_maker)

    delivery = RecordingDelivery()
    await _make_service(delivery).balance(chat_id=chat_id)

    body = delivery.last["text"]
    assert "320" in body  # available credits reflected from the real balance
    assert "show_plans" in delivery.actions()  # entry point into the purchase flow


# --------------------------------------------------------------------------- #
# Purchase flow: method choice -> real transaction + working link/invoice.
# --------------------------------------------------------------------------- #
async def test_purchase_plan_offers_zarinpal_and_bale_wallet(monkeypatch, session_maker) -> None:
    chat_id = await _seed_user(session_maker)
    plan_id = await _seed_plan(session_maker, tier=PlanTier.PRO, credits=2000, price_toman=180_000)
    _patch_session(monkeypatch, session_maker)

    delivery = RecordingDelivery()
    await _make_service(delivery).choose_payment_method(chat_id=chat_id, plan_id=plan_id)

    actions = delivery.actions()
    assert f"pay_zp:{plan_id}" in actions
    assert f"pay_bw:{plan_id}" in actions
    assert "180,000" in delivery.last["text"]


async def test_zarinpal_purchase_initiates_real_transaction_and_returns_link(
    monkeypatch, session_maker
) -> None:
    chat_id = await _seed_user(session_maker)
    user_id = f"bale:{chat_id}"
    plan_id = await _seed_plan(session_maker, tier=PlanTier.PRO, credits=2000, price_toman=180_000)
    pay_url = "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000123"
    fake_zp = _FakeGateway("zarinpal", payment_url=pay_url)
    _patch_session(monkeypatch, session_maker)
    _patch_payment_service(monkeypatch, zarinpal=fake_zp)

    delivery = RecordingDelivery()
    await _make_service(delivery).purchase_plan_zarinpal(chat_id=chat_id, plan_id=plan_id)

    # The working payment link is delivered to the chat.
    assert pay_url in delivery.last["text"]
    # A real transaction was persisted for this plan purchase.
    txns = await _fetch_transactions(session_maker, user_id)
    assert len(txns) == 1
    txn = txns[0]
    assert txn.plan_id == plan_id
    assert txn.payment_method == "zarinpal"
    assert txn.status == "pending"
    assert txn.amount_toman == 180_000
    assert txn.payment_gateway_id  # authority persisted
    # The gateway received the Toman amount for conversion at its boundary.
    assert fake_zp.requests[0].amount == 180_000


async def test_bale_wallet_purchase_initiates_transaction_and_confirms(
    monkeypatch, session_maker
) -> None:
    chat_id = await _seed_user(session_maker)
    user_id = f"bale:{chat_id}"
    plan_id = await _seed_plan(session_maker, tier=PlanTier.BASIC, credits=500, price_toman=50_000)
    fake_bw = _FakeGateway("bale_wallet", payment_url=None)
    _patch_session(monkeypatch, session_maker)
    _patch_payment_service(
        monkeypatch,
        zarinpal=_FakeGateway("zarinpal", payment_url="x"),
        bale_wallet=fake_bw,
    )

    delivery = RecordingDelivery()
    await _make_service(delivery).purchase_plan_bale_wallet(chat_id=chat_id, plan_id=plan_id)

    # Confirmation message is delivered and an invoice was requested from the gateway.
    assert "فاکتور" in delivery.last["text"]
    assert len(fake_bw.requests) == 1
    txns = await _fetch_transactions(session_maker, user_id)
    assert len(txns) == 1
    assert txns[0].payment_method == "bale_wallet"
    assert txns[0].status == "pending"


# --------------------------------------------------------------------------- #
# Callback routing through the real ingress dispatcher (fake Bale bot API).
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Top-up eligibility, payment, completion, and downgrade UX.
# --------------------------------------------------------------------------- #
async def _seed_active_subscription(
    session_maker: async_sessionmaker[AsyncSession], user_id: str, plan_id: str
) -> None:
    now = datetime.now(UTC)
    async with session_maker() as session:
        session.add(
            SubscriptionModel(
                id=new_id("sub"),
                user_id=user_id,
                plan_id=plan_id,
                status="active",
                started_at=now - timedelta(days=1),
                expires_at=now + timedelta(days=29),
                grace_period_until=now + timedelta(days=36),
            )
        )
        await session.commit()


class _FakeSuccessfulPayment:
    def __init__(self, transaction_id: str, amount_toman: int) -> None:
        self.invoice_payload, self.telegram_payment_charge_id = (
            transaction_id,
            f"tg-{transaction_id}",
        )
        self.provider_payment_charge_id, self.total_amount, self.currency = (
            f"provider-{transaction_id}",
            amount_toman * 10,
            "IRR",
        )


async def test_show_topups_requires_active_or_grace_subscription(
    monkeypatch, session_maker
) -> None:
    chat_id = await _seed_user(session_maker)
    _patch_session(monkeypatch, session_maker)
    delivery = RecordingDelivery()
    await _make_service(delivery).show_topups(chat_id=chat_id)
    assert "ابتدا باید پلن فعال" in delivery.last["text"]
    assert not [action for action in delivery.actions() if action.startswith("topup:")]
    assert await _fetch_transactions(session_maker, f"bale:{chat_id}") == []


async def test_topup_zarinpal_persists_configured_pending_transaction(
    monkeypatch, session_maker
) -> None:
    chat_id = await _seed_user(session_maker)
    user_id = f"bale:{chat_id}"
    plan_id = await _seed_plan(session_maker, tier=PlanTier.BASIC, credits=500, price_toman=50_000)
    await _seed_active_subscription(session_maker, user_id, plan_id)
    credits, amount = next(iter(sorted(get_settings().billing_top_up_options.items())))
    pay_url, fake_zp = (
        "https://sandbox.zarinpal.com/pg/StartPay/topup-authority",
        _FakeGateway(
            "zarinpal", payment_url="https://sandbox.zarinpal.com/pg/StartPay/topup-authority"
        ),
    )
    _patch_session(monkeypatch, session_maker)
    _patch_payment_service(monkeypatch, zarinpal=fake_zp)
    delivery = RecordingDelivery()
    service = _make_service(delivery)
    await service.show_topups(chat_id=chat_id)
    assert f"topup:{credits}" in delivery.actions()
    await service.choose_topup_payment_method(chat_id=chat_id, credits=credits)
    assert {f"topup_zp:{credits}", f"topup_bw:{credits}"} <= set(delivery.actions())
    await service.purchase_topup_zarinpal(chat_id=chat_id, credits=credits)
    assert pay_url in delivery.last["text"]
    [txn] = await _fetch_transactions(session_maker, user_id)
    assert (txn.type, txn.status, txn.payment_method) == ("top_up", "pending", "zarinpal")
    assert (txn.credits_added, txn.amount_toman, fake_zp.requests[0].amount) == (
        credits,
        amount,
        amount,
    )


async def test_topup_bale_wallet_persists_transaction_and_issues_invoice(
    monkeypatch, session_maker
) -> None:
    chat_id = await _seed_user(session_maker)
    user_id = f"bale:{chat_id}"
    plan_id = await _seed_plan(session_maker, tier=PlanTier.BASIC, credits=500, price_toman=50_000)
    await _seed_active_subscription(session_maker, user_id, plan_id)
    credits, amount = next(iter(sorted(get_settings().billing_top_up_options.items())))
    fake_bw = _FakeGateway("bale_wallet", payment_url=None)
    _patch_session(monkeypatch, session_maker)
    _patch_payment_service(monkeypatch, bale_wallet=fake_bw)
    delivery = RecordingDelivery()
    await _make_service(delivery).purchase_topup_bale_wallet(chat_id=chat_id, credits=credits)
    assert "فاکتور شارژ اعتبار" in delivery.last["text"]
    [txn] = await _fetch_transactions(session_maker, user_id)
    assert (txn.type, txn.status, txn.payment_method) == ("top_up", "pending", "bale_wallet")
    assert (txn.credits_added, txn.amount_toman, fake_bw.requests[0].amount) == (
        credits,
        amount,
        amount,
    )


async def test_completed_topup_confirms_once_with_balance_and_receipt(
    monkeypatch, session_maker
) -> None:
    chat_id = await _seed_user(session_maker)
    user_id = f"bale:{chat_id}"
    plan_id = await _seed_plan(session_maker, tier=PlanTier.BASIC, credits=500, price_toman=50_000)
    await _seed_active_subscription(session_maker, user_id, plan_id)
    credits, amount = next(iter(sorted(get_settings().billing_top_up_options.items())))
    fake_bw = _FakeGateway("bale_wallet", payment_url=None)
    _patch_session(monkeypatch, session_maker)
    _patch_payment_service(monkeypatch, bale_wallet=fake_bw)
    delivery = RecordingDelivery()
    service = _make_service(delivery)
    await service.purchase_topup_bale_wallet(chat_id=chat_id, credits=credits)
    [txn] = await _fetch_transactions(session_maker, user_id)
    payment = _FakeSuccessfulPayment(txn.id, amount)
    await service.handle_successful_payment(chat_id, payment)
    confirmation = delivery.last["text"]
    assert "پرداخت با موفقیت انجام شد" in confirmation
    assert "شارژ اعتبار" in confirmation
    assert f"{credits:,}" in confirmation
    # Ops detail (raw transaction id) must not be dumped on users.
    assert txn.id not in confirmation
    message_count = len(delivery.sent)
    async with session_maker() as session:
        balance = await build_billing_service(session).get_credit_balance(user_id)
        assert balance["available_credits"] == credits
    await service.handle_successful_payment(chat_id, payment)
    # The duplicate tap now gets an explicit "already registered" confirmation
    # instead of silence (previously the user couldn't tell if they'd been
    # charged twice).
    assert len(delivery.sent) == message_count + 1
    assert "قبلاً ثبت شده" in delivery.last["text"]


async def test_lower_tier_purchase_is_rejected_without_transaction(
    monkeypatch, session_maker
) -> None:
    chat_id = await _seed_user(session_maker)
    user_id = f"bale:{chat_id}"
    basic = await _seed_plan(session_maker, tier=PlanTier.BASIC, credits=500, price_toman=50_000)
    pro = await _seed_plan(session_maker, tier=PlanTier.PRO, credits=2000, price_toman=180_000)
    await _seed_active_subscription(session_maker, user_id, pro)
    _patch_session(monkeypatch, session_maker)
    _patch_payment_service(
        monkeypatch, zarinpal=_FakeGateway("zarinpal", payment_url="https://pay")
    )
    delivery = RecordingDelivery()
    await _make_service(delivery).purchase_plan_zarinpal(chat_id=chat_id, plan_id=basic)
    assert "کاهش پلن ممکن نیست" in delivery.last["text"]
    assert await _fetch_transactions(session_maker, user_id) == []


@asynccontextmanager
async def _fake_bale_runtime():
    sent: list[dict[str, str]] = []

    async def get_me(_: web.Request) -> web.Response:
        return web.json_response(
            {"ok": True, "result": {"id": 2077700068, "is_bot": True, "username": "sootakbot"}}
        )

    async def send_message(request: web.Request) -> web.Response:
        form = await request.post()
        sent.append({"chat_id": str(form.get("chat_id", "")), "text": str(form.get("text", ""))})
        return web.json_response(
            {
                "ok": True,
                "result": {
                    "message_id": len(sent),
                    "date": 0,
                    "chat": {"id": 1, "type": "private"},
                },
            }
        )

    async def answer_callback_query(_: web.Request) -> web.Response:
        return web.json_response({"ok": True, "result": True})

    app = web.Application()
    app.router.add_post("/bot{token}/getMe", get_me)
    app.router.add_post("/bot{token}/sendMessage", send_message)
    app.router.add_post("/bot{token}/answerCallbackQuery", answer_callback_query)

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
        yield bot, sent
    finally:
        await bot.session.close()
        await runner.cleanup()


def _callback_update(update_id: int, chat_id: str, data: str) -> Update:
    return Update.model_validate(
        {
            "update_id": update_id,
            "callback_query": {
                "id": f"cbq-{update_id}",
                "from": {"id": int(chat_id), "is_bot": False, "first_name": "Test"},
                "chat_instance": "ci-1",
                "data": data,
                "message": {
                    "message_id": update_id,
                    "date": 0,
                    "chat": {"id": int(chat_id), "type": "private"},
                    "from": {"id": 2077700068, "is_bot": True, "first_name": "Bot"},
                    "text": "menu",
                },
            },
        }
    )


async def test_purchase_callback_routes_to_zarinpal_link(monkeypatch, session_maker) -> None:
    chat_id = await _seed_user(session_maker)
    plan_id = await _seed_plan(session_maker, tier=PlanTier.PRO, credits=2000, price_toman=180_000)
    pay_url = "https://sandbox.zarinpal.com/pg/StartPay/A00000000000000000000000000999"
    fake_zp = _FakeGateway("zarinpal", payment_url=pay_url)
    _patch_session(monkeypatch, session_maker)
    _patch_payment_service(monkeypatch, zarinpal=fake_zp)

    async with _fake_bale_runtime() as (bot, sent):
        adapter = BaleAdapterService(
            state_store=object(),  # type: ignore[arg-type]
            delivery=BaleDelivery(bot=bot),
            backend_api=object(),  # type: ignore[arg-type]
        )
        service = BaleCommandService(adapter=adapter)
        dp = _dispatcher(service)

        # Step 1: tapping a plan offers the payment methods.
        await dp.feed_update(bot, _callback_update(1, chat_id, f"purchase_plan:{plan_id}"))
        assert any("روش پرداخت" in m["text"] for m in sent)

        # Step 2: choosing Zarinpal returns a working payment link in chat.
        await dp.feed_update(bot, _callback_update(2, chat_id, f"pay_zp:{plan_id}"))
        assert any(pay_url in m["text"] for m in sent)


# --------------------------------------------------------------------------- #
# Low-balance notification delivered via the notifier appears in the chat.
# --------------------------------------------------------------------------- #
async def test_low_balance_notification_appears_in_chat(
    monkeypatch, session_maker, settings
) -> None:
    """Crossing the threshold delivers a low-balance message to the Bale chat.

    Full chain with only the un-owned boundaries faked (queue transport + Bale
    bot HTTP API): BillingService (real PG) -> QueueEventPublisher (fake queue)
    -> notification_worker -> BaleNotifierAdapter -> real BaleDelivery -> chat.
    Also proves the Bale transport normalizes the ``bale:`` prefixed delivery
    target to the bare chat id.
    """
    chat_id = await _seed_user(session_maker)
    user_id = f"bale:{chat_id}"
    threshold = settings.billing_low_balance_threshold

    class FakeQueue:
        def __init__(self) -> None:
            self.messages: list[dict] = []

        async def publish_billing_notification(self, notification: dict) -> None:
            self.messages.append(notification)

    queue = FakeQueue()
    publisher = QueueEventPublisher(publisher=queue)

    # A deduction that crosses the low-balance threshold.
    async with session_maker() as session:
        service = build_billing_service(session, event_publisher=publisher)
        await service.add_credits(user_id, threshold + 5, CreditSource.TOP_UP)
        await service.deduct_credits(
            user_id=user_id,
            amount=10,
            reason=DeductionReason.TRANSCRIPTION,
            idempotency_key=f"lowbal-{new_id('k')}",
        )

    assert len(queue.messages) == 1, "threshold crossing must enqueue a notification"
    assert queue.messages[0]["user_id"] == user_id

    async with _fake_bale_runtime() as (bot, sent):
        notifier = BaleNotifierAdapter(
            adapter=BaleAdapterService(
                state_store=object(),  # type: ignore[arg-type]
                delivery=BaleDelivery(bot=bot),
                backend_api=object(),  # type: ignore[arg-type]
            )
        )
        result = await handle_notification_message(
            queue.messages[0],
            notifier=notifier,
            config=billing_config(),
            identity=billing_identity(),
        )

    assert result["status"] == "success"
    assert len(sent) == 1, "the low-balance prompt must be delivered to the chat"
    # Delivered to the bare Bale chat id (the ``bale:`` prefix is normalized away).
    assert sent[0]["chat_id"] == chat_id
    assert str(queue.messages[0]["current_balance"]) in sent[0]["text"]


# --------------------------------------------------------------------------- #
# Unit: the transport strips the billing ``bale:`` user-id prefix.
# --------------------------------------------------------------------------- #
def test_delivery_normalizes_bale_prefixed_chat_id() -> None:
    assert BaleDelivery._normalize_chat_id("bale:12345") == "12345"
    assert BaleDelivery._normalize_chat_id("12345") == "12345"
