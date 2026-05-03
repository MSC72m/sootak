"""Payment processing worker for handling payment completions."""

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from taskiq import TaskiqDepends

from sootak.common.config import get_settings
from sootak.modules.billing.application.payment_service import PaymentService
from sootak.platform.db.session import get_async_session

logger = logging.getLogger(__name__)


async def process_payment_completion(
    payment_data: dict[str, Any],
    session: AsyncSession = TaskiqDepends(get_async_session),
) -> dict[str, Any]:
    """
    Process payment completion and add credits.
    
    Args:
        payment_data: Payment completion data containing:
            - transaction_id: Transaction ID
            - gateway_response: Payment gateway response
            - payment_method: Payment method used
    
    Returns:
        dict with processing result
    """
    settings = get_settings()
    
    # Check if billing is enabled
    if not settings.billing_enabled:
        logger.info(f"Billing disabled, skipping payment: {payment_data.get('transaction_id')}")
        return {"status": "skipped", "reason": "billing_disabled"}
    
    # Validate payment data
    required_fields = ["transaction_id", "gateway_response", "payment_method"]
    for field in required_fields:
        if field not in payment_data:
            logger.error(f"Missing required field in payment data: {field}")
            return {"status": "error", "reason": f"missing_field_{field}"}
    
    transaction_id = payment_data["transaction_id"]
    
    logger.info(f"Processing payment completion: transaction_id={transaction_id}")
    
    # Create payment service
    payment_service = PaymentService(session)
    
    try:
        # Get transaction
        transaction = await payment_service._transaction_repo.get_transaction(transaction_id)
        if transaction is None:
            logger.error(f"Transaction not found: {transaction_id}")
            return {
                "status": "error",
                "transaction_id": transaction_id,
                "reason": "transaction_not_found",
            }
        
        # Complete transaction (adds credits and creates subscription)
        await payment_service._complete_transaction(
            transaction=transaction,
            gateway_response=payment_data["gateway_response"],
        )
        
        logger.info(
            f"Payment processed successfully: transaction_id={transaction_id}, "
            f"user_id={transaction.user_id}, credits={transaction.credits_added.value}"
        )
        
        return {
            "status": "success",
            "transaction_id": transaction_id,
            "user_id": transaction.user_id,
            "credits_added": transaction.credits_added.value,
        }
    
    except Exception as exc:
        # Unexpected error - will be retried
        logger.exception(
            f"Unexpected error processing payment: transaction_id={transaction_id}"
        )
        raise


async def handle_payment_message(message: dict[str, Any]) -> dict[str, Any]:
    """
    Handle payment message from queue.
    
    This is the entry point for the Taskiq worker.
    """
    async for session in get_async_session():
        return await process_payment_completion(payment_data=message, session=session)

