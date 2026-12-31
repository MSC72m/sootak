"""Notification worker for sending billing-related notifications.

Delivery is performed through an injected :class:`NotifierPort` so this worker
never imports a concrete messaging transport (Bale/aiogram) or another feature
module (Req 9.1). The concrete notifier adapter is wired in the app composition
root and passed in by the broker task.
"""

from datetime import UTC, datetime, timedelta
import logging
import threading
from typing import Any

from sootak.modules.billing.domain.ports import (
    ClockPort,
    IdentityPort,
    NotificationCooldownPort,
    NotifierPort,
    SettingsPort,
)


logger = logging.getLogger(__name__)


class _WallClock:
    """Default ClockPort (real UTC) when no clock is injected (tests inject a fake)."""

    def now(self) -> datetime:
        return datetime.now(UTC)


# Fallback cooldown tracking for when no shared (Redis-backed) port is injected.
# Deliberately bounded: without a bound this dict grows forever in a
# long-lived worker process.
_inprocess_cooldowns: dict[str, datetime] = {}
_inprocess_lock = threading.Lock()
_INPROCESS_COOLDOWN_MAX_ENTRIES = 10_000


async def _acquire_cooldown(
    key: str,
    *,
    cooldown_hours: float,
    cooldown_port: NotificationCooldownPort | None,
    clock: ClockPort | None = None,
) -> bool:
    """Claim a notification slot; ``False`` means "suppressed (recently sent)".

    Uses the injected shared port when available so all worker processes agree;
    falls back to a bounded in-process dict otherwise (single-process deploys
    and tests).
    """
    ttl_sec = int(cooldown_hours * 3600)
    if cooldown_port is not None:
        return await cooldown_port.try_acquire(key, ttl_sec=ttl_sec)

    now = (clock or _WallClock()).now()
    with _inprocess_lock:
        last_sent = _inprocess_cooldowns.get(key)
        if last_sent is not None and now - last_sent <= timedelta(hours=cooldown_hours):
            return False
        if len(_inprocess_cooldowns) >= _INPROCESS_COOLDOWN_MAX_ENTRIES:
            # Drop the oldest entries rather than growing unboundedly.
            for stale_key in sorted(_inprocess_cooldowns, key=lambda k: _inprocess_cooldowns[k])[
                : len(_inprocess_cooldowns) // 2
            ]:
                del _inprocess_cooldowns[stale_key]
        _inprocess_cooldowns[key] = now
        return True


async def _release_cooldown(
    key: str, *, cooldown_port: NotificationCooldownPort | None
) -> None:
    """Drop a claimed cooldown slot after a failed delivery so retries work."""
    if cooldown_port is not None:
        await cooldown_port.release(key)
        return
    with _inprocess_lock:
        _inprocess_cooldowns.pop(key, None)


async def process_low_balance_notification(
    notification_data: dict[str, Any],
    notifier: NotifierPort,
    *,
    config: SettingsPort,
    identity: IdentityPort,
    cooldown_port: NotificationCooldownPort | None = None,
    clock: ClockPort | None = None,
) -> dict[str, Any]:
    """
    Process low balance notification.

    Args:
        notification_data: Notification data containing:
            - user_id: User ID
            - current_balance: Current credit balance
            - threshold: Low balance threshold
            - minutes_remaining: Estimated minutes remaining
        notifier: Injected transport used to deliver the message.
        config: Injected billing settings (from the composition root).
        identity: Injected resolver mapping a user id to a delivery target.
        cooldown_port: Shared deduplication window (Redis-backed in prod).

    Returns:
        dict with processing result
    """
    settings = config

    # Check if billing is enabled
    if not settings.billing_enabled:
        logger.info(f"Billing disabled, skipping notification: {notification_data.get('user_id')}")
        return {"status": "skipped", "reason": "billing_disabled"}

    user_id = notification_data.get("user_id")
    if not user_id:
        logger.error("Missing user_id in notification data")
        return {"status": "error", "reason": "missing_user_id"}

    # Check cooldown
    cooldown_key = f"{user_id}:low_balance"
    if not await _acquire_cooldown(
        cooldown_key, cooldown_hours=24, cooldown_port=cooldown_port, clock=clock
    ):
        logger.info(f"Low balance notification on cooldown for user: {user_id}")
        return {"status": "skipped", "reason": "cooldown"}

    current_balance = notification_data.get("current_balance", 0)
    minutes_remaining = notification_data.get("minutes_remaining", 0)

    logger.info(f"Sending low balance notification: user_id={user_id}, balance={current_balance}")

    try:
        # Resolve the delivery target through the injected IdentityPort instead
        # of assuming chat_id == user_id (removes the latent identity coupling).
        chat_id = await identity.resolve_delivery_target(user_id)

        # Send notification message
        message_text = (
            f"⚠️ اعتبار شما رو به اتمام است!\n\n"
            f"اعتبار فعلی: {current_balance} واحد (~{minutes_remaining:.1f} دقیقه)\n\n"
            f"برای شارژ اعتبار، از دستور /plans استفاده کنید یا به مینی‌اپ مراجعه کنید."
        )

        await notifier.send_message(chat_id=chat_id, text=message_text)

        logger.info(f"Low balance notification sent: user_id={user_id}")

        return {
            "status": "success",
            "user_id": user_id,
            "notification_type": "low_balance",
        }

    except Exception:
        # Release the claimed cooldown so a queue retry can re-acquire it.
        await _release_cooldown(cooldown_key, cooldown_port=cooldown_port)
        logger.exception(f"Error sending low balance notification: user_id={user_id}")
        # Re-raise: the broker's retry middleware redelivers the message (and
        # finally dead-letters it). Swallowing here acked transient failures
        # and silently lost the notification forever.
        raise


