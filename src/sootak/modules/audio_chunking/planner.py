"""Silero-driven chunk planning with explicit transcript ownership."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING, Literal


if TYPE_CHECKING:
    from sootak.modules.audio_chunking.config import ChunkConfig
    from sootak.modules.audio_chunking.silero import SpeechSegment


BoundaryKind = Literal["silero_gap", "forced", "eof"]


@dataclass(frozen=True, slots=True)
class GapBoundary:
    time_sec: float
    confidence: float
    silence_duration_sec: float


@dataclass(frozen=True, slots=True)
class ChunkRecord:
    """One chunk's logical ownership and actual ASR decode ranges.

    Core ranges partition the source exactly once. Decode ranges contain context
    overlap only around a forced boundary, so merging has one unambiguous owner.
    """

    index: int
    core_start_sec: float
    core_end_sec: float
    decode_start_sec: float
    decode_end_sec: float
    boundary_after: BoundaryKind
    selected_gap_confidence: float | None

    @property
    def core_duration_sec(self) -> float:
        return self.core_end_sec - self.core_start_sec

    @property
    def decode_duration_sec(self) -> float:
        return self.decode_end_sec - self.decode_start_sec


def build_chunk_plan(
    *,
    speech_segments: list[SpeechSegment],
    config: ChunkConfig,
) -> list[ChunkRecord]:
    """Build a plan from speech only; audio without Silero speech has no chunks."""
    config.validate()
    if not speech_segments:
        return []

    segments = sorted(speech_segments, key=lambda segment: segment.start_sec)
    _validate_segments(segments)
    gaps = _gap_boundaries(segments)
    source_end_sec = segments[-1].end_sec
    core_plan: list[ChunkRecord] = []
    core_start_sec = segments[0].start_sec

    while core_start_sec < source_end_sec:
        min_cut_sec = core_start_sec + config.min_sec
        target_cut_sec = core_start_sec + config.target_sec
        max_cut_sec = min(core_start_sec + config.max_sec, source_end_sec)
        if max_cut_sec >= source_end_sec:
            core_plan.append(
                _core_chunk(
                    index=len(core_plan),
                    start_sec=core_start_sec,
                    end_sec=source_end_sec,
                    boundary_after="eof",
                    selected_gap_confidence=None,
                )
            )
            break

        candidates = [gap for gap in gaps if min_cut_sec <= gap.time_sec <= max_cut_sec]
        preferred_start_sec = max(min_cut_sec, target_cut_sec - config.search_radius_sec)
        preferred_end_sec = min(max_cut_sec, target_cut_sec + config.search_radius_sec)
        preferred = [
            gap for gap in candidates if preferred_start_sec <= gap.time_sec <= preferred_end_sec
        ]
        selected = (
            _pick_best(preferred or candidates, target_cut_sec)
            if (preferred or candidates)
            else None
        )
        if selected is None:
            core_end_sec = max_cut_sec
            boundary_after: BoundaryKind = "forced"
            confidence = None
        else:
            core_end_sec = selected.time_sec
            boundary_after = "silero_gap"
            confidence = selected.confidence

        core_plan.append(
            _core_chunk(
                index=len(core_plan),
                start_sec=core_start_sec,
                end_sec=core_end_sec,
                boundary_after=boundary_after,
                selected_gap_confidence=confidence,
            )
        )
        core_start_sec = core_end_sec

    return _apply_forced_overlap(_merge_short_tail_if_possible(core_plan, config), config)


def _core_chunk(
    *,
    index: int,
    start_sec: float,
    end_sec: float,
    boundary_after: BoundaryKind,
    selected_gap_confidence: float | None,
) -> ChunkRecord:
    return ChunkRecord(
        index=index,
        core_start_sec=start_sec,
        core_end_sec=end_sec,
        decode_start_sec=start_sec,
        decode_end_sec=end_sec,
        boundary_after=boundary_after,
        selected_gap_confidence=selected_gap_confidence,
    )


def _gap_boundaries(segments: list[SpeechSegment]) -> list[GapBoundary]:
    gaps: list[GapBoundary] = []
    for previous, following in pairwise(segments):
        duration_sec = following.start_sec - previous.end_sec
        if duration_sec <= 0:
            continue
        gaps.append(
            GapBoundary(
                time_sec=previous.end_sec + (duration_sec / 2.0),
                confidence=min(0.99, 0.70 + (duration_sec / 10.0)),
                silence_duration_sec=duration_sec,
            )
        )
    return gaps


def _pick_best(candidates: list[GapBoundary], target_cut_sec: float) -> GapBoundary:
    return min(
        candidates,
        key=lambda candidate: (
            -candidate.confidence,
            abs(candidate.time_sec - target_cut_sec),
            candidate.time_sec,
        ),
    )


def _merge_short_tail_if_possible(
    plan: list[ChunkRecord], config: ChunkConfig
) -> list[ChunkRecord]:
    if len(plan) < 2:
        return plan
    previous = plan[-2]
    tail = plan[-1]
    if tail.core_duration_sec >= config.min_sec:
        return plan
    if previous.core_duration_sec + tail.core_duration_sec > config.max_sec:
        return plan
    merged = _core_chunk(
        index=previous.index,
        start_sec=previous.core_start_sec,
        end_sec=tail.core_end_sec,
        boundary_after=tail.boundary_after,
        selected_gap_confidence=tail.selected_gap_confidence,
    )
    return [_renumber(index, chunk) for index, chunk in enumerate([*plan[:-2], merged])]


def _apply_forced_overlap(plan: list[ChunkRecord], config: ChunkConfig) -> list[ChunkRecord]:
    if len(plan) < 2 or config.forced_split_overlap_sec == 0:
        return plan
    decode_starts = [chunk.core_start_sec for chunk in plan]
    decode_ends = [chunk.core_end_sec for chunk in plan]
    for index, chunk in enumerate(plan[:-1]):
        if chunk.boundary_after != "forced":
            continue
        following = plan[index + 1]
        decode_ends[index] = min(
            following.core_end_sec,
            chunk.core_end_sec + config.forced_split_overlap_sec,
        )
        decode_starts[index + 1] = max(
            chunk.core_start_sec,
            following.core_start_sec - config.forced_split_overlap_sec,
        )
    return [
        ChunkRecord(
            index=chunk.index,
            core_start_sec=chunk.core_start_sec,
            core_end_sec=chunk.core_end_sec,
            decode_start_sec=decode_starts[index],
            decode_end_sec=decode_ends[index],
            boundary_after=chunk.boundary_after,
            selected_gap_confidence=chunk.selected_gap_confidence,
        )
        for index, chunk in enumerate(plan)
    ]


def _renumber(index: int, chunk: ChunkRecord) -> ChunkRecord:
    return ChunkRecord(
        index=index,
        core_start_sec=chunk.core_start_sec,
        core_end_sec=chunk.core_end_sec,
        decode_start_sec=chunk.core_start_sec,
        decode_end_sec=chunk.core_end_sec,
        boundary_after=chunk.boundary_after,
        selected_gap_confidence=chunk.selected_gap_confidence,
    )


def _validate_segments(segments: list[SpeechSegment]) -> None:
    for segment in segments:
        if segment.start_sec < 0 or segment.end_sec <= segment.start_sec:
            raise ValueError("speech segments must have non-negative, increasing time ranges")
    for previous, following in pairwise(segments):
        if following.start_sec < previous.end_sec:
            raise ValueError("speech segments must be non-overlapping after Silero merging")
