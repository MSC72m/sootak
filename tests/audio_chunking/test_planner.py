from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.planner import CandidateBoundary, build_chunk_plan


def _default_config() -> ChunkConfig:
    return ChunkConfig(
        min_sec=15.0,
        target_sec=25.0,
        max_sec=40.0,
        search_radius_sec=6.0,
    )


def test_planner_forces_max_when_no_candidates() -> None:
    plan = build_chunk_plan(
        total_duration_sec=91.0,
        candidates=[],
        config=_default_config(),
    )

    assert len(plan) == 3
    assert plan[0].start_sec == 0.0
    assert plan[0].end_sec == 40.0
    assert plan[0].cut_reason == "forced_max"
    assert plan[1].start_sec == 40.0
    assert plan[1].end_sec == 80.0
    assert plan[1].cut_reason == "forced_max"
    assert plan[2].start_sec == 80.0
    assert plan[2].end_sec == 91.0
    assert plan[2].cut_reason == "eof"


def test_planner_prefers_best_candidate_in_preferred_window() -> None:
    candidates = [
        CandidateBoundary(time_sec=18.0, confidence=0.90, source="silence"),
        CandidateBoundary(time_sec=26.0, confidence=0.80, source="silence"),
        CandidateBoundary(time_sec=24.8, confidence=0.80, source="silence"),
    ]
    plan = build_chunk_plan(
        total_duration_sec=70.0,
        candidates=candidates,
        config=_default_config(),
    )

    assert plan[0].end_sec == 24.8
    assert plan[0].cut_reason == "target_match"
    assert plan[0].selected_candidate_source == "silence"


def test_planner_uses_fallback_candidate_when_preferred_missing() -> None:
    candidates = [
        CandidateBoundary(time_sec=16.0, confidence=0.7, source="silence"),
    ]
    plan = build_chunk_plan(
        total_duration_sec=60.0,
        candidates=candidates,
        config=_default_config(),
    )

    assert plan[0].end_sec == 16.0
    assert plan[0].cut_reason == "fallback_candidate"
