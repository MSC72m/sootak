"""Plans command for Bale bot."""

import logging
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import DeliveryMarkup, DeliveryMarkupButton
from sootak.platform.container.billing_adapters import build_plan_repository


if TYPE_CHECKING:
    from sootak.modules.clients.bale.delivery import BaleDelivery


logger = logging.getLogger(__name__)


async def handle_plans_command(
    *,
    chat_id: str,
    user_id: str,
    delivery: "BaleDelivery",
    session: AsyncSession,
) -> None:
    """
    Handle /plans command.

    Displays:
    - All active plans with pricing
    - Features for each tier
    - Inline buttons for purchase
    """
    settings = get_settings()
    plan_repo = build_plan_repository(session)

    # Get all active plans
    plans = await plan_repo.get_all_active_plans()

    if not plans:
        await delivery.send_message(
            chat_id=chat_id,
            text="در حال حاضر پلنی موجود نیست. لطفا بعدا تلاش کنید.",
            markup=None,
        )
        return

    # Sort plans by credits (ascending). ``Plan.credits`` is a plain int after
    # the Wave 1/2 billing entity redesign (was a CreditAmount value object).
    plans_sorted = sorted(plans, key=lambda p: p.credits)

    # Build message
    message_parts = ["📦 پلن‌های موجود\n"]

    for plan in plans_sorted:
        plan_name = _get_plan_name_persian(plan.tier.value)
        credits = plan.credits
        price_toman = plan.price.amount

        # Calculate equivalent minutes
        cost_per_minute = settings.billing_transcription_cost_per_minute
        equivalent_minutes = credits / cost_per_minute if cost_per_minute > 0 else 0

        # Format price
        price_formatted = f"{price_toman:,} تومان"

        # Get features
        features = plan.features or {}
        ai_enabled = features.get("ai_features_enabled", False)

        # Build plan section
        plan_section = (
            f"\n{'='*30}\n"
            f"🏷 {plan_name}\n"
            f"💰 قیمت: {price_formatted}\n"
            f"🪙 اعتبار: {credits:,} واحد\n"
            f"⏱ معادل: {equivalent_minutes:.0f} دقیقه رونویسی\n"
        )

        if ai_enabled:
            plan_section += "✨ ویژگی‌های هوش مصنوعی: فعال\n"
        else:
            plan_section += "✨ ویژگی‌های هوش مصنوعی: غیرفعال\n"

        message_parts.append(plan_section)

    message_parts.append(
        f"\n{'='*30}\n"
        "برای خرید، از دکمه‌های زیر استفاده کنید یا به داشبورد بروید."
    )

    message = "".join(message_parts)

    # Create inline buttons for each plan
    button_rows = []
    for plan in plans_sorted:
        plan_name = _get_plan_name_persian(plan.tier.value)
        button_rows.append([
            DeliveryMarkupButton(
                label=f"خرید {plan_name}",
                action=f"purchase_plan:{plan.id}",
            ),
        ])

    # Add dashboard button
    button_rows.append([
        DeliveryMarkupButton(
            label="📊 مشاهده در داشبورد",
            action="open_app:plans",
        ),
    ])

    markup = DeliveryMarkup(rows=button_rows)

    await delivery.send_message(
        chat_id=chat_id,
        text=message,
        markup=markup,
    )

    logger.info(
        f"Plans command executed: user_id={user_id}, plans_count={len(plans)}"
    )


def _get_plan_name_persian(tier: str) -> str:
    """Get Persian name for plan tier."""
    names = {
        "basic": "پایه",
        "pro": "حرفه‌ای",
        "enterprise": "سازمانی",
    }
    return names.get(tier, tier)
