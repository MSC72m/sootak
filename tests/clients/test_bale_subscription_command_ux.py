from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.clients.bale.commands import balance, plans


if TYPE_CHECKING:
    from sootak.modules.clients.base.contracts import DeliveryMarkup


class Delivery:
    def __init__(self) -> None:
        self.sent: dict[str, Any] | None = None

    @property
    def message(self) -> dict[str, Any]:
        assert self.sent is not None
        return self.sent

    async def send_message(
        self, *, chat_id: str, text: str, markup: DeliveryMarkup | None = None
    ) -> str:
        self.sent = {"chat_id": chat_id, "text": text, "markup": markup}
        return "1"

    async def edit_message(
        self, *, chat_id: str, message_id: str, text: str, markup: DeliveryMarkup | None = None
    ) -> None:
        self.sent = {"chat_id": chat_id, "message_id": message_id, "text": text, "markup": markup}


def _plan(id: str, tier: str, credits: int) -> SimpleNamespace:
    return SimpleNamespace(
        id=id,
        tier=SimpleNamespace(value=tier),
        credits=credits,
        price=SimpleNamespace(amount=100_000),
        features={},
    )


def _subscription(plan_id: str, *, current: bool, expires_at=None) -> SimpleNamespace:
    return SimpleNamespace(
        plan_id=plan_id,
        expires_at=expires_at,
        is_active=lambda: current,
        is_in_grace_period=lambda: False,
    )


@pytest.mark.asyncio
async def test_plans_pro_subscription_blocks_basic_and_labels_renewal_upgrade(monkeypatch) -> None:
    basic, pro, enterprise = _plan("basic", "basic", 500), _plan("pro", "pro", 2000), _plan("ent", "enterprise", 5000)
    repo = SimpleNamespace(get_all_active_plans=lambda: _async([basic, pro, enterprise]), get_plan=lambda plan_id: _async({"pro": pro}[plan_id]))
    monkeypatch.setattr(plans, "build_plan_repository", lambda _: repo)
    monkeypatch.setattr(plans, "build_subscription_repository", lambda _: SimpleNamespace(get_user_subscription=lambda _: _async(_subscription("pro", current=True))))
    monkeypatch.setattr(plans, "get_settings", lambda: SimpleNamespace(billing_transcription_cost_per_minute=1))
    delivery = Delivery()

    await plans.handle_plans_command(chat_id="1", user_id="u", delivery=delivery, session=cast(AsyncSession, object()))

    assert "پایین\u200cتر از پلن فعلی شماست" in delivery.message["text"]
    buttons = [button for row in delivery.message["markup"].rows for button in row]
    assert "purchase_plan:basic" not in [button.action for button in buttons]
    assert {(button.label, button.action) for button in buttons} >= {("تمدید حرفه‌ای", "purchase_plan:pro"), ("ارتقا به سازمانی", "purchase_plan:ent")}


@pytest.mark.asyncio
async def test_plans_without_current_subscription_offers_basic_and_pro_buys(monkeypatch) -> None:
    basic, pro = _plan("basic", "basic", 500), _plan("pro", "pro", 2000)
    repo = SimpleNamespace(get_all_active_plans=lambda: _async([basic, pro]))
    monkeypatch.setattr(plans, "build_plan_repository", lambda _: repo)
    monkeypatch.setattr(plans, "build_subscription_repository", lambda _: SimpleNamespace(get_user_subscription=lambda _: _async(None)))
    monkeypatch.setattr(plans, "get_settings", lambda: SimpleNamespace(billing_transcription_cost_per_minute=1))
    delivery = Delivery()

    await plans.handle_plans_command(chat_id="1", user_id="u", delivery=delivery, session=cast(AsyncSession, object()))

    assert {button.label for row in delivery.message["markup"].rows for button in row} >= {"خرید پایه", "خرید حرفه‌ای"}


@pytest.mark.asyncio
async def test_balance_active_shows_tier_expiry_and_spendability(monkeypatch) -> None:
    expiry = datetime.now(UTC) + timedelta(days=2)
    _patch_balance(monkeypatch, _subscription("pro", current=True, expires_at=expiry), _plan("pro", "pro", 2000))
    delivery = Delivery()
    await balance.handle_balance_command(chat_id="1", user_id="u", delivery=delivery, session=cast(AsyncSession, object()))
    assert "حرفه‌ای" in delivery.message["text"]
    assert expiry.strftime("%Y/%m/%d") in delivery.message["text"]
    assert "قابل استفاده است" in delivery.message["text"]
    assert "شارژ اعتبار فعلا از داشبورد" in delivery.message["text"]
    assert delivery.message["markup"].rows[0][0].label == "مدیریت پلن و اعتبار"


@pytest.mark.asyncio
async def test_balance_without_current_subscription_freezes_preserved_credits(monkeypatch) -> None:
    _patch_balance(monkeypatch, None, None)
    delivery = Delivery()
    await balance.handle_balance_command(chat_id="1", user_id="u", delivery=delivery, session=cast(AsyncSession, object()))
    assert "اعتبار شما محفوظ است اما تا فعال‌سازی/تمدید پلن قابل استفاده نیست" in delivery.message["text"]
    labels = [button.label for row in delivery.message["markup"].rows for button in row]
    assert labels == ["مشاهده پلن‌ها", "📊 داشبورد"]
    assert "خرید اعتبار" not in delivery.message["text"]


def _patch_balance(monkeypatch, subscription, plan) -> None:
    monkeypatch.setattr(balance, "build_billing_service", lambda _: SimpleNamespace(get_credit_balance=lambda _: _async({"available_credits": 320, "equivalent_minutes": 12.5})))
    monkeypatch.setattr(balance, "build_subscription_repository", lambda _: SimpleNamespace(get_user_subscription=lambda _: _async(subscription)))
    monkeypatch.setattr(balance, "build_plan_repository", lambda _: SimpleNamespace(get_plan=lambda _: _async(plan)))


async def _async(value):
    return value
