import aiofiles
from aiopathlib import AsyncPath
from openai import APIConnectionError, APITimeoutError, AsyncOpenAI
from openai._types import omit

from sootak.common.config import get_settings
from sootak.common.errors import ValidationError
from sootak.platform.asr.language import base_language_code


class OpenAiAsrAdapter:
    """OpenAI-compatible transcription adapter (Whisper, Scribe, etc.).

    Model-agnostic: the concrete model is injected so the same transport can be
    reused as both the primary (e.g. ``scribe_v2``) and the secondary
    (e.g. ``whisper-1``) leg of the fallback chain.
    """

    def __init__(self, *, model: str | None = None, provider: str = "openai_whisper") -> None:
        self._settings = get_settings()
        self.provider = provider
        self.model = model or self._settings.asr_model
        self._client = AsyncOpenAI(
            api_key=self._settings.asr_api_key,
            base_url=self._settings.asr_api_base_url,
            timeout=self._settings.asr_timeout_sec,
        )

    async def transcribe_file(self, *, file_path: str, language_hint: str | None) -> str:
        if not self._settings.asr_api_key:
            raise ValidationError("ASR_API_KEY is required")

        language = base_language_code(language_hint)
        path = AsyncPath(file_path)
        async with aiofiles.open(path, "rb") as file_obj:
            audio_bytes = await file_obj.read()
        try:
            response = await self._client.audio.transcriptions.create(
                model=self.model,
                file=(path.name, audio_bytes, "application/octet-stream"),
                language=language if language is not None else omit,
            )
        except APITimeoutError as exc:
            raise TimeoutError(str(exc) or "asr request timed out") from exc
        except APIConnectionError as exc:
            raise OSError(str(exc) or "asr transport error") from exc
        text = getattr(response, "text", "") or ""
        return text.strip()
