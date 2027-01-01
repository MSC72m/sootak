"""Payment gateway error type.

The live payment DTOs and ``PaymentGatewayPort`` protocol live in
``sootak.modules.billing.domain.ports``; this module keeps only the
structured error that adapters raise and callers catch.
"""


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
