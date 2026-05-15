import aiofiles
from aiopathlib import AsyncPath
from openai import APIConnectionError, APITimeoutError, AsyncOpenAI
from openai._types import omit

from sootak.common.config import get_settings
from sootak.common.errors import ValidationError


class OpenAiAsrAdapter:
    def __init__(self) -> None:
        self._settings = get_settings()
        self._client = AsyncOpenAI(
            api_key=self._settings.asr_api_key,
            base_url=self._settings.asr_api_base_url,
            timeout=self._settings.asr_timeout_sec,
        )

    async def transcribe_file(self, *, file_path: str, language_hint: str | None) -> str:
        if not self._settings.asr_api_key:
            raise ValidationError("ASR_API_KEY is required")

        path = AsyncPath(file_path)
        async with aiofiles.open(path, "rb") as file_obj:
            audio_bytes = await file_obj.read()
        try:
            response = await self._client.audio.transcriptions.create(
                model=self._settings.asr_model,
                file=(path.name, audio_bytes, "application/octet-stream"),
                language=language_hint if language_hint is not None else omit,
            )
        except APITimeoutError as exc:
            raise TimeoutError(str(exc) or "asr request timed out") from exc
        except APIConnectionError as exc:
            raise OSError(str(exc) or "asr transport error") from exc
        text = getattr(response, "text", "") or ""
        return text.strip()
