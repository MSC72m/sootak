"""Payment gateway adapters for billing module."""

import logging
from typing import Any

from aiogram import Bot
import httpx

from sootak.common.config import get_settings
from sootak.modules.billing.domain.ports import (
    PaymentCallbackRequest,
    PaymentCallbackResult,
    PaymentInitiationRequest,
    PaymentInitiationResult,
    PaymentVerificationRequest,
    PaymentVerificationResult,
)
from sootak.modules.billing.infrastructure.payment_gateway import PaymentGatewayError


logger = logging.getLogger(__name__)


# Zarinpal v4 amounts are denominated in Rial; Sootak stores Toman. The adapter
# MUST convert at the gateway boundary (Toman x 10 = Rial). See BUG-11 and
# docs/payments/zarinpal-contract-v1.md §2.
TOMAN_TO_RIAL = 10

# Bale invoices are denominated in Rial (currency code ``IRR``), matching the
# Zarinpal gateway convention. Because Sootak stores prices in Toman, the amount
# MUST be converted (x TOMAN_TO_RIAL) before being placed on the invoice so the
# numeric magnitude agrees with the declared currency (BUG-21 / Req 7.3).
BALE_INVOICE_CURRENCY = "IRR"

# Codes Zarinpal returns for a genuinely paid authority. 100 = first verify,
# 101 = already verified (idempotent success — MUST NOT be treated as a failure,
# BUG-12 / Req 6.3). See docs/payments/zarinpal-contract-v1.md §7.
ZARINPAL_SUCCESS_CODES = frozenset({100, 101})

# v4 error-code → structured, stable error identifier. Sourced from the captured
# contract (docs/payments/zarinpal-contract-v1.md §7). Amount-tamper / expiry
# codes (-33, -50, -54) map to fail-closed identifiers so credit is never granted.
_ZARINPAL_ERROR_CODES: dict[int, str] = {
    -9: "validation_error",
    -10: "merchant_or_terminal_invalid",
    -11: "merchant_inactive",
    -12: "too_many_attempts",
    -15: "terminal_suspended",
    -16: "merchant_level_low",
    -30: "service_not_allowed",
    -31: "wallet_not_connected",
    -33: "amount_mismatch",
    -34: "amount_exceeds_limit",
    -40: "invalid_extra_params",
    -50: "amount_mismatch",
    -51: "session_invalid",
    -52: "gateway_error",
    -53: "belongs_to_other_merchant",
    -54: "authority_invalid_or_expired",
}

# Transient codes worth retrying; everything else is a terminal client error.
_ZARINPAL_RETRYABLE_CODES = frozenset({-12, -52})


def _map_zarinpal_error_code(code: int | None) -> str:
    """Map a Zarinpal v4 numeric code to a stable structured error identifier."""
    if code is None:
        return "unknown_error"
    return _ZARINPAL_ERROR_CODES.get(code, f"zarinpal_code_{code}")


def _parse_zarinpal_envelope(body: dict[str, Any]) -> tuple[int | None, str, dict[str, Any]]:
    """Parse a Zarinpal v4 response envelope into (code, message, section).

    Success envelope: ``data`` is a non-empty object carrying ``code``/``message``
    and ``errors`` is an empty list ``[]``.
    Error envelope: ``data`` is an empty object ``{}`` and ``errors`` is an object
    carrying ``code``/``message``. See docs/payments/zarinpal-contract-v1.md §6.
    """
    data_section = body.get("data")
    if isinstance(data_section, dict) and data_section.get("code") is not None:
        return int(data_section["code"]), str(data_section.get("message", "")), data_section

    errors_section = body.get("errors")
    if isinstance(errors_section, dict) and errors_section.get("code") is not None:
        return int(errors_section["code"]), str(errors_section.get("message", "")), errors_section

    return None, "", {}


