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
