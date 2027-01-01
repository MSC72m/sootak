import time

import aiofiles
from aiopathlib import AsyncPath
from openai import APIConnectionError, APITimeoutError, AsyncOpenAI
from openai._types import omit

from sootak.common.config import get_settings
from sootak.common.errors import ValidationError
from sootak.common.tracing import get_tracer
from sootak.platform.asr.contracts import AsrTranscriptionResult, base_language_code
from sootak.platform.asr.dictionary import build_dictionary_prompt
from sootak.platform.asr.segments import segments_from_response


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

    async def transcribe_file(
        self,
        *,
        file_path: str,
        language_hint: str | None,
        dictionary_terms: tuple[str, ...] = (),
    ) -> AsrTranscriptionResult:
        with get_tracer("sootak.asr").start_as_current_span("asr.transcribe") as span:
            span.set_attribute("asr.provider", self.provider)
            span.set_attribute("asr.model", self.model)
            return await self._transcribe_file_impl(
                file_path=file_path,
                language_hint=language_hint,
                dictionary_terms=dictionary_terms,
            )

    async def _transcribe_file_impl(
        self,
        *,
        file_path: str,
        language_hint: str | None,
        dictionary_terms: tuple[str, ...] = (),
    ) -> AsrTranscriptionResult:
        if not self._settings.asr_api_key:
            raise ValidationError("ASR_API_KEY is required")

        language = base_language_code(language_hint)
        # ``prompt`` is standardized for Whisper. Scribe v2 is deliberately not
        # sent an unsupported field; it remains model-agnostic and can use a
        # provider-specific hint mapping when one is documented.
        dictionary_prompt = (
            build_dictionary_prompt(
                dictionary_terms, max_chars=self._settings.asr_dictionary_prompt_max_chars
            )
            if self.provider == "openai_whisper"
            else None
        )
        path = AsyncPath(file_path)
        async with aiofiles.open(path, "rb") as file_obj:
            audio_bytes = await file_obj.read()
        started = time.monotonic()
        response: object
        # One call shape; provider differences are data, not duplicated calls:
        # whisper carries prompt/format/granularities, scribe carries neither
        # format nor granularities (unsupported fields are never sent).
        create_kwargs: dict[str, object] = {
            "model": self.model,
            "file": (path.name, audio_bytes, "application/octet-stream"),
            "language": language if language is not None else omit,
        }
        if self.provider == "openai_whisper":
            create_kwargs["response_format"] = "verbose_json"
            create_kwargs["timestamp_granularities"] = ["word"]
        if dictionary_prompt:
            create_kwargs["prompt"] = dictionary_prompt
        try:
            response = await self._client.audio.transcriptions.create(**create_kwargs)  # type: ignore[call-overload]  # kwargs built dynamically per provider
        except APITimeoutError as exc:
            raise TimeoutError(str(exc) or "asr request timed out") from exc
        except APIConnectionError as exc:
            raise OSError(str(exc) or "asr transport error") from exc
        text = getattr(response, "text", "") or ""
        return AsrTranscriptionResult(
            text=text.strip(),
            provider=self.provider,
            model=self.model,
            latency_ms=max(0.0, (time.monotonic() - started) * 1000.0),
            dictionary_prompt=dictionary_prompt,
            segments=segments_from_response(response),
            language=str(getattr(response, "language", "") or "") or None,
        )


