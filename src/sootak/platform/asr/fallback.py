"""Real ASR provider fallback hierarchy (OpenWhispr Mechanism 19).

Tries each adapter in order and returns the first successful transcript. If
every adapter fails, the last exception is re-raised so the worker can classify
it (``TimeoutError``/``OSError`` -> retryable; anything else -> terminal).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from sootak.platform.asr.contracts import AsrAdapter, AsrTranscriptionResult


logger = logging.getLogger(__name__)


class AllProvidersFailedError(RuntimeError):
    """Raised when no adapter in the chain produced a transcript."""


class FallbackAsrAdapter:
    def __init__(self, adapters: list[AsrAdapter]) -> None:
        if not adapters:
            raise ValueError("FallbackAsrAdapter requires at least one adapter")
        self._adapters = adapters

    async def transcribe_file(
        self,
        *,
        file_path: str,
        language_hint: str | None,
        dictionary_terms: tuple[str, ...] = (),
    ) -> AsrTranscriptionResult:
        last_exc: Exception | None = None
        for index, adapter in enumerate(self._adapters):
            try:
                return await adapter.transcribe_file(
                    file_path=file_path,
                    language_hint=language_hint,
                    dictionary_terms=dictionary_terms,
                )
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "asr provider leg failed; trying fallback",
                    extra={
                        "provider": getattr(adapter, "provider", type(adapter).__name__),
                        "model": getattr(adapter, "model", "n/a"),
                        "leg_index": index,
                        "remaining": len(self._adapters) - index - 1,
                        "error": str(exc),
                    },
                )
        if last_exc is not None:
            raise last_exc
        raise AllProvidersFailedError("all transcription providers failed")
