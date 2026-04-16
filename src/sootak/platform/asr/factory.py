from sootak.common.config import get_settings
from sootak.common.errors import ValidationError
from sootak.platform.asr.contracts import AsrAdapter
from sootak.platform.asr.fallback import FallbackAsrAdapter
from sootak.platform.asr.openai_api import OpenAiAsrAdapter


def build_asr_adapter() -> AsrAdapter:
    settings = get_settings()
    if settings.asr_fallback_on_error:
        return FallbackAsrAdapter()
    if settings.asr_provider == "openai_whisper":
        return OpenAiAsrAdapter()
    raise ValidationError(f"Unsupported ASR provider: {settings.asr_provider}")
