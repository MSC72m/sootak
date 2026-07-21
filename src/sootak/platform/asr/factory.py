from sootak.common.config import get_settings
from sootak.common.errors import ValidationError
from sootak.platform.asr.contracts import AsrAdapter
from sootak.platform.asr.fallback import FallbackAsrAdapter
from sootak.platform.asr.openai_api import OpenAiAsrAdapter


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
