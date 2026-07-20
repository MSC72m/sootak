"""Streaming silence/VAD boundary detection over a normalized WAV.

Re-expresses the energy-based candidate detection so it consumes bounded
windows from :class:`NormalizedWav` instead of a single in-memory PCM array,
while producing byte-for-byte identical candidates to the previous
``detect_candidates_from_energy`` implementation (regression-locked in tests).

An optional ``webrtc`` backend (Mechanism 5) is provided using the vendored
``webrtcvad``; Silero remains a documented future seam (needs torch).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
import math

import numpy as np

from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.media import NormalizedWav
from sootak.modules.audio_chunking.planner import CandidateBoundary


def _iter_frames(
    windows: Iterable[np.ndarray],
    *,
    frame_samples: int,
) -> Iterator[tuple[int, np.ndarray]]:
    """Yield ``(absolute_start_index, frame)`` tuples of ``frame_samples`` each.

    The final frame may be shorter, matching ``range(0, len(pcm), frame_samples)``
    slicing semantics of the original in-memory implementation.
    """
    buffer = np.array([], dtype=np.int16)
    sample_pos = 0
    for window in windows:
        if window.size == 0:
            continue
        buffer = window if buffer.size == 0 else np.concatenate([buffer, window])
        while buffer.size >= frame_samples:
            yield sample_pos, buffer[:frame_samples]
            buffer = buffer[frame_samples:]
            sample_pos += frame_samples
    if buffer.size > 0:
        yield sample_pos, buffer


def detect_candidates_streaming(
    windows: Iterable[np.ndarray],
    *,
    sample_rate: int,
    config: ChunkConfig,
) -> list[CandidateBoundary]:
    """Energy-based candidate boundaries computed from a stream of int16 windows."""
    frame_samples = max(1, int(sample_rate * (config.frame_ms / 1000.0)))
    min_silence_frames = max(1, int(config.silence_min_duration_sec / (config.frame_ms / 1000.0)))

    candidates: list[CandidateBoundary] = []
    silent_run_start: int | None = None
    silent_run_len = 0
    last_sample_end = 0

    def _emit(start_idx: int, end_idx: int) -> None:
        start_sec = start_idx / sample_rate
        end_sec = end_idx / sample_rate
        duration_sec = end_sec - start_sec
        confidence = min(1.0, 0.55 + min(0.4, duration_sec / 8.0))
        candidates.append(
            CandidateBoundary(time_sec=start_sec, confidence=confidence, source="vad_energy")
        )
        candidates.append(
            CandidateBoundary(time_sec=end_sec, confidence=confidence, source="vad_energy")
        )

    for sample_pos, frame in _iter_frames(windows, frame_samples=frame_samples):
        last_sample_end = sample_pos + frame.size
        rms = float(np.sqrt(np.mean(np.square(frame.astype(np.float32)))))
        dbfs = 20.0 * math.log10(max(rms / 32768.0, 1e-8))
        is_silent = dbfs <= config.silence_noise_db

        if is_silent:
            if silent_run_start is None:
                silent_run_start = sample_pos
                silent_run_len = 0
            silent_run_len += 1
            continue

        if silent_run_start is not None and silent_run_len >= min_silence_frames:
            _emit(silent_run_start, sample_pos)
        silent_run_start = None
        silent_run_len = 0

    if silent_run_start is not None and silent_run_len >= min_silence_frames:
        _emit(silent_run_start, last_sample_end)

    dedup: dict[tuple[int, str], CandidateBoundary] = {}
    for c in candidates:
        key = (int(round(c.time_sec * 1000)), c.source)
        prev = dedup.get(key)
        if prev is None or c.confidence > prev.confidence:
            dedup[key] = c
    return sorted(dedup.values(), key=lambda c: c.time_sec)


def detect_candidates_webrtc(
    reader: NormalizedWav,
    *,
    config: ChunkConfig,
    window_bytes: int,
    mode: int = 2,
) -> list[CandidateBoundary]:
    """Speech/silence transition boundaries via webrtcvad (Mechanism 5)."""
    import webrtcvad

    if reader.sample_rate not in (8000, 16000, 32000, 48000):
        raise ValueError("webrtc VAD requires 8/16/32/48 kHz audio")
    frame_ms = config.frame_ms if config.frame_ms in (10, 20, 30) else 30
    frame_samples = int(reader.sample_rate * (frame_ms / 1000.0))
    vad = webrtcvad.Vad(mode)

    candidates: list[CandidateBoundary] = []
    prev_speech: bool | None = None
    for sample_pos, frame in _iter_frames(
        reader.iter_windows(window_bytes=window_bytes), frame_samples=frame_samples
    ):
        if frame.size < frame_samples:
            break  # webrtcvad only accepts exact frame sizes
        is_speech = vad.is_speech(frame.tobytes(), reader.sample_rate)
        if prev_speech is not None and is_speech != prev_speech:
            candidates.append(
                CandidateBoundary(
                    time_sec=sample_pos / reader.sample_rate,
                    confidence=0.7,
                    source="vad_webrtc",
                )
            )
        prev_speech = is_speech
    return candidates


def detect_candidates(
    reader: NormalizedWav,
    *,
    config: ChunkConfig,
    window_bytes: int,
    backend: str = "energy",
) -> list[CandidateBoundary]:
    """Dispatch to the configured VAD backend over a normalized WAV."""
    if backend == "webrtc":
        return detect_candidates_webrtc(
            reader, config=config, window_bytes=window_bytes, mode=config.vad_mode
        )
    return detect_candidates_streaming(
        reader.iter_windows(window_bytes=window_bytes),
        sample_rate=reader.sample_rate,
        config=config,
    )