async def process_expiration_warning_notification(
    notification_data: dict[str, Any],
    notifier: NotifierPort,
    *,
    config: SettingsPort,
    identity: IdentityPort,
    cooldown_port: NotificationCooldownPort | None = None,
    clock: ClockPort | None = None,
) -> dict[str, Any]:
    """
    Process credit expiration warning notification.

    Args:
        notification_data: Notification data containing:
            - user_id: User ID
            - expiring_credits: Amount of credits expiring
            - expires_at: Expiration date
            - days_until_expiry: Days until expiration
        notifier: Injected transport used to deliver the message.
        config: Injected billing settings (from the composition root).
        identity: Injected resolver mapping a user id to a delivery target.
        cooldown_port: Shared deduplication window (Redis-backed in prod).

    Returns:
        dict with processing result
    """
    settings = config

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
    cooldown_key = f"{user_id}:expiration_{days_until_expiry}d"
    if not await _acquire_cooldown(
        cooldown_key, cooldown_hours=cooldown_hours, cooldown_port=cooldown_port, clock=clock
    ):
        logger.info(f"Expiration warning on cooldown for user: {user_id}")
        return {"status": "skipped", "reason": "cooldown"}

    expiring_credits = notification_data.get("expiring_credits", 0)
    expires_at = notification_data.get("expires_at")

    logger.info(
        f"Sending expiration warning: user_id={user_id}, "
        f"credits={expiring_credits}, days={days_until_expiry}"
    )

    try:
        # Resolve the delivery target through the injected IdentityPort.
        chat_id = await identity.resolve_delivery_target(user_id)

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

        await notifier.send_message(chat_id=chat_id, text=message_text)

        logger.info(f"Expiration warning sent: user_id={user_id}")

        return {
            "status": "success",
            "user_id": user_id,
            "notification_type": "expiration_warning",
            "days_until_expiry": days_until_expiry,
        }

    except Exception:
        # Release the claimed cooldown so a queue retry can re-acquire it.
        await _release_cooldown(cooldown_key, cooldown_port=cooldown_port)
        logger.exception(f"Error sending expiration warning: user_id={user_id}")
        # Re-raise so the broker's retry middleware redelivers (then DLQs).
        raise


async def handle_notification_message(
    message: dict[str, Any],
    notifier: NotifierPort,
    *,
    config: SettingsPort,
    identity: IdentityPort,
    cooldown_port: NotificationCooldownPort | None = None,
    clock: ClockPort | None = None,
) -> dict[str, Any]:
    """
    Handle notification message from queue.

    This is the entry point for the Taskiq worker. The concrete ``notifier``,
    ``config``, ``identity`` and ``cooldown_port`` are all provided explicitly
    by the app composition root (see ``sootak.platform.queue.worker``).
    """
    notification_type = message.get("type")

    if notification_type == "low_balance":
        return await process_low_balance_notification(
            notification_data=message,
            notifier=notifier,
            config=config,
            identity=identity,
            cooldown_port=cooldown_port,
            clock=clock,
        )
    if notification_type == "expiration_warning":
        return await process_expiration_warning_notification(
            notification_data=message,
            notifier=notifier,
            config=config,
            identity=identity,
            cooldown_port=cooldown_port,
            clock=clock,
        )
    logger.error(f"Unknown notification type: {notification_type}")
    return {
        "status": "error",
        "reason": "unknown_notification_type",
        "type": notification_type,
    }

