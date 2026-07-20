"""Task 3: streaming boundary detection must equal the in-memory implementation."""

import numpy as np
import pytest

from sootak.modules.audio_chunking.boundary import (
    detect_candidates_streaming,
    detect_candidates_webrtc,
)
from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.media import NormalizedWav
from sootak.modules.audio_chunking.planner import build_chunk_plan
from sootak.modules.audio_chunking.pyav_analysis import detect_candidates_from_energy


def _config() -> ChunkConfig:
    return ChunkConfig(
        min_sec=10.0,
        target_sec=15.0,
        max_sec=40.0,
        search_radius_sec=7.0,
        silence_noise_db=-38.0,
        silence_min_duration_sec=0.25,
        vad_enabled=True,
        vad_mode=2,
        frame_ms=30,
    )


def _synthetic_pcm(sample_rate: int = 16000) -> np.ndarray:
    rng = np.random.default_rng(1234)
    loud = (rng.normal(0, 6000, sample_rate * 3)).astype(np.int16)  # 3s speech-like
    silence = np.zeros(sample_rate * 1, dtype=np.int16)  # 1s silence
    return np.concatenate([loud, silence, loud, silence, loud])


def _windows(pcm: np.ndarray, size: int) -> list[np.ndarray]:
    return [pcm[i : i + size] for i in range(0, len(pcm), size)]


@pytest.mark.parametrize("window_size", [777, 4096, 16000, 100000])
def test_streaming_matches_in_memory(window_size: int) -> None:
    pcm = _synthetic_pcm()
    config = _config()

    reference = detect_candidates_from_energy(pcm, 16000, config)
    streamed = detect_candidates_streaming(
        _windows(pcm, window_size), sample_rate=16000, config=config
    )

    assert len(streamed) == len(reference)
    for a, b in zip(streamed, reference, strict=True):
        assert a.time_sec == pytest.approx(b.time_sec)
        assert a.confidence == pytest.approx(b.confidence)
        assert a.source == b.source


def test_streaming_produces_same_chunk_plan() -> None:
    pcm = _synthetic_pcm()
    config = _config()
    total = len(pcm) / 16000

    ref_plan = build_chunk_plan(
        total_duration_sec=total,
        candidates=detect_candidates_from_energy(pcm, 16000, config),
        config=config,
    )
    stream_plan = build_chunk_plan(
        total_duration_sec=total,
        candidates=detect_candidates_streaming(_windows(pcm, 4096), sample_rate=16000, config=config),
        config=config,
    )
    assert [(c.start_sec, c.end_sec, c.cut_reason) for c in stream_plan] == [
        (c.start_sec, c.end_sec, c.cut_reason) for c in ref_plan
    ]


def test_webrtc_backend_runs(tmp_path) -> None:
    import wave

    pcm = _synthetic_pcm()
    wav_path = str(tmp_path / "s.wav")
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(pcm.tobytes())

    reader = NormalizedWav(wav_path)
    candidates = detect_candidates_webrtc(
        reader, config=_config(), window_bytes=64 * 1024, mode=2
    )
    # Signal alternates loud/silence => webrtc should find transition boundaries.
    assert all(c.source == "vad_webrtc" for c in candidates)
    assert len(candidates) >= 1
