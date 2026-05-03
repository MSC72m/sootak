"""Balance command for Bale bot."""

import logging
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.infrastructure.repositories import (
    PlanRepository,
    SubscriptionRepository,
)
from sootak.modules.clients.base.contracts import DeliveryMarkup, DeliveryMarkupButton

if TYPE_CHECKING:
    from sootak.modules.clients.bale.delivery import BaleDelivery


logger = logging.getLogger(__name__)


async def handle_balance_command(
    *,
    chat_id: str,
    user_id: str,
    delivery: "BaleDelivery",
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
    billing_service = BillingService(session)
    subscription_repo = SubscriptionRepository(session)
    plan_repo = PlanRepository(session)
    
    # Get credit balance
    balance_info = await billing_service.get_credit_balance(user_id)
    
    # Get subscription info
    subscription = await subscription_repo.get_user_subscription(user_id)
    plan_name = "رایگان"
    expiration_text = ""
    
    if subscription:
        plan = await plan_repo.get_plan(subscription.plan_id)
        if plan:
            plan_name = _get_plan_name_persian(plan.tier.value)
            if subscription.expires_at:
                expiration_text = f"\nتاریخ انقضا: {subscription.expires_at.strftime('%Y/%m/%d')}"
    
    # Format message
    message = (
        f"💰 موجودی اعتبار شما\n\n"
        f"🪙 اعتبار: {balance_info['available_credits']:,} واحد\n"
        f"⏱ معادل: {balance_info['equivalent_minutes']:.1f} دقیقه\n\n"
        f"📦 پلن فعلی: {plan_name}{expiration_text}\n\n"
        f"برای شارژ اعتبار یا مشاهده جزئیات بیشتر، از دکمه‌های زیر استفاده کنید."
    )
    
    # Create inline buttons
    markup = DeliveryMarkup(
        rows=[
            [
                DeliveryMarkupButton(
                    label="🛒 خرید اعتبار",
                    action="open_app:plans",
                ),
            ],
            [
                DeliveryMarkupButton(
                    label="📊 داشبورد",
                    action="open_app:balance",
                ),
            ],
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
