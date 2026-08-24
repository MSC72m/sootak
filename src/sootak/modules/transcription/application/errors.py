from dataclasses import dataclass

from sootak.common.errors import SootakError
from sootak.modules.transcription.domain.failures import FailureCause


class InsufficientCreditsError(SootakError):
    """Raised when a transcription cannot be created because the user's

    available credits are insufficient to reserve the estimated cost (Req 8.1).
    Maps to HTTP 402 Payment Required through the shared SootakError handler.
    """

    code = "INSUFFICIENT_CREDITS"
    status_code = 402


class SubscriptionRequiredError(SootakError):
    """Raised when a transcription is requested without an eligible subscription.

    The subscription/welcome-trial policy (an active or grace subscription is
    required; no-subscription users may spend only unexpired welcome credits)
    was previously enforced nowhere on the live creation path, letting expired
    subscribers spend frozen credits. Maps to HTTP 403 via SootakError.
    """

    code = "SUBSCRIPTION_REQUIRED"
    status_code = 403


@dataclass(slots=True)
class RetryableWorkerError(RuntimeError):
    cause: FailureCause
    detail: str

    def __post_init__(self) -> None:
        RuntimeError.__init__(self, self.detail)


@dataclass(slots=True)
class TerminalWorkerError(RuntimeError):
    cause: FailureCause
    detail: str

    def __post_init__(self) -> None:
        RuntimeError.__init__(self, self.detail)
