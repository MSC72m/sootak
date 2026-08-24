"""Bale payment callback endpoints."""

import logging
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.dependencies import get_db_metrics_store, get_db_session
from sootak.common.config import get_settings
from sootak.common.ids import new_id
from sootak.platform.container.billing_adapters import build_payment_service


logger = logging.getLogger(__name__)

# Money-path metric emitted for every Zarinpal callback outcome (Req 11.3). The
# ``outcome`` tag is one of: completed | already_completed | failed | error.
METRIC_PAYMENT_CALLBACK = "payment_callback"


def _redact(value: str | None, *, keep: int = 6) -> str:
    """Truncate a gateway capability token for logging (bearer-like until expiry)."""
    if not value:
        return ""
    return f"{value[:keep]}…({len(value)} chars)"


def _miniapp_redirect(base_url: str, params: dict[str, Any]) -> str:
    """Build the miniapp return URL with safely encoded query params.

    Gateway error messages are free-form (Persian text, ``&``, spaces);
    interpolating them raw corrupted the URL. The base host is fixed config, so
    encoding the params is sufficient (no open-redirect surface).
    """
    separator = "&" if "?" in base_url else "?"
    return f"{base_url}{separator}{urlencode(params)}"

# NOTE: main.py includes this router with ``prefix=settings.api_v1_prefix``
# (``/v1``). The router prefix must therefore NOT repeat ``/v1`` or the callback
# path becomes ``/v1/v1/bale/payment/callback`` and Zarinpal's configured
# callback 404s (routing bug fixed for Req 6.6). Final path: ``/v1/bale/payment/callback``.
router = APIRouter(prefix="/bale/payment", tags=["bale-payment"])


async def _record_callback_metric(*, outcome: str) -> None:
    """Emit a money-path metric for a callback outcome (never raises)."""
    try:
        await get_db_metrics_store().record(
            metric_name=METRIC_PAYMENT_CALLBACK,
            value=1.0,
            tags={"gateway": "zarinpal", "outcome": outcome},
        )
    except Exception:  # pragma: no cover - metrics must never break the money path
        logger.debug("failed to record payment callback metric", exc_info=True)


@router.get("/callback")
async def zarinpal_callback(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    Authority: str = Query(..., description="Zarinpal authority code"),
    Status: str = Query(..., description="Payment status (OK or NOK)"),
) -> RedirectResponse:
    """
    Handle Zarinpal payment callback.

    This endpoint receives the callback from Zarinpal after the user completes or
    cancels the payment. It verifies the payment and redirects to the mini app
    with the transaction status. Every outcome — including unexpected errors — is
    logged with a trace id and emits a structured money-path metric (Req 11.3);
    exceptions are classified and surfaced rather than silently swallowed.

    Args:
        session: Database session
        Authority: Zarinpal authority code
        Status: Payment status from Zarinpal

    Returns:
        Redirect to mini app with transaction status
    """
    settings = get_settings()
    payment_service = build_payment_service(session)
    trace_id = new_id("trc")
    miniapp_url = settings.bale_miniapp_url

    logger.info(
        "zarinpal callback received",
        extra={
            "trace_id": trace_id,
            "authority": _redact(Authority),
            "status": Status,
        },
    )

    try:
        result: dict[str, Any] = await payment_service.verify_zarinpal_callback(
            authority=Authority,
            status=Status,
        )

        transaction_id = result["transaction_id"]
        payment_status = result["status"]
        verified = result.get("verified", False)

        if verified and payment_status == "completed":
            outcome = "completed"
            redirect_url = _miniapp_redirect(
                miniapp_url,
                {
                    "payment": "success",
                    "transaction_id": transaction_id,
                    "ref_id": result.get("ref_id", ""),
                },
            )
            logger.info(
                "payment completed",
                extra={
                    "trace_id": trace_id,
                    "transaction_id": transaction_id,
                    "ref_id": result.get("ref_id"),
                },
            )

        elif payment_status == "already_completed":
            outcome = "already_completed"
            redirect_url = _miniapp_redirect(
                miniapp_url,
                {"payment": "already_completed", "transaction_id": transaction_id},
            )
            logger.info(
                "payment already completed",
                extra={"trace_id": trace_id, "transaction_id": transaction_id},
            )

        elif payment_status == "verification_pending":
            # Transient gateway error during verify — the payment may still have
            # succeeded; the reconciliation sweep will resolve it. Tell the user
            # it's being processed rather than claiming failure.
            outcome = "failed"
            redirect_url = _miniapp_redirect(
                miniapp_url,
                {"payment": "pending", "transaction_id": transaction_id},
            )
            logger.warning(
                "payment verification pending (transient); reconcile will retry",
                extra={"trace_id": trace_id, "transaction_id": transaction_id},
            )

        else:
            outcome = "failed"
            error_message = result.get("error", "Payment failed")
            redirect_url = _miniapp_redirect(
                miniapp_url,
                {
                    "payment": "failed",
                    "transaction_id": transaction_id,
                    "error": error_message,
                },
            )
            logger.warning(
                "payment failed",
                extra={
                    "trace_id": trace_id,
                    "transaction_id": transaction_id,
                    "error": error_message,
                },
            )

        await _record_callback_metric(outcome=outcome)
        return RedirectResponse(url=redirect_url, status_code=303)

    except Exception as exc:
        # Do NOT silently swallow: classify, log with a trace id, and emit a
        # money-path error metric so callback failures are observable (audit #9).
        logger.error(
            "error processing zarinpal callback",
            extra={
                "trace_id": trace_id,
                "authority": _redact(Authority),
                "error_type": type(exc).__name__,
            },
            exc_info=True,
        )
        await _record_callback_metric(outcome="error")

        redirect_url = _miniapp_redirect(
            miniapp_url,
            {"payment": "error", "message": "Processing error", "trace_id": trace_id},
        )
        return RedirectResponse(url=redirect_url, status_code=303)
