"""Shared ASR segment/word extraction for provider adapters.

Both transports (OpenAI-compatible objects and whisper.cpp JSON dicts) are
normalized to plain dicts and parsed by this one implementation, so segment
validation rules (non-empty text, ``end >= start``, numeric coercion) live
in exactly one place.
"""

from __future__ import annotations

from typing import Any

from sootak.platform.asr.contracts import AsrSegment, AsrWord


def _seconds(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _span(raw: dict[str, Any]) -> tuple[float, float] | None:
    start = _seconds(raw.get("start_sec", raw.get("start")))
    end = _seconds(raw.get("end_sec", raw.get("end")))
    if start is None or end is None or end < start:
        return None
    return start, end


def _word(raw: object) -> AsrWord | None:
    if not isinstance(raw, dict):
        return None
    span = _span(raw)
    text = str(raw.get("word", raw.get("text", ""))).strip()
    if span is None or not text:
        return None
    return AsrWord(text, span[0], span[1])


def _segment(raw: object) -> AsrSegment | None:
    if not isinstance(raw, dict):
        return None
    span = _span(raw)
    text = str(raw.get("text", "")).strip()
    if span is None or not text:
        return None
    raw_words = raw.get("words")
    words = (
        tuple(word for item in raw_words if (word := _word(item)) is not None)
        if isinstance(raw_words, list)
        else ()
    )
    return AsrSegment(text, span[0], span[1], words)


def segments_from_dicts(raw_segments: object) -> tuple[AsrSegment, ...]:
    """Parse provider segment dicts (whisper.cpp wire shape) into segments."""
    if not isinstance(raw_segments, list):
        return ()
    return tuple(seg for item in raw_segments if (seg := _segment(item)) is not None)


def _object_to_dict(raw: object) -> dict[str, Any]:
    """Convert an SDK response object (segment/word) to the dict shape above."""
    raw_words = getattr(raw, "words", None)
    words = (
        [
            {
                "word": getattr(word, "word", ""),
                "start": getattr(word, "start", None),
                "end": getattr(word, "end", None),
            }
            for word in raw_words
        ]
        if isinstance(raw_words, list)
        else []
    )
    return {
        "text": getattr(raw, "text", ""),
        "start": getattr(raw, "start", None),
        "end": getattr(raw, "end", None),
        "words": words,
    }


def segments_from_response(response: object) -> tuple[AsrSegment, ...]:
    """Parse an OpenAI-compatible response object's ``segments`` attribute."""
    raw_segments = getattr(response, "segments", None)
    if not isinstance(raw_segments, list):
        return ()
    return segments_from_dicts([_object_to_dict(segment) for segment in raw_segments])
