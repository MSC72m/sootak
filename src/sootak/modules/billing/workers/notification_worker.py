"""Notification worker for sending billing-related notifications."""

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from taskiq import TaskiqDepends

from sootak.common.config import get_settings
from sootak.modules.billing.application.services import BillingService
from sootak.modules.clients.bale.delivery import BaleDelivery
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.platform.db.session import get_async_session

logger = logging.getLogger(__name__)


# Cooldown tracking (in-memory for MVP, should use Redis in production)
_notification_cooldowns: dict[str, datetime] = {}


def _should_send_notification(user_id: str, notification_type: str, cooldown_hours: int = 24) -> bool:
    """Check if notification should be sent based on cooldown."""
    key = f"{user_id}:{notification_type}"
    last_sent = _notification_cooldowns.get(key)
    
    if last_sent is None:
        return True
    
    cooldown_delta = timedelta(hours=cooldown_hours)
    return datetime.utcnow() - last_sent > cooldown_delta


def _mark_notification_sent(user_id: str, notification_type: str) -> None:
    """Mark notification as sent."""
    key = f"{user_id}:{notification_type}"
    _notification_cooldowns[key] = datetime.utcnow()


async def process_low_balance_notification(
    notification_data: dict[str, Any],
    session: AsyncSession = TaskiqDepends(get_async_session),
) -> dict[str, Any]:
    """
    Process low balance notification.
    
    Args:
        notification_data: Notification data containing:
            - user_id: User ID
            - current_balance: Current credit balance
            - threshold: Low balance threshold
            - minutes_remaining: Estimated minutes remaining
    
    Returns:
        dict with processing result
    """
    settings = get_settings()
    
    # Check if billing is enabled
    if not settings.billing_enabled:
        logger.info(f"Billing disabled, skipping notification: {notification_data.get('user_id')}")
        return {"status": "skipped", "reason": "billing_disabled"}
    
    user_id = notification_data.get("user_id")
    if not user_id:
        logger.error("Missing user_id in notification data")
        return {"status": "error", "reason": "missing_user_id"}
    
    # Check cooldown
    if not _should_send_notification(user_id, "low_balance", cooldown_hours=24):
        logger.info(f"Low balance notification on cooldown for user: {user_id}")
        return {"status": "skipped", "reason": "cooldown"}
    
    current_balance = notification_data.get("current_balance", 0)
    minutes_remaining = notification_data.get("minutes_remaining", 0)
    
    logger.info(f"Sending low balance notification: user_id={user_id}, balance={current_balance}")
    
    try:
        # Get user's Bale chat ID (this would need to be stored in user profile)
        # For now, we'll use user_id as chat_id (assuming they're the same)
        chat_id = user_id
        
        # Create Bale adapter
        adapter = BaleAdapterService()
        
        # Send notification message
        message_text = (
            f"⚠️ اعتبار شما رو به اتمام است!\n\n"
            f"اعتبار فعلی: {current_balance} واحد (~{minutes_remaining:.1f} دقیقه)\n\n"
            f"برای شارژ اعتبار، از دستور /plans استفاده کنید یا به مینی‌اپ مراجعه کنید."
        )
        
        await adapter.delivery.send_message(
            chat_id=chat_id,
            text=message_text,
            markup=None,
        )
        
        # Mark notification as sent
        _mark_notification_sent(user_id, "low_balance")
        
        logger.info(f"Low balance notification sent: user_id={user_id}")
        
        return {
            "status": "success",
            "user_id": user_id,
            "notification_type": "low_balance",
        }
    
    except Exception as exc:
        logger.exception(f"Error sending low balance notification: user_id={user_id}")
        # Don't raise - notification failures shouldn't block other operations
        return {
            "status": "error",
            "user_id": user_id,
            "error": str(exc),
        }


