from __future__ import annotations


class AiClientError(RuntimeError):
    pass


class AiRateLimitError(AiClientError):
    def __init__(self, message: str = "rate limited", retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class AiTimeoutError(AiClientError):
    pass


class AiAPIError(AiClientError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class AiConnectionError(AiClientError):
    pass


class AiValidationError(AiClientError):
    pass


class ToolLoopError(RuntimeError):
    pass


class UnknownToolError(ToolLoopError):
    pass


class ToolLoopExceededError(ToolLoopError):
    pass
