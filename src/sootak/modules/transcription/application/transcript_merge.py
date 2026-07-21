"""The only place chunk transcripts are assembled into one raw transcript."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any

from sootak.modules.transcription.application.transcript_text import normalize_transcript


_WORD_RE = re.compile(r"\w+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class ChunkTranscript:
    index: int
    text: str
    core_start_sec: float
    core_end_sec: float
    decode_start_sec: float
    boundary_after: str
    quality_metadata: str | None


@dataclass(frozen=True, slots=True)
class MergeDecision:
    chunk_index: int
    strategy: str
    removed_tokens: int


@dataclass(frozen=True, slots=True)
class MergeResult:
    text: str
    decisions: tuple[MergeDecision, ...]


def merge_chunk_transcripts(chunks: list[ChunkTranscript]) -> MergeResult:
    """Assemble ordered chunks once, with core ownership taking precedence.

    Word timestamps are authoritative when each non-empty chunk provides them.
    Text-only providers use suffix/prefix deduplication only at forced boundaries.
    """
    ordered = sorted(chunks, key=lambda chunk: chunk.index)
    if _can_use_word_ownership(ordered):
        return _merge_by_word_ownership(ordered)
    if _can_use_segment_ownership(ordered):
        return _merge_by_segment_ownership(ordered)
    return _merge_text_only(ordered)


def _can_use_word_ownership(chunks: list[ChunkTranscript]) -> bool:
    non_empty = [chunk for chunk in chunks if normalize_transcript(chunk.text)]
    return bool(non_empty) and all(_timed_words(chunk) for chunk in non_empty)


def _can_use_segment_ownership(chunks: list[ChunkTranscript]) -> bool:
    non_empty = [chunk for chunk in chunks if normalize_transcript(chunk.text)]
    return bool(non_empty) and all(_timed_segments(chunk) for chunk in non_empty)


def _merge_by_segment_ownership(chunks: list[ChunkTranscript]) -> MergeResult:
    parts: list[str] = []
    decisions: list[MergeDecision] = []
    for chunk in chunks:
        segments = _timed_segments(chunk)
        if not segments:
            continue
        owned = [
            text
            for text, start_sec, end_sec in segments
            if chunk.core_start_sec <= ((start_sec + end_sec) / 2.0) < chunk.core_end_sec
        ]
        parts.extend(owned)
        decisions.append(
            MergeDecision(
                chunk_index=chunk.index,
                strategy="segment_timestamp_ownership",
                removed_tokens=max(0, len(segments) - len(owned)),
            )
        )
    return MergeResult(text=normalize_transcript(" ".join(parts)), decisions=tuple(decisions))


def _merge_by_word_ownership(chunks: list[ChunkTranscript]) -> MergeResult:
    parts: list[str] = []
    decisions: list[MergeDecision] = []
    for chunk in chunks:
        words = _timed_words(chunk)
        if not words:
            continue
        owned = [
            text
            for text, start_sec, end_sec in words
            if chunk.core_start_sec <= ((start_sec + end_sec) / 2.0) < chunk.core_end_sec
        ]
        parts.append(" ".join(owned))
        decisions.append(
            MergeDecision(
                chunk_index=chunk.index,
                strategy="word_timestamp_ownership",
                removed_tokens=max(0, len(words) - len(owned)),
            )
        )
    return MergeResult(text=normalize_transcript(" ".join(parts)), decisions=tuple(decisions))


def _merge_text_only(chunks: list[ChunkTranscript]) -> MergeResult:
    assembled = ""
    decisions: list[MergeDecision] = []
    previous: ChunkTranscript | None = None
    for chunk in chunks:
        current = normalize_transcript(chunk.text)
        if not current:
            previous = chunk
            continue
        removed_tokens = 0
        if assembled and previous is not None and previous.boundary_after == "forced":
            current, removed_tokens = _remove_duplicate_prefix(assembled, current)
        assembled = normalize_transcript(f"{assembled} {current}")
        decisions.append(
            MergeDecision(
                chunk_index=chunk.index,
                strategy="forced_suffix_prefix" if previous is not None else "initial",
                removed_tokens=removed_tokens,
            )
        )
        previous = chunk
    return MergeResult(text=assembled, decisions=tuple(decisions))


def _timed_words(chunk: ChunkTranscript) -> list[tuple[str, float, float]]:
    metadata = _metadata_object(chunk.quality_metadata)
    asr = metadata.get("asr")
    if not isinstance(asr, dict):
        return []
    segments = asr.get("segments")
    if not isinstance(segments, list):
        return []
    words: list[tuple[str, float, float]] = []
    for segment in segments:
        if not isinstance(segment, dict):
            return []
        raw_words = segment.get("words")
        if not isinstance(raw_words, list):
            return []
        for word in raw_words:
            if not isinstance(word, dict):
                return []
            text = normalize_transcript(str(word.get("text", "")))
            try:
                start_sec = float(word["start_sec"]) + chunk.decode_start_sec
                end_sec = float(word["end_sec"]) + chunk.decode_start_sec
            except (KeyError, TypeError, ValueError):
                return []
            if text and end_sec >= start_sec:
                words.append((text, start_sec, end_sec))
    return words


def _timed_segments(chunk: ChunkTranscript) -> list[tuple[str, float, float]]:
    metadata = _metadata_object(chunk.quality_metadata)
    asr = metadata.get("asr")
    if not isinstance(asr, dict):
        return []
    raw_segments = asr.get("segments")
    if not isinstance(raw_segments, list):
        return []
    segments: list[tuple[str, float, float]] = []
    for segment in raw_segments:
        if not isinstance(segment, dict):
            return []
        text = normalize_transcript(str(segment.get("text", "")))
        try:
            start_sec = float(segment["start_sec"]) + chunk.decode_start_sec
            end_sec = float(segment["end_sec"]) + chunk.decode_start_sec
        except (KeyError, TypeError, ValueError):
            return []
        if text and end_sec >= start_sec:
            segments.append((text, start_sec, end_sec))
    return segments


def _metadata_object(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _remove_duplicate_prefix(previous_text: str, current_text: str) -> tuple[str, int]:
    previous_words = _normalized_words(previous_text)
    current_words = _normalized_words(current_text)
    max_overlap = min(24, len(previous_words), len(current_words))
    overlap = 0
    for size in range(max_overlap, 1, -1):
        if previous_words[-size:] == current_words[:size]:
            overlap = size
            break
    if overlap == 0:
        return current_text, 0

    for words_seen, match in enumerate(_WORD_RE.finditer(current_text), start=1):
        if words_seen == overlap:
            return current_text[match.end() :].lstrip(" ,.;:!?"), overlap
    return current_text, 0


def _normalized_words(text: str) -> list[str]:
    return [match.group(0).casefold() for match in _WORD_RE.finditer(text)]
