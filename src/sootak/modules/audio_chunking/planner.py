from dataclasses import dataclass

from sootak.modules.audio_chunking.config import ChunkConfig


@dataclass(frozen=True, slots=True)
class CandidateBoundary:
    time_sec: float
    confidence: float
    source: str


@dataclass(frozen=True, slots=True)
class ChunkRecord:
    index: int
    start_sec: float
    end_sec: float
    duration_sec: float
    cut_reason: str
    selected_candidate_source: str | None
    selected_candidate_confidence: float | None


def build_chunk_plan(
    *,
    total_duration_sec: float,
    candidates: list[CandidateBoundary],
    config: ChunkConfig,
) -> list[ChunkRecord]:
    config.validate()
    if total_duration_sec <= 0:
        return []

    result: list[ChunkRecord] = []
    start_sec = 0.0
    index = 0

    sorted_candidates = sorted(candidates, key=lambda c: c.time_sec)

    while start_sec < total_duration_sec:
        min_cut = start_sec + config.min_sec
        target_cut = start_sec + config.target_sec
        max_cut = min(start_sec + config.max_sec, total_duration_sec)

        if max_cut >= total_duration_sec:
            result.append(
                ChunkRecord(
                    index=index,
                    start_sec=start_sec,
                    end_sec=total_duration_sec,
                    duration_sec=total_duration_sec - start_sec,
                    cut_reason="eof",
                    selected_candidate_source=None,
                    selected_candidate_confidence=None,
                )
            )
            break

        in_window = [c for c in sorted_candidates if min_cut <= c.time_sec <= max_cut]
        preferred_start = max(min_cut, target_cut - config.search_radius_sec)
        preferred_end = min(max_cut, target_cut + config.search_radius_sec)
        preferred = [c for c in in_window if preferred_start <= c.time_sec <= preferred_end]

        selected: CandidateBoundary | None = None
        reason = "forced_max"

        if preferred:
            selected = _pick_best(preferred, target_cut)
            reason = "target_match"
        elif in_window:
            selected = _pick_best(in_window, target_cut)
            reason = "fallback_candidate"

        if selected is None:
            end_sec = max_cut
            source = None
            confidence = None
        else:
            end_sec = selected.time_sec
            source = selected.source
            confidence = selected.confidence

        result.append(
            ChunkRecord(
                index=index,
                start_sec=start_sec,
                end_sec=end_sec,
                duration_sec=end_sec - start_sec,
                cut_reason=reason,
                selected_candidate_source=source,
                selected_candidate_confidence=confidence,
            )
        )
        start_sec = end_sec
        index += 1

    return _merge_short_tail_if_needed(result, config)


def _pick_best(candidates: list[CandidateBoundary], target_cut: float) -> CandidateBoundary:
    return sorted(
        candidates,
        key=lambda c: (-c.confidence, abs(c.time_sec - target_cut), c.time_sec),
    )[0]


def _merge_short_tail_if_needed(plan: list[ChunkRecord], config: ChunkConfig) -> list[ChunkRecord]:
    if len(plan) < 2:
        return plan
    tail = plan[-1]
    prev = plan[-2]
    if tail.duration_sec >= config.min_sec:
        return plan
    if prev.duration_sec + tail.duration_sec > config.max_sec:
        return plan
    merged = ChunkRecord(
        index=prev.index,
        start_sec=prev.start_sec,
        end_sec=tail.end_sec,
        duration_sec=tail.end_sec - prev.start_sec,
        cut_reason=tail.cut_reason,
        selected_candidate_source=tail.selected_candidate_source,
        selected_candidate_confidence=tail.selected_candidate_confidence,
    )
    rebuilt = plan[:-2] + [merged]
    return [
        ChunkRecord(
            index=i,
            start_sec=chunk.start_sec,
            end_sec=chunk.end_sec,
            duration_sec=chunk.duration_sec,
            cut_reason=chunk.cut_reason,
            selected_candidate_source=chunk.selected_candidate_source,
            selected_candidate_confidence=chunk.selected_candidate_confidence,
        )
        for i, chunk in enumerate(rebuilt)
    ]
