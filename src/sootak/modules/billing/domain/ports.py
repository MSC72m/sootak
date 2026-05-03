"""
Payment gateway port abstraction for billing module.

This module defines the abstract interface that all payment gateway implementations
must follow. This allows easy addition of new payment providers without changing
the payment service logic, following the Dependency Inversion Principle.
"""

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class PaymentInitiationRequest:
    """Request data for initiating a payment."""
    
    amount: int  # Amount in smallest currency unit (Toman for Iran)
    description: str
    callback_url: str
    transaction_id: str
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class PaymentInitiationResult:
    """Result of payment initiation."""
    
    success: bool
    transaction_id: str
    gateway_payment_id: str | None  # Gateway's transaction/authority ID
    payment_url: str | None  # URL to redirect user (for web gateways)
    error_message: str | None = None


@dataclass(frozen=True)
class PaymentVerificationRequest:
    """Request data for verifying a payment."""
    
    gateway_payment_id: str  # Gateway's transaction/authority ID
    amount: int  # Amount to verify (must match original)
    transaction_id: str


@dataclass(frozen=True)
class PaymentVerificationResult:
    """Result of payment verification."""
    
    verified: bool
    ref_id: str | None  # Gateway's final reference/receipt ID
    error_code: str | None = None
    gateway_response: dict[str, Any] | None = None


@dataclass(frozen=True)
class PaymentCallbackRequest:
    """Request data for handling payment callbacks."""
    
    callback_data: dict[str, Any]  # Raw callback data from gateway
    transaction_id: str


@dataclass(frozen=True)
class PaymentCallbackResult:
    """Result of callback handling."""
    
    success: bool
    should_complete_transaction: bool  # Whether transaction should be marked complete
    error_message: str | None = None


@runtime_checkable
class PaymentGatewayPort(Protocol):
    """
    Abstract payment gateway interface.
    
    All payment gateway implementations must implement this protocol.
    This allows easy addition of new payment providers without changing
    the payment service logic.
    
    The protocol uses structural subtyping (duck typing), so implementations
    don't need to explicitly inherit from this class - they just need to
    implement the required methods with matching signatures.
    """
    
    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResult:
        """
        Initiate a payment with the gateway.
        
        Args:
            request: Payment initiation request data
        
        Returns:
            PaymentInitiationResult with gateway transaction ID and payment URL
        """
        ...
    
    async def verify_payment(
        self, request: PaymentVerificationRequest
    ) -> PaymentVerificationResult:
        """
        Verify a payment with the gateway.
        
        Args:
            request: Payment verification request data
        
        Returns:
            PaymentVerificationResult with verification status
        """
        ...
    
    async def handle_callback(
        self, request: PaymentCallbackRequest
    ) -> PaymentCallbackResult:
        """
        Handle payment callback from gateway.
        
        Args:
            request: Callback request data
        
        Returns:
            PaymentCallbackResult with handling status
        """
        ...
    
    def get_gateway_name(self) -> str:
        """Get the name of this payment gateway."""
        ...
    
    def supports_pre_checkout(self) -> bool:
        """Check if this gateway supports pre-checkout queries."""
        ...
