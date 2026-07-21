import pytest

from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.planner import build_chunk_plan
from sootak.modules.audio_chunking.silero import SpeechSegment


def _default_config(*, overlap_sec: float = 0.75) -> ChunkConfig:
    return ChunkConfig(
        min_sec=15.0,
        target_sec=25.0,
        max_sec=40.0,
        search_radius_sec=6.0,
        forced_split_overlap_sec=overlap_sec,
    )


def _segment(start_sec: float, end_sec: float) -> SpeechSegment:
    return SpeechSegment(start_sec, end_sec, mean_probability=0.8, peak_probability=0.9)


def test_planner_uses_forced_overlap_only_when_speech_has_no_safe_gap() -> None:
    plan = build_chunk_plan(
        speech_segments=[_segment(0.0, 91.0)],
        config=_default_config(),
    )

    assert [(chunk.core_start_sec, chunk.core_end_sec) for chunk in plan] == [
        (0.0, 40.0),
        (40.0, 80.0),
        (80.0, 91.0),
    ]
    assert [chunk.boundary_after for chunk in plan] == ["forced", "forced", "eof"]
    assert plan[0].decode_end_sec == 40.75
    assert plan[1].decode_start_sec == 39.25
    assert plan[1].decode_end_sec == 80.75
    assert plan[2].decode_start_sec == 79.25


def test_planner_prefers_silero_gap_near_target_without_audio_overlap() -> None:
    plan = build_chunk_plan(
        speech_segments=[_segment(0.0, 20.0), _segment(24.0, 70.0)],
        config=_default_config(),
    )

    assert plan[0].core_end_sec == 22.0
    assert plan[0].boundary_after == "silero_gap"
    assert plan[0].decode_end_sec == plan[0].core_end_sec
    assert plan[1].decode_start_sec == plan[1].core_start_sec


def test_planner_returns_no_chunks_for_no_silero_speech() -> None:
    assert build_chunk_plan(speech_segments=[], config=_default_config()) == []


def test_planner_rejects_overlapping_speech_segments() -> None:
    with pytest.raises(ValueError, match="non-overlapping"):
        build_chunk_plan(
            speech_segments=[_segment(0.0, 10.0), _segment(9.0, 20.0)],
            config=_default_config(),
        )
