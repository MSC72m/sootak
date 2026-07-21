import json

from sootak.modules.transcription.application.transcript_merge import (
    ChunkTranscript,
    merge_chunk_transcripts,
)


def _chunk(
    index: int,
    text: str,
    *,
    core_start_sec: float,
    core_end_sec: float,
    decode_start_sec: float,
    boundary_after: str,
    words: list[dict[str, object]] | None = None,
) -> ChunkTranscript:
    metadata = None
    if words is not None:
        metadata = json.dumps(
            {
                "asr": {
                    "segments": [
                        {
                            "text": text,
                            "start_sec": 0.0,
                            "end_sec": 10.0,
                            "words": words,
                        }
                    ]
                }
            }
        )
    return ChunkTranscript(
        index=index,
        text=text,
        core_start_sec=core_start_sec,
        core_end_sec=core_end_sec,
        decode_start_sec=decode_start_sec,
        boundary_after=boundary_after,
        quality_metadata=metadata,
    )


def test_word_timestamp_ownership_keeps_each_overlap_word_once() -> None:
    result = merge_chunk_transcripts(
        [
            _chunk(
                0,
                "the project is ready",
                core_start_sec=0.0,
                core_end_sec=10.0,
                decode_start_sec=0.0,
                boundary_after="forced",
                words=[
                    {"text": "the", "start_sec": 8.5, "end_sec": 8.7},
                    {"text": "project", "start_sec": 8.7, "end_sec": 9.2},
                    {"text": "is", "start_sec": 9.2, "end_sec": 9.4},
                    {"text": "ready", "start_sec": 9.4, "end_sec": 9.9},
                    {"text": "today", "start_sec": 10.0, "end_sec": 10.3},
                ],
            ),
            _chunk(
                1,
                "ready today for review",
                core_start_sec=10.0,
                core_end_sec=20.0,
                decode_start_sec=9.25,
                boundary_after="eof",
                words=[
                    {"text": "ready", "start_sec": 0.15, "end_sec": 0.55},
                    {"text": "today", "start_sec": 0.75, "end_sec": 1.05},
                    {"text": "for", "start_sec": 1.05, "end_sec": 1.25},
                    {"text": "review", "start_sec": 1.25, "end_sec": 1.75},
                ],
            ),
        ]
    )

    assert result.text == "the project is ready today for review"
    assert [decision.strategy for decision in result.decisions] == [
        "word_timestamp_ownership",
        "word_timestamp_ownership",
    ]


def test_text_only_forced_boundary_removes_only_contiguous_duplicate_prefix() -> None:
    result = merge_chunk_transcripts(
        [
            _chunk(
                0,
                "the project is ready today",
                core_start_sec=0.0,
                core_end_sec=10.0,
                decode_start_sec=0.0,
                boundary_after="forced",
            ),
            _chunk(
                1,
                "ready today for review",
                core_start_sec=10.0,
                core_end_sec=20.0,
                decode_start_sec=9.25,
                boundary_after="eof",
            ),
        ]
    )

    assert result.text == "the project is ready today for review"
    assert result.decisions[-1].removed_tokens == 2


def test_text_only_silero_gap_never_deduplicates_legitimate_repetition() -> None:
    result = merge_chunk_transcripts(
        [
            _chunk(
                0,
                "yes yes",
                core_start_sec=0.0,
                core_end_sec=10.0,
                decode_start_sec=0.0,
                boundary_after="silero_gap",
            ),
            _chunk(
                1,
                "yes this is intentional",
                core_start_sec=12.0,
                core_end_sec=20.0,
                decode_start_sec=12.0,
                boundary_after="eof",
            ),
        ]
    )

    assert result.text == "yes yes yes this is intentional"
    assert result.decisions[-1].removed_tokens == 0


def test_segment_timestamp_ownership_is_used_when_word_timing_is_absent() -> None:
    result = merge_chunk_transcripts(
        [
            _chunk(
                0,
                "the boundary phrase",
                core_start_sec=0.0,
                core_end_sec=10.0,
                decode_start_sec=0.0,
                boundary_after="forced",
                words=[],
            ),
            _chunk(
                1,
                "next sentence",
                core_start_sec=10.0,
                core_end_sec=20.0,
                decode_start_sec=9.25,
                boundary_after="eof",
                words=[],
            ),
        ]
    )

    assert result.text == "the boundary phrase next sentence"
    assert {decision.strategy for decision in result.decisions} == {"segment_timestamp_ownership"}
