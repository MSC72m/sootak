"""Task 5: transcript normalization + blank-audio guard."""

import pytest

from sootak.modules.transcription.application.transcript_text import (
    is_blank_audio_marker,
    normalize_transcript,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  hello   world  ", "hello world"),
        ("line one\nline two", "line one line two"),
        ("a\n\n\tb   c", "a b c"),
        ("", ""),
        (None, ""),
        ("already clean", "already clean"),
    ],
)
def test_normalize_transcript(raw, expected) -> None:
    assert normalize_transcript(raw) == expected


@pytest.mark.parametrize(
    "marker",
    ["[BLANK_AUDIO]", "[ blank_audio ]", "[blank audio]", "  [Silence] ", "(silence)"],
)
def test_blank_audio_markers_detected(marker) -> None:
    assert is_blank_audio_marker(marker) is True


@pytest.mark.parametrize("text", ["hello", "", None, "the audio was blank"])
def test_non_markers_pass_through(text) -> None:
    assert is_blank_audio_marker(text) is False
