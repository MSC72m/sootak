"""ASR adapter construction: provider selection + fallback chain.

The fallback adapter tries each leg in order and re-raises the last
exception so the worker can classify retryable vs terminal failures.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sootak.common.config import get_settings
from sootak.common.errors import ValidationError
from sootak.platform.asr.openai_api import OpenAiAsrAdapter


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


def _build_single(provider: str, model: str) -> AsrAdapter:
    if provider in ("openai_whisper", "scribe_v2"):
        return OpenAiAsrAdapter(model=model, provider=provider)
    if provider == "whisper_cpp":
        if not get_settings().asr_whisper_cpp_enabled:
            raise ValidationError("ASR_WHISPER_CPP_ENABLED is required for whisper_cpp")
        from sootak.platform.asr.whisper_cpp import WhisperCppAsrAdapter

        return WhisperCppAsrAdapter()
    raise ValidationError(f"Unsupported ASR provider: {provider}")


def build_asr_adapter() -> AsrAdapter:
    """Build the ASR adapter, wrapping a real fallback chain when enabled.

    Chain = [primary, secondary]. ``asr_fallback_on_error`` toggles the
    secondary leg; ``asr_secondary_provider == "none"`` disables it explicitly.
    """
    settings = get_settings()
    primary = _build_single(settings.asr_provider, settings.asr_model)

    if not settings.asr_fallback_on_error or settings.asr_secondary_provider == "none":
        return primary

    secondary = _build_single(settings.asr_secondary_provider, settings.asr_secondary_model)
    return FallbackAsrAdapter([primary, secondary])
