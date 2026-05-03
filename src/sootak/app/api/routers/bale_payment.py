"""Bale payment callback endpoints."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.dependencies import get_db_session
from sootak.common.config import get_settings
from sootak.modules.billing.application.payment_service import PaymentService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/bale/payment", tags=["bale-payment"])


@router.get("/callback")
async def zarinpal_callback(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    Authority: str = Query(..., description="Zarinpal authority code"),
    Status: str = Query(..., description="Payment status (OK or NOK)"),
) -> RedirectResponse:
    """
    Handle Zarinpal payment callback.
    
    This endpoint receives the callback from Zarinpal after user completes
    or cancels the payment. It verifies the payment and redirects to the
    mini app with the transaction status.
    
    Args:
        session: Database session
        Authority: Zarinpal authority code
        Status: Payment status from Zarinpal
    
    Returns:
        Redirect to mini app with transaction status
    """
    settings = get_settings()
    payment_service = PaymentService(session)
    
    logger.info(
        f"Zarinpal callback received: Authority={Authority}, Status={Status}"
    )
    
    try:
        # Verify payment
        result = await payment_service.verify_zarinpal_callback(
            authority=Authority,
            status=Status,
        )
        
        transaction_id = result["transaction_id"]
        payment_status = result["status"]
        verified = result.get("verified", False)
        
        # Build redirect URL to mini app
        miniapp_url = settings.bale_miniapp_url
        
        if verified and payment_status == "completed":
            # Success
            redirect_url = (
                f"{miniapp_url}?payment=success"
                f"&transaction_id={transaction_id}"
                f"&ref_id={result.get('ref_id', '')}"
            )
            logger.info(
                f"Payment successful: transaction_id={transaction_id}, "
                f"ref_id={result.get('ref_id')}"
            )
        
        elif payment_status == "already_completed":
            # Already processed
            redirect_url = (
                f"{miniapp_url}?payment=already_completed"
                f"&transaction_id={transaction_id}"
            )
            logger.info(f"Payment already completed: transaction_id={transaction_id}")
        
        else:
            # Failed or cancelled
            error_message = result.get("error", "Payment failed")
            redirect_url = (
                f"{miniapp_url}?payment=failed"
                f"&transaction_id={transaction_id}"
                f"&error={error_message}"
            )
            logger.warning(
                f"Payment failed: transaction_id={transaction_id}, "
                f"error={error_message}"
            )
        
        return RedirectResponse(url=redirect_url, status_code=303)
    
    except Exception as exc:
        logger.error(f"Error processing Zarinpal callback: {exc}", exc_info=True)
        
        # Redirect to mini app with error
        miniapp_url = settings.bale_miniapp_url
        redirect_url = f"{miniapp_url}?payment=error&message=Processing error"
        
        return RedirectResponse(url=redirect_url, status_code=303)
