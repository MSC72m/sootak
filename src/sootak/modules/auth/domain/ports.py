"""Auth adapter protocol and request/response dataclasses.

This module defines the interface that all authentication providers must implement,
following the adapter pattern used for payment gateways.
"""

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class CredentialValidationRequest:
    """Request for validating platform-specific credentials.
    
    Attributes:
        credentials: Platform-specific credential string (e.g., Bale InitData)
        metadata: Optional metadata for validation context
    """
    
    credentials: str
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class CredentialValidationResult:
    """Result of credential validation.
    
    Attributes:
        valid: Whether credentials are valid
        provider_user_id: Provider's user ID if valid
        user_data: Additional user data from provider
        error_message: Error message if validation failed
    """
    
    valid: bool
    provider_user_id: str | None
    user_data: dict[str, Any] | None
    error_message: str | None = None


@dataclass(frozen=True)
class TokenExchangeRequest:
    """Request for exchanging credentials for session token.
    
    Attributes:
        credentials: Platform-specific credential string
        metadata: Optional metadata for exchange context
    """
    
    credentials: str
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class TokenExchangeResult:
    """Result of token exchange.
    
    Attributes:
        success: Whether exchange was successful
        provider_user_id: Provider's user ID if successful
        user_data: Additional user data from provider
        error_message: Error message if exchange failed
    """
    
    success: bool
    provider_user_id: str | None
    user_data: dict[str, Any] | None
    error_message: str | None = None


@runtime_checkable
class AuthAdapterPort(Protocol):
    """Protocol defining the auth adapter interface.
    
    All authentication providers must implement this protocol to integrate
    with the centralized auth service. Uses structural subtyping (Protocol)
    to allow implementations without explicit inheritance.
    """
    
    def get_provider_name(self) -> str:
        """Return the provider name (e.g., 'bale', 'telegram').
        
        Returns:
            Provider name as string
        """
        ...
    
    async def validate_credentials(
        self, request: CredentialValidationRequest
    ) -> CredentialValidationResult:
        """Validate platform-specific credentials.
        
        Args:
            request: Credential validation request
        
        Returns:
            Validation result with user data if valid
        """
        ...
    
    async def validate_webhook(
        self, headers: dict[str, str], body: bytes
    ) -> bool:
        """Validate webhook signature from platform.
        
        Args:
            headers: Request headers
            body: Request body
        
        Returns:
            True if signature is valid, False otherwise
        """
        ...
