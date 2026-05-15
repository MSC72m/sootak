from dataclasses import dataclass

from sootak.modules.transcription.domain.failures import FailureCause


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
