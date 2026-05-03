"""Usage event worker for processing credit deductions."""

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from taskiq import TaskiqDepends

from sootak.common.config import get_settings
from sootak.modules.billing.application.services import BillingService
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
            - credits_deducted: Amount of credits to deduct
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
    required_fields = ["id", "user_id", "event_type", "credits_deducted"]
    for field in required_fields:
        if field not in event:
            logger.error(f"Missing required field in usage event: {field}")
            return {"status": "error", "reason": f"missing_field_{field}"}
    
    event_id = event["id"]
    user_id = event["user_id"]
    event_type = event["event_type"]
    credits_deducted = event["credits_deducted"]
    
    logger.info(
        f"Processing usage event: event_id={event_id}, user_id={user_id}, "
        f"type={event_type}, credits={credits_deducted}"
    )
    
    # Create billing service
    billing_service = BillingService(session)
    
    try:
        # Process the usage event (includes idempotency check)
        await billing_service.process_usage_event(event)
        
        logger.info(
            f"Usage event processed successfully: event_id={event_id}, "
            f"user_id={user_id}, credits_deducted={credits_deducted}"
        )
        
        # Check for low balance after deduction
        low_balance_warning = await billing_service.check_low_balance(user_id)
        if low_balance_warning:
            logger.warning(
                f"Low balance detected after usage: user_id={user_id}, "
                f"balance={low_balance_warning['current_balance']}"
            )
            # TODO: Publish to notification queue
        
        return {
            "status": "success",
            "event_id": event_id,
            "user_id": user_id,
            "credits_deducted": credits_deducted,
            "low_balance": low_balance_warning is not None,
        }
    
    except ValueError as exc:
        # Insufficient credits or other validation error
        logger.error(
            f"Usage event validation error: event_id={event_id}, error={exc}"
        )
        return {
            "status": "error",
            "event_id": event_id,
            "reason": "validation_error",
            "error": str(exc),
        }
    
    except Exception as exc:
        # Unexpected error - will be retried
        logger.exception(
            f"Unexpected error processing usage event: event_id={event_id}"
        )
        raise


async def handle_usage_event_message(message: dict[str, Any]) -> dict[str, Any]:
    """
    Handle usage event message from queue.
    
    This is the entry point for the Taskiq worker.
    """
    async for session in get_async_session():
        return await process_usage_event(event=message, session=session)

