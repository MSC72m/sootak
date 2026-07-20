"""Transcript text normalization and blank-audio guard (OpenWhispr Mechanism 11).

Standardizes raw ASR output before assembly/cleanup: newlines become spaces,
repeated whitespace collapses, and known "blank audio" markers are treated as
no speech so they never contaminate the assembled transcript.
"""

from __future__ import annotations


_BLANK_AUDIO_MARKERS = {
    "[blank_audio]",
    "[ blank_audio ]",
    "[blank audio]",
    "[silence]",
    "(silence)",
}


def normalize_transcript(text: str | None) -> str:
    """Collapse whitespace/newlines and trim, matching ``normalizeWhitespace``."""
    return " ".join((text or "").replace("\n", " ").split()).strip()


def is_blank_audio_marker(text: str | None) -> bool:
    """True when the transcript is only a blank-audio placeholder."""
    return (text or "").strip().lower() in _BLANK_AUDIO_MARKERS
