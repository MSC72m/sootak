"""Segment assembly, subtitle rendering, and result enrichment."""

from datetime import UTC, datetime
import json
from typing import cast

import pytest

from sootak.modules.transcription.application.contracts import (
    QueuePublisherPort,
    TranscriptionRepository,
)
from sootak.modules.transcription.application.subtitles import (
    assemble_segments,
    detected_language,
    format_subtitles,
)
from sootak.modules.transcription.application.transcription_service import TranscriptionService
from sootak.modules.transcription.domain.entities import Transcription
from sootak.modules.transcription.domain.enums import SourceChannel, TranscriptionStatus


ROWS = [
    (
        1,
        {
            "language": "fa",
            "ownership": {"decode_start_sec": 25.0},
            "segments": [
                {
                    "text": "second chunk words",
                    "start_sec": 0.5,
                    "end_sec": 2.0,
                    "words": [{"text": "second", "start_sec": 0.5, "end_sec": 1.0}],
                }
            ],
        },
    ),
    (
        0,
        {
            "language": "auto",
            "ownership": {"decode_start_sec": 0.0},
            "segments": [
                {"text": "first chunk", "start_sec": 0.0, "end_sec": 1.5, "words": []},
                {"text": "", "start_sec": 2.0, "end_sec": 3.0, "words": []},
                "not-a-dict",
            ],
        },
    ),
    (2, None),
]


def test_assemble_segments_rebases_offsets_and_sorts() -> None:
    segments = assemble_segments(ROWS)
    assert [s["text"] for s in segments] == ["first chunk", "second chunk words"]
    assert segments[1]["start_sec"] == 25.5
    assert segments[1]["words"] == [{"text": "second", "start_sec": 25.5, "end_sec": 26.0}]


def test_detected_language_skips_auto() -> None:
    assert detected_language(ROWS) == "fa"
    assert detected_language([(0, {"language": "auto"})]) is None


def test_format_srt_and_vtt() -> None:
    segments = assemble_segments(ROWS)
    srt = format_subtitles(segments, "srt")
    assert srt.startswith("1\n00:00:00,000 --> 00:00:01,500\nfirst chunk\n")
    assert "00:00:25,500 --> 00:00:27,000" in srt
    vtt = format_subtitles(segments, "vtt")
    assert vtt.startswith("WEBVTT\n")
    assert "00:00:25.500 --> 00:00:27.000" in vtt


class _FakeRepo:
    def __init__(self, *, cleaned: bool = False) -> None:
        self._cleaned = cleaned

    async def get_by_id(self, transcription_id: str) -> Transcription | None:
        now = datetime.now(UTC)
        return Transcription(
            id=transcription_id,
            user_id="web:u1",
            source_channel=SourceChannel.WEB,
            status=TranscriptionStatus.COMPLETED,
            audio_object_key="raw/x.wav",
            progress_percentage=100,
            chunk_total=2,
            chunk_done=2,
            chunk_failed=0,
            assembled_until_chunk=1,
            partial_revision=1,
            partial_text="first chunk second chunk words",
            raw_complete_text="first chunk second chunk words",
            cleaned_complete_text="CLEANED" if self._cleaned else None,
            cleanup_status="ok" if self._cleaned else None,
            created_at=now,
            updated_at=now,
            canceled_at=None,
            completed_at=now,
        )

    async def list_chunk_metadata(self, transcription_id: str) -> list[tuple[int, str | None]]:
        del transcription_id
        return [(index, json.dumps(meta) if meta else None) for index, meta in ROWS]


class _FakePublisher:
    async def publish_prepare(self, **_kwargs: object) -> None:
        return None


def _service(repo: _FakeRepo) -> TranscriptionService:
    return TranscriptionService(
        repository=cast(TranscriptionRepository, repo),
        queue_publisher=cast(QueuePublisherPort, _FakePublisher()),
    )


@pytest.mark.asyncio
async def test_get_result_exposes_segments_and_language_for_raw() -> None:
    result = await _service(_FakeRepo()).get_result("trn_1")
    assert result.language == "fa"
    assert result.segments is not None
    assert [s.text for s in result.segments] == ["first chunk", "second chunk words"]
    assert result.segments[1].start_sec == 25.5


@pytest.mark.asyncio
async def test_get_result_omits_segments_for_cleaned_output() -> None:
    result = await _service(_FakeRepo(cleaned=True)).get_result("trn_1")
    assert result.output_type == "cleaned_complete"
    assert result.segments is None


@pytest.mark.asyncio
async def test_get_subtitles_renders_srt_from_raw_segments() -> None:
    content = await _service(_FakeRepo()).get_subtitles("trn_1", "srt")
    assert "00:00:25,500 --> 00:00:27,000" in content
    assert "second chunk words" in content