async def process_expiration_warning_notification(
    notification_data: dict[str, Any],
    session: AsyncSession = TaskiqDepends(get_async_session),
) -> dict[str, Any]:
    """
    Process credit expiration warning notification.
    
    Args:
        notification_data: Notification data containing:
            - user_id: User ID
            - expiring_credits: Amount of credits expiring
            - expires_at: Expiration date
            - days_until_expiry: Days until expiration
    
    Returns:
        dict with processing result
    """
    settings = get_settings()
    
    # Check if billing is enabled
    if not settings.billing_enabled:
        logger.info(f"Billing disabled, skipping notification: {notification_data.get('user_id')}")
        return {"status": "skipped", "reason": "billing_disabled"}
    
    user_id = notification_data.get("user_id")
    if not user_id:
        logger.error("Missing user_id in notification data")
        return {"status": "error", "reason": "missing_user_id"}
    
    days_until_expiry = notification_data.get("days_until_expiry", 0)
    
    # Check cooldown (different cooldown for 7-day vs 1-day warnings)
    cooldown_hours = 48 if days_until_expiry > 2 else 12
    if not _should_send_notification(user_id, f"expiration_{days_until_expiry}d", cooldown_hours=cooldown_hours):
        logger.info(f"Expiration warning on cooldown for user: {user_id}")
        return {"status": "skipped", "reason": "cooldown"}
    
    expiring_credits = notification_data.get("expiring_credits", 0)
    expires_at = notification_data.get("expires_at")
    
    logger.info(
        f"Sending expiration warning: user_id={user_id}, "
        f"credits={expiring_credits}, days={days_until_expiry}"
    )
    
    try:
        # Get user's Bale chat ID
        chat_id = user_id
        
        # Create Bale adapter
        adapter = BaleAdapterService()
        
        # Format expiration date
        if expires_at:
            if isinstance(expires_at, str):
                expires_at = datetime.fromisoformat(expires_at)
            expires_str = expires_at.strftime("%Y/%m/%d")
        else:
            expires_str = "نامشخص"
        
        # Send notification message
        if days_until_expiry <= 1:
            urgency = "🔴 فوری!"
            message = f"{urgency} اعتبار شما امروز منقضی می‌شود!"
        elif days_until_expiry <= 3:
            urgency = "⚠️"
            message = f"{urgency} اعتبار شما {days_until_expiry} روز دیگر منقضی می‌شود."
        else:
            urgency = "ℹ️"
            message = f"{urgency} اعتبار شما {days_until_expiry} روز دیگر منقضی می‌شود."
        
        message_text = (
            f"{message}\n\n"
            f"مقدار: {expiring_credits} واحد\n"
            f"تاریخ انقضا: {expires_str}\n\n"
            f"برای تمدید اشتراک، از دستور /plans استفاده کنید."
        )
        
        await adapter.delivery.send_message(
            chat_id=chat_id,
            text=message_text,
            markup=None,
        )
        
        # Mark notification as sent
        _mark_notification_sent(user_id, f"expiration_{days_until_expiry}d")
        
        logger.info(f"Expiration warning sent: user_id={user_id}")
        
        return {
            "status": "success",
            "user_id": user_id,
            "notification_type": "expiration_warning",
            "days_until_expiry": days_until_expiry,
        }
    
    except Exception as exc:
        logger.exception(f"Error sending expiration warning: user_id={user_id}")
        # Don't raise - notification failures shouldn't block other operations
        return {
            "status": "error",
            "user_id": user_id,
            "error": str(exc),
        }


async def handle_notification_message(message: dict[str, Any]) -> dict[str, Any]:
    """
    Handle notification message from queue.
    
    This is the entry point for the Taskiq worker.
    """
    notification_type = message.get("type")
    
    async for session in get_async_session():
        if notification_type == "low_balance":
            return await process_low_balance_notification(
                notification_data=message,
                session=session,
            )
        elif notification_type == "expiration_warning":
            return await process_expiration_warning_notification(
                notification_data=message,
                session=session,
            )
        else:
            logger.error(f"Unknown notification type: {notification_type}")
            return {
                "status": "error",
                "reason": "unknown_notification_type",
                "type": notification_type,
            }

