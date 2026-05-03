"""Abstract payment gateway interface and contracts."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Any


class PaymentStatus(Enum):
    """Payment status enum."""
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


@dataclass(frozen=True)
class PaymentRequest:
    """Payment request data."""
    amount: int  # Amount in smallest currency unit (e.g., Toman)
    description: str
    callback_url: str
    user_id: str
    transaction_id: str
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class PaymentInitiationResult:
    """Result of payment initiation."""
    gateway_transaction_id: str  # Gateway's transaction/authority ID
    payment_url: str | None  # URL to redirect user (for web gateways)
    requires_redirect: bool  # Whether user needs to be redirected
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class PaymentVerificationRequest:
    """Payment verification request data."""
    gateway_transaction_id: str  # Gateway's transaction/authority ID
    amount: int  # Amount to verify
    callback_data: dict[str, Any] | None = None  # Data from callback


@dataclass(frozen=True)
class PaymentVerificationResult:
    """Result of payment verification."""
    verified: bool
    gateway_reference_id: str | None  # Gateway's final reference/receipt ID
    status: PaymentStatus
    error_code: str | None = None
    error_message: str | None = None
    metadata: dict[str, Any] | None = None


class PaymentGatewayPort(ABC):
    """
    Abstract payment gateway interface.
    
    All payment gateway implementations must implement this interface.
    This allows easy addition of new payment providers without changing
    the payment service logic.
    """
    
    @abstractmethod
    async def initiate_payment(self, request: PaymentRequest) -> PaymentInitiationResult:
        """
        Initiate a payment with the gateway.
        
        Args:
            request: Payment request data
        
        Returns:
            PaymentInitiationResult with gateway transaction ID and payment URL
        
        Raises:
            PaymentGatewayError: If initiation fails
        """
        pass
    
    @abstractmethod
    async def verify_payment(
        self, request: PaymentVerificationRequest
    ) -> PaymentVerificationResult:
        """
        Verify a payment with the gateway.
        
        Args:
            request: Verification request data
        
        Returns:
            PaymentVerificationResult with verification status
        
        Raises:
            PaymentGatewayError: If verification fails
        """
        pass
    
    @abstractmethod
    def get_gateway_name(self) -> str:
        """Get the name of this payment gateway."""
        pass


class PaymentGatewayError(Exception):
    """Base exception for payment gateway errors."""
    
    def __init__(
        self,
        message: str,
        gateway_name: str,
        error_code: str | None = None,
        is_retryable: bool = False,
    ):
        super().__init__(message)
        self.gateway_name = gateway_name
        self.error_code = error_code
        self.is_retryable = is_retryable
