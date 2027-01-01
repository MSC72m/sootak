"""Assemble absolute-timestamp segments from per-chunk quality metadata.

Chunk workers persist each chunk's provider segments (relative to the
chunk's decode window) inside ``quality_metadata`` together with the
chunk's decode offset. This module rebases them onto the full-audio
timeline and renders SRT/VTT subtitle documents from the result.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal


if TYPE_CHECKING:
    from collections.abc import Sequence


SegmentDict = dict[str, Any]


def _float(value: object) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _absolute_words(raw_words: object, offset: float) -> list[SegmentDict]:
    if not isinstance(raw_words, list):
        return []
    words: list[SegmentDict] = []
    for word in raw_words:
        if not isinstance(word, dict):
            continue
        word_text = str(word.get("text") or "").strip()
        if not word_text:
            continue
        words.append(
            {
                "text": word_text,
                "start_sec": round(offset + _float(word.get("start_sec")), 3),
                "end_sec": round(offset + _float(word.get("end_sec")), 3),
            }
        )
    return words


def assemble_segments(
    metadata_rows: Sequence[tuple[int, dict[str, Any] | None]],
) -> list[SegmentDict]:
    """Rebase per-chunk segments onto the full-audio timeline, sorted by start."""
    segments: list[SegmentDict] = []
    for _chunk_index, metadata in metadata_rows:
        if not metadata:
            continue
        ownership = metadata.get("ownership") if isinstance(metadata.get("ownership"), dict) else {}
        offset = _float(ownership.get("decode_start_sec") if ownership else 0.0)
        raw_segments = metadata.get("segments")
        if not isinstance(raw_segments, list):
            continue
        for raw in raw_segments:
            if not isinstance(raw, dict):
                continue
            text = str(raw.get("text") or "").strip()
            if not text:
                continue
            segments.append(
                {
                    "text": text,
                    "start_sec": round(offset + _float(raw.get("start_sec")), 3),
                    "end_sec": round(offset + _float(raw.get("end_sec")), 3),
                    "words": _absolute_words(raw.get("words"), offset),
                }
            )
    segments.sort(key=lambda s: (s["start_sec"], s["end_sec"]))
    return segments


def detected_language(
    metadata_rows: Sequence[tuple[int, dict[str, Any] | None]],
) -> str | None:
    """First concrete detected language across chunks (``auto`` is not one)."""
    for _index, metadata in metadata_rows:
        if not metadata:
            continue
        language = metadata.get("language")
        if isinstance(language, str) and language and language != "auto":
            return language
    return None


def _timestamp(seconds: float, *, vtt: bool) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    sep = "." if vtt else ","
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{sep}{millis:03d}"


def format_subtitles(segments: list[SegmentDict], fmt: Literal["srt", "vtt"]) -> str:
    """Render SRT or WebVTT document from assembled segments."""
    if fmt == "vtt":
        blocks = ["WEBVTT", ""]
        for segment in segments:
            blocks.append(
                f"{_timestamp(float(segment['start_sec']), vtt=True)} --> "
                f"{_timestamp(float(segment['end_sec']), vtt=True)}"
            )
            blocks.append(str(segment["text"]))
            blocks.append("")
        return "\n".join(blocks)
    blocks = []
    for index, segment in enumerate(segments, start=1):
        blocks.append(str(index))
        blocks.append(
            f"{_timestamp(float(segment['start_sec']), vtt=False)} --> "
            f"{_timestamp(float(segment['end_sec']), vtt=False)}"
        )
        blocks.append(str(segment["text"]))
        blocks.append("")
    return "\n".join(blocks)
