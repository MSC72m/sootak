"""Self-hosted whisper.cpp HTTP adapter (OpenWhispr Mechanism 18)."""

from __future__ import annotations

import time

import aiofiles
import httpx

from sootak.common.config import get_settings
from sootak.common.errors import ValidationError
from sootak.platform.asr.contracts import AsrSegment, AsrTranscriptionResult, AsrWord
from sootak.platform.asr.dictionary import build_dictionary_prompt
from sootak.platform.asr.language import base_language_code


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
            segments=_segments_from_payload(payload),
        )


def _seconds(value: object) -> float | None:
    if not isinstance(value, str | int | float):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _segments_from_payload(payload: object) -> tuple[AsrSegment, ...]:
    if not isinstance(payload, dict):
        return ()
    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list):
        return ()
    segments: list[AsrSegment] = []
    for raw_segment in raw_segments:
        if not isinstance(raw_segment, dict):
            continue
        text = str(raw_segment.get("text", "")).strip()
        start_sec = _seconds(raw_segment.get("start_sec", raw_segment.get("start")))
        end_sec = _seconds(raw_segment.get("end_sec", raw_segment.get("end")))
        if start_sec is None or end_sec is None:
            continue
        words: list[AsrWord] = []
        raw_words = raw_segment.get("words")
        if isinstance(raw_words, list):
            for raw_word in raw_words:
                if not isinstance(raw_word, dict):
                    continue
                word_text = str(raw_word.get("word", raw_word.get("text", ""))).strip()
                word_start_sec = _seconds(raw_word.get("start_sec", raw_word.get("start")))
                word_end_sec = _seconds(raw_word.get("end_sec", raw_word.get("end")))
                if word_start_sec is None or word_end_sec is None:
                    continue
                if word_text and word_end_sec >= word_start_sec:
                    words.append(AsrWord(word_text, word_start_sec, word_end_sec))
        if text and end_sec >= start_sec:
            segments.append(AsrSegment(text, start_sec, end_sec, tuple(words)))
    return tuple(segments)
