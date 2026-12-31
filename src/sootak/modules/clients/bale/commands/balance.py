"""Balance command for Bale bot."""

import logging
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.clients.base.contracts import DeliveryMarkup, DeliveryMarkupButton
from sootak.platform.container.billing_adapters import (
    build_billing_service,
    build_plan_repository,
    build_subscription_repository,
)


if TYPE_CHECKING:
    from sootak.modules.clients.base.contracts import AdapterDeliveryPort


logger = logging.getLogger(__name__)


async def handle_balance_command(
    *,
    chat_id: str,
    user_id: str,
    delivery: "AdapterDeliveryPort",
    session: AsyncSession,
) -> None:
    """
    Handle /balance command.

    Displays:
    - Current credit balance
    - Equivalent minutes
    - Current plan and expiration
    - Inline buttons for mini app and purchase
    """
    billing_service = build_billing_service(session)
    subscription_repo = build_subscription_repository(session)
    plan_repo = build_plan_repository(session)

    # Get credit balance
    balance_info = await billing_service.get_credit_balance(user_id)

    # Get subscription info
    subscription = await subscription_repo.get_user_subscription(user_id)
    plan_name = "رایگان"
    expiration_text = ""
    current_subscription = bool(
        subscription
        and (subscription.is_active() or subscription.is_in_grace_period())
    )

    if current_subscription and subscription is not None:
        plan = await plan_repo.get_plan(subscription.plan_id)
        if plan:
            plan_name = _get_plan_name_persian(plan.tier.value)
        if subscription.expires_at:
            expiration_text = f"\nتاریخ انقضا: {subscription.expires_at.strftime('%Y/%m/%d')}"

    spendability_text = (
        "✅ اعتبار شما قابل استفاده است. شارژ اعتبار فعلا از داشبورد و دکمه شارژ اعتبار در دسترس است."
        if current_subscription
        else "🔒 اعتبار شما محفوظ است اما تا فعال‌سازی/تمدید پلن قابل استفاده نیست"
    )
    message = (
        f"💰 موجودی اعتبار شما\n\n"
        f"🪙 اعتبار: {balance_info['available_credits']:,} واحد\n"
        f"⏱ معادل: {balance_info['equivalent_minutes']:.1f} دقیقه\n\n"
        f"📦 پلن فعلی: {plan_name}{expiration_text}\n\n"
        f"{spendability_text}"
    )

    manage_label = "مدیریت پلن و اعتبار" if current_subscription else "مشاهده پلن‌ها"
    markup = DeliveryMarkup(
        rows=[
            [DeliveryMarkupButton(label=manage_label, action="show_plans")],
            *([[DeliveryMarkupButton(label="🪙 شارژ اعتبار", action="show_topups")]] if current_subscription else []),
            [DeliveryMarkupButton(label="📊 داشبورد", action="open_app:balance")],
        ]
    )

    await delivery.send_message(
        chat_id=chat_id,
        text=message,
        markup=markup,
    )

    logger.info(
        f"Balance command executed: user_id={user_id}, "
        f"credits={balance_info['available_credits']}, "
        f"minutes={balance_info['equivalent_minutes']:.1f}"
    )


def _get_plan_name_persian(tier: str) -> str:
    """Get Persian name for plan tier."""
    names = {
        "basic": "پایه",
        "pro": "حرفه‌ای",
        "enterprise": "سازمانی",
    }
    return names.get(tier, tier)
