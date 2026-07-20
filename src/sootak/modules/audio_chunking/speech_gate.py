"""RMS speech gate (OpenWhispr Mechanism 4).

Samples audio in fixed windows and decides whether a segment contains enough
speech to be worth sending to the ASR provider. This prevents hallucinations on
silence / room noise / breathing and saves provider cost. Thresholds mirror the
OpenWhispr defaults and are configuration-driven.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


_INT16_FULL_SCALE = 32768.0

REASON_SPEECH = "speech_detected"
REASON_SILENCE = "silence"
REASON_INSUFFICIENT = "insufficient_speech"


@dataclass(frozen=True, slots=True)
class SpeechGateDecision:
    should_transcribe: bool
    reason: str
    peak_rms: float
    peak_amp: float
    speech_windows: int
    max_consecutive_speech_windows: int


def evaluate_speech_gate(
    samples: np.ndarray,
    *,
    sample_rate: int,
    window_ms: int = 100,
    silence_rms: float = 0.002,
    window_rms: float = 0.003,
    window_peak: float = 0.02,
    strong_rms: float = 0.006,
) -> SpeechGateDecision:
    """Evaluate the speech gate over ``samples`` (int16 or float32)."""
    if samples.size == 0:
        return SpeechGateDecision(False, REASON_SILENCE, 0.0, 0.0, 0, 0)

    floats = samples.astype(np.float32)
    if samples.dtype == np.int16:
        floats = floats / _INT16_FULL_SCALE

    window_size = max(1, int(sample_rate * (window_ms / 1000.0)))
    peak_rms = 0.0
    peak_amp = 0.0
    speech_windows = 0
    consecutive = 0
    max_consecutive = 0

    for start in range(0, floats.size, window_size):
        chunk = floats[start : start + window_size]
        if chunk.size == 0:
            continue
        rms = float(np.sqrt(np.mean(np.square(chunk))))
        peak = float(np.max(np.abs(chunk)))
        peak_rms = max(peak_rms, rms)
        peak_amp = max(peak_amp, peak)

        if rms >= window_rms and peak >= window_peak:
            speech_windows += 1
            consecutive += 1
            max_consecutive = max(max_consecutive, consecutive)
        else:
            consecutive = 0

    if peak_rms < silence_rms:
        return SpeechGateDecision(
            False, REASON_SILENCE, peak_rms, peak_amp, speech_windows, max_consecutive
        )
    if speech_windows < 1 and peak_rms < strong_rms:
        return SpeechGateDecision(
            False, REASON_INSUFFICIENT, peak_rms, peak_amp, speech_windows, max_consecutive
        )
    return SpeechGateDecision(
        True, REASON_SPEECH, peak_rms, peak_amp, speech_windows, max_consecutive
    )