class ZarinpalAdapter:
    """Adapter for Zarinpal payment gateway."""

    def __init__(self, http_client: httpx.AsyncClient | None = None):
        self._settings = get_settings()
        self._http_client = http_client or httpx.AsyncClient(timeout=30.0)
        self._merchant_id = self._settings.zarinpal_merchant_id
        self._sandbox = self._settings.zarinpal_sandbox

        # API URLs
        if self._sandbox:
            self._base_url = "https://sandbox.zarinpal.com/pg/v4/payment"
        else:
            self._base_url = "https://payment.zarinpal.com/pg/v4/payment"

    def get_gateway_name(self) -> str:
        """Get the name of this payment gateway."""
        return "zarinpal"

    def supports_pre_checkout(self) -> bool:
        """Check if this gateway supports pre-checkout queries."""
        return False

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResult:
        """
        Initiate a payment with Zarinpal gateway.

        Args:
            request: Payment initiation request

        Returns:
            PaymentInitiationResult with authority and payment URL
        """
        try:
            result = await self.request_payment(
                amount=request.amount,
                description=request.description,
                callback_url=request.callback_url,
                metadata=request.metadata,
            )

            return PaymentInitiationResult(
                success=True,
                transaction_id=request.transaction_id,
                gateway_payment_id=result["authority"],
                payment_url=result["payment_url"],
                error_message=None,
            )
        except Exception as exc:
            logger.error(f"Zarinpal initiate_payment failed: {exc}")
            return PaymentInitiationResult(
                success=False,
                transaction_id=request.transaction_id,
                gateway_payment_id=None,
                payment_url=None,
                error_message=str(exc),
            )

    async def verify_payment(
        self, request: PaymentVerificationRequest
    ) -> PaymentVerificationResult:
        """
        Verify a payment with Zarinpal gateway.

        Args:
            request: Payment verification request

        Returns:
            PaymentVerificationResult with verification status
        """
        try:
            result = await self.verify_payment_legacy(
                authority=request.gateway_payment_id,
                amount=request.amount,
            )

            return PaymentVerificationResult(
                verified=result["verified"],
                ref_id=result.get("ref_id"),
                error_code=result.get("error_code"),
                gateway_response=result,
            )
        except PaymentGatewayError as exc:
            logger.error(f"Zarinpal verify_payment failed: {exc}")
            return PaymentVerificationResult(
                verified=False,
                ref_id=None,
                error_code=exc.error_code or "gateway_error",
                gateway_response={"error": str(exc), "error_code": exc.error_code},
            )
        except Exception as exc:
            logger.error(f"Zarinpal verify_payment failed: {exc}")
            return PaymentVerificationResult(
                verified=False,
                ref_id=None,
                error_code="exception",
                gateway_response={"error": str(exc)},
            )

    async def handle_callback(
        self, request: PaymentCallbackRequest
    ) -> PaymentCallbackResult:
        """
        Handle Zarinpal payment callback.

        Args:
            request: Callback request data

        Returns:
            PaymentCallbackResult with handling status
        """
        # Extract callback parameters. Zarinpal appends PascalCase query params
        # (Authority, Status) on redirect; accept both cases so the router can
        # forward the raw params. See docs/payments/zarinpal-contract-v1.md §4.
        data = request.callback_data
        status = data.get("status") or data.get("Status")
        authority = data.get("authority") or data.get("Authority")

        if status != "OK" or not authority:
            return PaymentCallbackResult(
                success=False,
                should_complete_transaction=False,
                error_message=f"Payment cancelled or failed: status={status}",
            )

        return PaymentCallbackResult(
            success=True,
            should_complete_transaction=True,
            error_message=None,
        )

    async def request_payment(
        self,
        amount: int,
        description: str,
        callback_url: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Request a payment from Zarinpal.

        Args:
            amount: Amount in Toman (converted to Rial at the gateway boundary)
            description: Payment description
            callback_url: URL to redirect after payment
            metadata: Optional metadata

        Returns:
            dict with 'authority' and 'payment_url' keys

        Raises:
            PaymentGatewayError: If the request fails, times out, or returns a
                non-success code.
        """
        url = f"{self._base_url}/request.json"
        # BUG-11: Zarinpal v4 expects Rial; stored amount is Toman -> x10.
        amount_rial = amount * TOMAN_TO_RIAL
        payload: dict[str, Any] = {
            "merchant_id": self._merchant_id,
            "amount": amount_rial,
            "description": description,
            "callback_url": callback_url,
        }
        if metadata:
            payload["metadata"] = metadata

        data = await self._post("request", url, payload)
        code, message, section = _parse_zarinpal_envelope(data)

        if code == 100:
            authority = section["authority"]
            if self._sandbox:
                payment_url = f"https://sandbox.zarinpal.com/pg/StartPay/{authority}"
            else:
                payment_url = f"https://www.zarinpal.com/pg/StartPay/{authority}"

            logger.info(f"Zarinpal payment requested: authority={authority}")
            return {
                "authority": authority,
                "payment_url": payment_url,
            }

        error_code = _map_zarinpal_error_code(code)
        logger.error(f"Zarinpal request failed: code={code} ({error_code}) - {message}")
        raise PaymentGatewayError(
            f"Zarinpal request failed: {error_code} - {message}",
            gateway_name="zarinpal",
            error_code=error_code,
            is_retryable=code in _ZARINPAL_RETRYABLE_CODES,
        )

    async def _post(self, op: str, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        """POST to Zarinpal and return the parsed JSON, mapping network faults.

        Zarinpal v4 returns its structured error envelope (``errors.code``) with a
        non-2xx status (401/422), so the JSON body is parsed regardless of status
        code — otherwise the v4 error code would be lost. Timeouts and transport
        errors are surfaced as structured, retryable :class:`PaymentGatewayError`.
        """
        try:
            response = await self._http_client.post(url, json=payload)
        except httpx.TimeoutException as exc:
            logger.error(f"Zarinpal {op} timed out: {exc}")
            raise PaymentGatewayError(
                f"Zarinpal {op} timed out",
                gateway_name="zarinpal",
                error_code="timeout",
                is_retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            logger.error(f"Zarinpal {op} HTTP error: {exc}")
            raise PaymentGatewayError(
                f"Zarinpal {op} HTTP error: {exc}",
                gateway_name="zarinpal",
                error_code="http_error",
                is_retryable=True,
            ) from exc

        try:
            return response.json()
        except Exception as exc:
            status_code = getattr(response, "status_code", None)
            logger.error(f"Zarinpal {op} returned non-JSON response (HTTP {status_code}): {exc}")
            raise PaymentGatewayError(
                f"Zarinpal {op} returned a non-JSON response (HTTP {status_code})",
                gateway_name="zarinpal",
                error_code="gateway_error",
                is_retryable=status_code is not None and status_code >= 500,
            ) from exc

    async def verify_payment_legacy(self, authority: str, amount: int) -> dict[str, Any]:
        """
        Verify a payment with Zarinpal.

        Args:
            authority: Payment authority from request
            amount: Amount in Toman (converted to Rial; must match original)

        Returns:
            dict with verification details. Always contains ``verified`` (bool),
            ``code`` (int|None) and ``amount`` (the Rial amount checked). On
            success also ``ref_id``/``card_pan``; on failure ``error_code``.

        Raises:
            PaymentGatewayError: On timeout / transport error.
        """
        url = f"{self._base_url}/verify.json"
        # BUG-11: convert Toman -> Rial; verify amount must equal the request amount.
        amount_rial = amount * TOMAN_TO_RIAL
        payload = {
            "merchant_id": self._merchant_id,
            "amount": amount_rial,
            "authority": authority,
        }

        data = await self._post("verify", url, payload)
        code, message, section = _parse_zarinpal_envelope(data)

        # BUG-12: 100 (paid) AND 101 (already verified) are both idempotent
        # successes. Treating 101 as a failure would deny credits on a retry /
        # duplicate callback for an already-paid authority (Req 6.3).
        if code in ZARINPAL_SUCCESS_CODES:
            ref_id = section.get("ref_id")
            card_pan = section.get("card_pan")
            # BUG-13 support: surface the gateway-reported amount (Rial) so the
            # service can compare it to the expected amount before crediting.
            # Zarinpal's verify success payload usually omits ``amount``; fall
            # back to the amount we verified with.
            reported = section.get("amount")
            reported_rial = int(reported) if reported is not None else amount_rial
            logger.info(
                f"Zarinpal payment verified: code={code}, ref_id={ref_id}, "
                f"authority={authority}"
            )
            return {
                "ref_id": ref_id,
                "card_pan": card_pan,
                "authority": authority,
                "verified": True,
                "code": code,
                "amount": reported_rial,
                "already_verified": code == 101,
            }

        error_code = _map_zarinpal_error_code(code)
        logger.warning(
            f"Zarinpal verification failed: code={code} ({error_code}), authority={authority}"
        )
        return {
            "authority": authority,
            "verified": False,
            "code": code,
            "error_code": error_code,
            "error_message": message,
        }


class BaleWalletAdapter:
    """Adapter for Bale Wallet payment (in-bot payments)."""

    def __init__(self, bot: Bot):
        self._bot = bot
        self._settings = get_settings()
        self._provider_token = self._settings.bale_payment_provider_token

    def get_gateway_name(self) -> str:
        """Get the name of this payment gateway."""
        return "bale_wallet"

    def supports_pre_checkout(self) -> bool:
        """Check if this gateway supports pre-checkout queries."""
        return True

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResult:
        """
        Initiate a payment with Bale Wallet.

        Args:
            request: Payment initiation request

        Returns:
            PaymentInitiationResult with invoice sending status
        """
        # Extract chat_id from metadata
        chat_id = request.metadata.get("chat_id") if request.metadata else None
        if not chat_id:
            return PaymentInitiationResult(
                success=False,
                transaction_id=request.transaction_id,
                gateway_payment_id=None,
                payment_url=None,
                error_message="chat_id required in metadata for Bale Wallet",
            )

        try:
            await self.send_invoice(
                chat_id=chat_id,
                title=request.description[:100],  # Limit title length
                description=request.description,
                amount=request.amount,
                payload=request.transaction_id,
            )

            return PaymentInitiationResult(
                success=True,
                transaction_id=request.transaction_id,
                gateway_payment_id=request.transaction_id,  # Use transaction_id as gateway ID
                payment_url=None,  # No URL for in-bot payments
                error_message=None,
            )
        except Exception as exc:
            logger.error(f"Bale Wallet initiate_payment failed: {exc}")
            return PaymentInitiationResult(
                success=False,
                transaction_id=request.transaction_id,
                gateway_payment_id=None,
                payment_url=None,
                error_message=str(exc),
            )

    async def verify_payment(
        self, request: PaymentVerificationRequest
    ) -> PaymentVerificationResult:
        """
        Verify a payment with Bale Wallet.

        For Bale Wallet, verification happens implicitly through pre-checkout
        and successful payment callbacks. This method always returns verified=True
        since Bale handles verification internally.

        Args:
            request: Payment verification request

        Returns:
            PaymentVerificationResult with verified=True
        """
        return PaymentVerificationResult(
            verified=True,
            ref_id=request.gateway_payment_id,
            error_code=None,
            gateway_response={"note": "Bale Wallet handles verification internally"},
        )

    async def handle_callback(
        self, request: PaymentCallbackRequest
    ) -> PaymentCallbackResult:
        """
        Handle Bale Wallet payment callback.

        Args:
            request: Callback request data

        Returns:
            PaymentCallbackResult with handling status
        """
        callback_type = request.callback_data.get("type")

        if callback_type == "pre_checkout_query":
            # The service owns transaction validation (DB access); the adapter is
            # a thin wrapper over the un-owned Bale bot API. The service passes an
            # explicit ``approve`` decision and we answer the pre-checkout query
            # accordingly: ok=True to let the charge proceed, ok=False (with a
            # reason) to reject it. Answering ok=False is REQUIRED so Bale does not
            # charge the user for an invalid/expired/duplicate transaction
            # (Req 7.1).
            query_id = request.callback_data.get("id")
            approve = bool(request.callback_data.get("approve"))
            reject_reason = request.callback_data.get("error_message")

            try:
                await self.answer_pre_checkout_query(
                    query_id=query_id,
                    ok=approve,
                    error_message=None if approve else (reject_reason or "تراکنش نامعتبر است"),
                )
            except Exception as exc:
                return PaymentCallbackResult(
                    success=False,
                    should_complete_transaction=False,
                    error_message=str(exc),
                )

            return PaymentCallbackResult(
                success=approve,
                should_complete_transaction=False,  # Completion happens on successful_payment
                error_message=None if approve else (reject_reason or "Transaction rejected"),
            )

        if callback_type == "successful_payment":
            # Handle successful payment
            return PaymentCallbackResult(
                success=True,
                should_complete_transaction=True,
                error_message=None,
            )

        return PaymentCallbackResult(
            success=False,
            should_complete_transaction=False,
            error_message=f"Unknown callback type: {callback_type}",
        )

    async def send_invoice(
        self,
        chat_id: int,
        title: str,
        description: str,
        amount: int,
        payload: str,
    ) -> bool:
        """
        Send payment invoice to user via Bale bot.

        Args:
            chat_id: User's chat ID
            title: Invoice title
            description: Invoice description
            amount: Amount in Toman (stored currency)
            payload: Internal payload for tracking

        Returns:
            True if invoice sent successfully

        Raises:
            Exception: If sending invoice fails
        """
        try:
            # BUG-21: the invoice currency is ``IRR`` (Rial) but Sootak stores
            # prices in Toman. Convert Toman -> Rial (x10) at the gateway boundary
            # so the numeric amount agrees with the declared currency, matching the
            # Zarinpal convention (see TOMAN_TO_RIAL / Req 6.1, Req 7.3). Sending a
            # raw Toman magnitude labeled IRR undercharged the user by 10x.
            from aiogram.types import LabeledPrice

            amount_rial = amount * TOMAN_TO_RIAL
            prices = [LabeledPrice(label=title, amount=amount_rial)]

            await self._bot.send_invoice(
                chat_id=chat_id,
                title=title,
                description=description,
                payload=payload,
                provider_token=self._provider_token,
                currency=BALE_INVOICE_CURRENCY,
                prices=prices,
            )

            logger.info(
                f"Bale invoice sent: chat_id={chat_id}, "
                f"amount_toman={amount}, amount_rial={amount_rial}, "
                f"currency={BALE_INVOICE_CURRENCY}"
            )
            return True

        except Exception as exc:
            logger.error(f"Failed to send Bale invoice: {exc}")
            raise Exception(f"Failed to send Bale invoice: {exc}") from exc

    async def answer_pre_checkout_query(
        self, query_id: str, ok: bool, error_message: str | None = None
    ) -> bool:
        """
        Answer pre-checkout query from Bale.

        Args:
            query_id: Pre-checkout query ID
            ok: Whether to approve the payment
            error_message: Error message if not approved

        Returns:
            True if answer sent successfully
        """
        try:
            await self._bot.answer_pre_checkout_query(
                pre_checkout_query_id=query_id,
                ok=ok,
                error_message=error_message,
            )
            logger.info(f"Pre-checkout query answered: query_id={query_id}, ok={ok}")
            return True

        except Exception as exc:
            logger.error(f"Failed to answer pre-checkout query: {exc}")
            raise Exception(f"Failed to answer pre-checkout query: {exc}") from exc
