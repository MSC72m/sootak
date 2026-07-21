import time

import aiofiles
from aiopathlib import AsyncPath
from openai import APIConnectionError, APITimeoutError, AsyncOpenAI
from openai._types import omit

from sootak.common.config import get_settings
from sootak.common.errors import ValidationError
from sootak.platform.asr.contracts import AsrSegment, AsrTranscriptionResult, AsrWord
from sootak.platform.asr.dictionary import build_dictionary_prompt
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

    async def transcribe_file(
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
        try:
            if self.provider == "openai_whisper":
                if dictionary_prompt:
                    response = await self._client.audio.transcriptions.create(
                        model=self.model,
                        file=(path.name, audio_bytes, "application/octet-stream"),
                        language=language if language is not None else omit,
                        prompt=dictionary_prompt,
                        response_format="verbose_json",
                        timestamp_granularities=["word"],
                    )
                else:
                    response = await self._client.audio.transcriptions.create(
                        model=self.model,
                        file=(path.name, audio_bytes, "application/octet-stream"),
                        language=language if language is not None else omit,
                        response_format="verbose_json",
                        timestamp_granularities=["word"],
                    )
            elif dictionary_prompt:
                response = await self._client.audio.transcriptions.create(
                    model=self.model,
                    file=(path.name, audio_bytes, "application/octet-stream"),
                    language=language if language is not None else omit,
                    prompt=dictionary_prompt,
                )
            else:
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
        return AsrTranscriptionResult(
            text=text.strip(),
            provider=self.provider,
            model=self.model,
            latency_ms=max(0.0, (time.monotonic() - started) * 1000.0),
            dictionary_prompt=dictionary_prompt,
            segments=_segments_from_response(response),
        )


def _segments_from_response(response: object) -> tuple[AsrSegment, ...]:
    raw_segments = getattr(response, "segments", None)
    if not isinstance(raw_segments, list):
        return ()
    segments: list[AsrSegment] = []
    for raw_segment in raw_segments:
        text = str(getattr(raw_segment, "text", "")).strip()
        try:
            start_sec = float(raw_segment.start)
            end_sec = float(raw_segment.end)
        except (AttributeError, TypeError, ValueError):
            continue
        raw_words = getattr(raw_segment, "words", None)
        words: list[AsrWord] = []
        if isinstance(raw_words, list):
            for raw_word in raw_words:
                word_text = str(getattr(raw_word, "word", "")).strip()
                try:
                    word_start_sec = float(raw_word.start)
                    word_end_sec = float(raw_word.end)
                except (AttributeError, TypeError, ValueError):
                    continue
                if word_text and word_end_sec >= word_start_sec:
                    words.append(AsrWord(word_text, word_start_sec, word_end_sec))
        if text and end_sec >= start_sec:
            segments.append(AsrSegment(text, start_sec, end_sec, tuple(words)))
    return tuple(segments)
