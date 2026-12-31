"""Plans command for Bale bot."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import DeliveryMarkup, DeliveryMarkupButton
from sootak.platform.container.billing_adapters import (
    build_plan_repository,
    build_subscription_repository,
)


if TYPE_CHECKING:
    from sootak.modules.billing.domain.entities import Subscription
    from sootak.modules.clients.base.contracts import AdapterDeliveryPort


logger = logging.getLogger(__name__)


async def handle_plans_command(
    *,
    chat_id: str,
    user_id: str,
    delivery: "AdapterDeliveryPort",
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

    subscription = await build_subscription_repository(session).get_user_subscription(user_id)
    current_plan = (
        await plan_repo.get_plan(subscription.plan_id)
        if subscription and _is_current_subscription(subscription)
        else None
    )
    current_tier_rank = _tier_rank(current_plan.tier.value) if current_plan else None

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

        # Build plan section (blank-line separators render cleanly in RTL;
        # ASCII «====» rules break the visual flow mid-message).
        plan_section = (
            f"\n🏷 پلن {plan_name}\n"
            f"💰 قیمت: {price_formatted}\n"
            f"🪙 اعتبار: {credits:,} واحد\n"
            f"⏱ معادل: حدود {equivalent_minutes:.0f} دقیقه رونویسی\n"
        )

        plan_section += (
            "✨ ویژگی‌های هوش مصنوعی: فعال ✅\n" if ai_enabled
            else "✨ ویژگی‌های هوش مصنوعی: ندارد\n"
        )
        if current_tier_rank is not None and _tier_rank(plan.tier.value) < current_tier_rank:
            plan_section += "ℹ️ پایین‌تر از پلن فعلی شماست و نیازی به خریدش نیست.\n"

        message_parts.append(plan_section)

    message_parts.append(
        "\nبرای خرید، از دکمه‌های زیر استفاده کنید:"
    )

    message = "".join(message_parts)

    # Only actionable choices receive callbacks; lower tiers are explicitly
    # shown in the message but cannot start an unsupported downgrade purchase.
    button_rows = []
    for plan in plans_sorted:
        plan_name = _get_plan_name_persian(plan.tier.value)
        tier_rank = _tier_rank(plan.tier.value)
        if current_tier_rank is not None and tier_rank < current_tier_rank:
            continue
        if current_tier_rank is None:
            label = f"خرید {plan_name}"
        elif tier_rank == current_tier_rank:
            label = f"تمدید {plan_name}"
        else:
            label = f"ارتقا به {plan_name}"
        button_rows.append([
            DeliveryMarkupButton(label=label, action=f"purchase_plan:{plan.id}"),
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


def _tier_rank(tier: str) -> int:
    return {"basic": 0, "pro": 1, "enterprise": 2}.get(tier, -1)


def _is_current_subscription(subscription: Subscription) -> bool:
    """Return whether an active/grace repository candidate remains usable."""
    return bool(subscription.is_active() or subscription.is_in_grace_period())
