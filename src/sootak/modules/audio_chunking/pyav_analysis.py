import math

import av
from av.audio.resampler import AudioResampler
import numpy as np

from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.planner import CandidateBoundary


def load_mono_pcm16(input_path: str, sample_rate: int) -> tuple[np.ndarray, int, float]:
    container = av.open(input_path)
    try:
        stream = container.streams.audio[0]
        resampler = AudioResampler(
            format="s16",
            layout="mono",
            rate=sample_rate,
        )
        chunks: list[np.ndarray] = []
        for frame in container.decode(stream):
            out = resampler.resample(frame)
            if out is None:
                continue
            frames = out if isinstance(out, list) else [out]
            for rs in frames:
                arr = rs.to_ndarray()
                mono = arr[0] if arr.ndim > 1 else arr
                chunks.append(np.asarray(mono, dtype=np.int16))
        if not chunks:
            return np.array([], dtype=np.int16), sample_rate, 0.0
        pcm = np.concatenate(chunks)
        duration_sec = float(len(pcm) / sample_rate)
        return pcm, sample_rate, duration_sec
    finally:
        container.close()


def detect_candidates_from_energy(
    pcm: np.ndarray,
    sample_rate: int,
    config: ChunkConfig,
) -> list[CandidateBoundary]:
    if pcm.size == 0:
        return []

    frame_samples = max(1, int(sample_rate * (config.frame_ms / 1000.0)))
    min_silence_frames = max(1, int(config.silence_min_duration_sec / (config.frame_ms / 1000.0)))

    candidates: list[CandidateBoundary] = []
    silent_run_start: int | None = None
    silent_run_len = 0

    for frame_idx in range(0, len(pcm), frame_samples):
        frame = pcm[frame_idx : frame_idx + frame_samples]
        if frame.size == 0:
            continue
        rms = float(np.sqrt(np.mean(np.square(frame.astype(np.float32)))))
        dbfs = 20.0 * math.log10(max(rms / 32768.0, 1e-8))
        is_silent = dbfs <= config.silence_noise_db

        if is_silent:
            if silent_run_start is None:
                silent_run_start = frame_idx
                silent_run_len = 0
            silent_run_len += 1
            continue

        if silent_run_start is not None and silent_run_len >= min_silence_frames:
            start_sec = silent_run_start / sample_rate
            end_sec = frame_idx / sample_rate
            duration_sec = end_sec - start_sec
            confidence = min(1.0, 0.55 + min(0.4, duration_sec / 8.0))
            candidates.append(
                CandidateBoundary(time_sec=start_sec, confidence=confidence, source="vad_energy")
            )
            candidates.append(CandidateBoundary(time_sec=end_sec, confidence=confidence, source="vad_energy"))
        silent_run_start = None
        silent_run_len = 0

    if silent_run_start is not None and silent_run_len >= min_silence_frames:
        start_sec = silent_run_start / sample_rate
        end_sec = len(pcm) / sample_rate
        duration_sec = end_sec - start_sec
        confidence = min(1.0, 0.55 + min(0.4, duration_sec / 8.0))
        candidates.append(CandidateBoundary(time_sec=start_sec, confidence=confidence, source="vad_energy"))
        candidates.append(CandidateBoundary(time_sec=end_sec, confidence=confidence, source="vad_energy"))

    dedup: dict[tuple[int, str], CandidateBoundary] = {}
    for c in candidates:
        key = (int(round(c.time_sec * 1000)), c.source)
        prev = dedup.get(key)
        if prev is None or c.confidence > prev.confidence:
            dedup[key] = c
    return sorted(dedup.values(), key=lambda c: c.time_sec)
