"""Self-hosted whisper.cpp HTTP adapter (OpenWhispr Mechanism 18)."""

from __future__ import annotations

import time

import aiofiles
import httpx

from sootak.common.config import get_settings
from sootak.common.errors import ValidationError
from sootak.common.tracing import get_tracer
from sootak.platform.asr.contracts import AsrTranscriptionResult, base_language_code
from sootak.platform.asr.dictionary import build_dictionary_prompt
from sootak.platform.asr.segments import segments_from_dicts


class WhisperCppAsrAdapter:
    """Transcribe normalized WAV chunks through ``whisper-server /inference``."""

    provider = "whisper_cpp"

    def __init__(self, *, client: httpx.AsyncClient | None = None) -> None:
        self._settings = get_settings()
        self.model = self._settings.asr_whisper_cpp_model
        self._client = client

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
        if not self._settings.asr_whisper_cpp_enabled:
            raise ValidationError("ASR_WHISPER_CPP_ENABLED must be true for whisper_cpp")

        language = base_language_code(language_hint) or "auto"
        dictionary_prompt = build_dictionary_prompt(
            dictionary_terms, max_chars=self._settings.asr_dictionary_prompt_max_chars
        )
        async with aiofiles.open(file_path, "rb") as file_obj:
            audio_bytes = await file_obj.read()

        data = {"language": language, "response_format": "json"}
        if dictionary_prompt:
            data["prompt"] = dictionary_prompt
        files = {"file": ("audio.wav", audio_bytes, "audio/wav")}
        url = self._settings.asr_whisper_cpp_url.rstrip("/") + "/inference"
        started = time.monotonic()
        try:
            if self._client is None:
                timeout = httpx.Timeout(self._settings.asr_whisper_cpp_timeout_sec)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.post(url, data=data, files=files)
            else:
                response = await self._client.post(url, data=data, files=files)
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise TimeoutError(str(exc) or "whisper.cpp request timed out") from exc
        except httpx.HTTPError as exc:
            raise OSError(str(exc) or "whisper.cpp transport error") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise ValueError("whisper.cpp returned invalid JSON") from exc
        text = payload.get("text", "") if isinstance(payload, dict) else ""
        return AsrTranscriptionResult(
            text=str(text).strip(),
            provider=self.provider,
            model=self.model,
            latency_ms=max(0.0, (time.monotonic() - started) * 1000.0),
            dictionary_prompt=dictionary_prompt,
            segments=segments_from_dicts(payload.get("segments") if isinstance(payload, dict) else None),
            language=str(payload.get("language") or "") or None if isinstance(payload, dict) else None,
        )


