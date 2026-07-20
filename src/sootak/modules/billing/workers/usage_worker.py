"""Usage event worker for processing credit deductions."""

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from taskiq import TaskiqDepends

from sootak.common.config import get_settings
from sootak.modules.billing.domain.entities import InsufficientCreditsError
from sootak.platform.db.session import get_async_session


logger = logging.getLogger(__name__)


async def process_usage_event(
    event: dict[str, Any],
    session: AsyncSession = TaskiqDepends(get_async_session),
) -> dict[str, Any]:
    """
    Process usage event and deduct credits.

    Args:
        event: Usage event data containing:
            - id: Event ID (for idempotency)
            - user_id: User ID
            - event_type: Type of event ('transcription' or 'ai_feature')
            - credits_deducted: Amount of credits to deduct (optional for transcription, calculated from duration_sec)
            - duration_sec: Audio duration in seconds (used to calculate credits if credits_deducted missing)
            - transcription_id: Related transcription ID (optional)
            - feature_id: Related feature ID (optional)
            - metadata: Additional metadata (optional)

    Returns:
        dict with processing result
    """
    settings = get_settings()

    # Check if billing is enabled
    if not settings.billing_enabled:
        logger.info(f"Billing disabled, skipping usage event: {event.get('id')}")
        return {"status": "skipped", "reason": "billing_disabled"}

    # Validate event
    required_fields = ["id", "user_id", "event_type"]
    for field in required_fields:
        if field not in event:
            logger.error(f"Missing required field in usage event: {field}")
            return {"status": "error", "reason": f"missing_field_{field}"}

    event_id = event["id"]
    user_id = event["user_id"]
    event_type = event["event_type"]

    # Create billing service through the composition root. The event publisher
    # turns the LowBalanceDetected event emitted during deduction into an actual
    # queued low-balance notification, so no ad-hoc enqueue is needed here.
    from sootak.platform.container.billing_adapters import build_billing_service
    from sootak.platform.container.providers import get_billing_event_publisher

    billing_service = build_billing_service(
        session, event_publisher=get_billing_event_publisher()
    )

    # Calculate credits_deducted if not provided in the event
    credits_deducted = event.get("credits_deducted")
    if credits_deducted is None:
        if event_type == "transcription":
            duration_sec = event.get("duration_sec", 0)
            credits_deducted = await billing_service.calculate_transcription_cost(duration_sec)
        elif event_type == "ai_feature":
            feature_type = event.get("feature_type", "summary")
            credits_deducted = await billing_service.calculate_ai_feature_cost(feature_type)
        else:
            logger.error(f"Unknown event_type and no credits_deducted: event_id={event_id}, type={event_type}")
            return {"status": "error", "reason": "unknown_event_type_no_credits"}

    # Ensure credits_deducted is in the event for process_usage_event
    event["credits_deducted"] = credits_deducted

    logger.info(
        f"Processing usage event: event_id={event_id}, user_id={user_id}, "
        f"type={event_type}, credits={credits_deducted}"
    )

    try:
        # Process the usage event (includes idempotency check)
        await billing_service.process_usage_event(event)

        logger.info(
            f"Usage event processed successfully: event_id={event_id}, "
            f"user_id={user_id}, credits_deducted={credits_deducted}"
        )

        # Low-balance detection + notification is handled inside deduct_credits
        # (it publishes a LowBalanceDetected event through the injected publisher,
        # which enqueues the notification). We still surface the flag for callers.
        low_balance_warning = await billing_service.check_low_balance(user_id)
        if low_balance_warning:
            logger.warning(
                f"Low balance detected after usage: user_id={user_id}, "
                f"balance={low_balance_warning['current_balance']}"
            )

        return {
            "status": "success",
            "event_id": event_id,
            "user_id": user_id,
            "credits_deducted": credits_deducted,
            "low_balance": low_balance_warning is not None,
        }

    except InsufficientCreditsError:
        # Req 8.5 / Task 7 reservation model: credits are now held up-front via
        # reserve()/settle(). A post-hoc InsufficientCreditsError here is a real
        # billing failure and MUST NOT be swallowed as an accepted loss — surface
        # it so the message is retried/dead-lettered instead of silently eaten.
        logger.error(
            "Insufficient credits for usage event: event_id=%s, user_id=%s",
            event_id,
            user_id,
        )
        raise
    except Exception as exc:
        logger.error(
            f"Usage event processing error: event_id={event_id}, error={exc}"
        )
        return {
            "status": "error",
            "event_id": event_id,
            "reason": str(exc),
        }


async def handle_usage_event_message(message: dict[str, Any]) -> dict[str, Any]:
    """
    Handle usage event message from queue.

    This is the entry point for the Taskiq worker.
    """
    async for session in get_async_session():
        return await process_usage_event(event=message, session=session)
    return {"status": "error", "reason": "no_session_available"}

