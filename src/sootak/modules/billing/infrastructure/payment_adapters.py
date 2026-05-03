"""Payment gateway adapters for billing module."""

import logging
from typing import Any

import httpx
from aiogram import Bot

from sootak.common.config import get_settings
from sootak.modules.billing.domain.ports import (
    PaymentCallbackRequest,
    PaymentCallbackResult,
    PaymentGatewayPort,
    PaymentInitiationRequest,
    PaymentInitiationResult,
    PaymentVerificationRequest,
    PaymentVerificationResult,
)

logger = logging.getLogger(__name__)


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
        # Extract callback parameters
        status = request.callback_data.get("status")
        authority = request.callback_data.get("authority")
        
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
            amount: Amount in Toman
            description: Payment description
            callback_url: URL to redirect after payment
            metadata: Optional metadata
        
        Returns:
            dict with 'authority' and 'payment_url' keys
        
        Raises:
            Exception: If payment request fails
        """
        url = f"{self._base_url}/request.json"
        payload = {
            "merchant_id": self._merchant_id,
            "amount": amount,
            "description": description,
            "callback_url": callback_url,
        }
        if metadata:
            payload["metadata"] = metadata
        
        try:
            response = await self._http_client.post(url, json=payload)
            response.raise_for_status()
            data = response.json()
            
            if data.get("data", {}).get("code") == 100:
                authority = data["data"]["authority"]
                if self._sandbox:
                    payment_url = f"https://sandbox.zarinpal.com/pg/StartPay/{authority}"
                else:
                    payment_url = f"https://www.zarinpal.com/pg/StartPay/{authority}"
                
                logger.info(f"Zarinpal payment requested: authority={authority}")
                return {
                    "authority": authority,
                    "payment_url": payment_url,
                }
            else:
                error_code = data.get("errors", {}).get("code", "unknown")
                error_message = data.get("errors", {}).get("message", "Unknown error")
                logger.error(f"Zarinpal request failed: {error_code} - {error_message}")
                raise Exception(f"Zarinpal error: {error_code} - {error_message}")
        
        except httpx.HTTPError as exc:
            logger.error(f"Zarinpal HTTP error: {exc}")
            raise Exception(f"Zarinpal HTTP error: {exc}") from exc
    
    async def verify_payment_legacy(self, authority: str, amount: int) -> dict[str, Any]:
        """
        Verify a payment with Zarinpal.
        
        Args:
            authority: Payment authority from request
            amount: Amount in Toman (must match original amount)
        
        Returns:
            dict with verification details including 'ref_id'
        
        Raises:
            Exception: If verification fails
        """
        url = f"{self._base_url}/verify.json"
        payload = {
            "merchant_id": self._merchant_id,
            "amount": amount,
            "authority": authority,
        }
        
        try:
            response = await self._http_client.post(url, json=payload)
            response.raise_for_status()
            data = response.json()
            
            if data.get("data", {}).get("code") == 100:
                ref_id = data["data"]["ref_id"]
                card_pan = data["data"].get("card_pan")
                logger.info(f"Zarinpal payment verified: ref_id={ref_id}, authority={authority}")
                return {
                    "ref_id": ref_id,
                    "card_pan": card_pan,
                    "authority": authority,
                    "verified": True,
                }
            else:
                error_code = data.get("data", {}).get("code", "unknown")
                logger.warning(f"Zarinpal verification failed: {error_code}, authority={authority}")
                return {
                    "authority": authority,
                    "verified": False,
                    "error_code": error_code,
                }
        
        except httpx.HTTPError as exc:
            logger.error(f"Zarinpal verification HTTP error: {exc}")
            raise Exception(f"Zarinpal HTTP error: {exc}") from exc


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
            # Handle pre-checkout query
            query_id = request.callback_data.get("id")
            payload = request.callback_data.get("invoice_payload")
            
            if payload != request.transaction_id:
                return PaymentCallbackResult(
                    success=False,
                    should_complete_transaction=False,
                    error_message="Transaction ID mismatch",
                )
            
            # Approve pre-checkout
            try:
                await self.answer_pre_checkout_query(query_id=query_id, ok=True)
                return PaymentCallbackResult(
                    success=True,
                    should_complete_transaction=False,  # Don't complete yet
                    error_message=None,
                )
            except Exception as exc:
                return PaymentCallbackResult(
                    success=False,
                    should_complete_transaction=False,
                    error_message=str(exc),
                )
        
        elif callback_type == "successful_payment":
            # Handle successful payment
            return PaymentCallbackResult(
                success=True,
                should_complete_transaction=True,
                error_message=None,
            )
        
        else:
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
            amount: Amount in Toman
            payload: Internal payload for tracking
        
        Returns:
            True if invoice sent successfully
        
        Raises:
            Exception: If sending invoice fails
        """
        try:
            # Bale uses Toman directly (no conversion needed)
            # Create price list (Bale expects list of LabeledPrice)
            from aiogram.types import LabeledPrice
            
            prices = [LabeledPrice(label=title, amount=amount)]
            
            await self._bot.send_invoice(
                chat_id=chat_id,
                title=title,
                description=description,
                payload=payload,
                provider_token=self._provider_token,
                currency="IRR",
                prices=prices,
            )
            
            logger.info(f"Bale invoice sent: chat_id={chat_id}, amount={amount}")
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
