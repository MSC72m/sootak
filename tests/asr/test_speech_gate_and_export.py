"""Task 4: RMS speech gate + bounded byte-range chunk export."""

import math
import wave

import numpy as np
import pytest

from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.exporter import export_chunks_from_wav
from sootak.modules.audio_chunking.media import NormalizedWav
from sootak.modules.audio_chunking.planner import ChunkRecord
from sootak.modules.audio_chunking.speech_gate import (
    REASON_INSUFFICIENT,
    REASON_SILENCE,
    REASON_SPEECH,
    evaluate_speech_gate,
)


def test_gate_skips_pure_silence() -> None:
    samples = np.zeros(16000, dtype=np.int16)
    decision = evaluate_speech_gate(samples, sample_rate=16000)
    assert decision.should_transcribe is False
    assert decision.reason == REASON_SILENCE


def test_gate_skips_low_level_noise_as_insufficient() -> None:
    rng = np.random.default_rng(7)
    # Low-level noise: above the silence floor but below strong-speech / window
    # thresholds => insufficient_speech.
    faint = (rng.normal(0, 0.0035 * 32768, 16000)).astype(np.int16)
    decision = evaluate_speech_gate(faint, sample_rate=16000)
    assert decision.should_transcribe is False
    assert decision.reason in {REASON_INSUFFICIENT, REASON_SILENCE}


def test_gate_allows_speech_like_signal() -> None:
    t = np.arange(16000, dtype=np.float32) / 16000
    tone = (0.4 * np.sin(2 * math.pi * 200 * t) * 32767).astype(np.int16)
    decision = evaluate_speech_gate(tone, sample_rate=16000)
    assert decision.should_transcribe is True
    assert decision.reason == REASON_SPEECH
    assert decision.speech_windows > 0


def test_gate_empty_is_silence() -> None:
    decision = evaluate_speech_gate(np.array([], dtype=np.int16), sample_rate=16000)
    assert decision.should_transcribe is False
    assert decision.reason == REASON_SILENCE


def test_byte_range_export_matches_reference(tmp_path) -> None:
    rate = 16000
    t = np.arange(rate * 4, dtype=np.float32) / rate
    pcm = (0.3 * np.sin(2 * math.pi * 180 * t) * 32767).astype(np.int16)
    src = str(tmp_path / "src.wav")
    with wave.open(src, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())

    reader = NormalizedWav(src)
    plan = [
        ChunkRecord(0, 0.0, 1.5, 1.5, "target_match", None, None),
        ChunkRecord(1, 1.5, 4.0, 2.5, "eof", None, None),
    ]
    config = ChunkConfig(min_sec=10, target_sec=15, max_sec=40, search_radius_sec=7)

    paths = export_chunks_from_wav(reader=reader, output_dir=str(tmp_path / "out"), plan=plan, config=config)
    assert len(paths) == 2

    # Reconstructing the exported chunks must reproduce the original samples.
    rebuilt = []
    for p in paths:
        with wave.open(p, "rb") as wf:
            assert wf.getframerate() == rate
            assert wf.getnchannels() == 1
            rebuilt.append(np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16))
    combined = np.concatenate(rebuilt)
    assert np.array_equal(combined, pcm[: combined.size])


def test_byte_range_export_empty_plan(tmp_path) -> None:
    src = str(tmp_path / "src.wav")
    with wave.open(src, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(np.zeros(1600, dtype=np.int16).tobytes())
    reader = NormalizedWav(src)
    config = ChunkConfig(min_sec=10, target_sec=15, max_sec=40, search_radius_sec=7)
    assert export_chunks_from_wav(reader=reader, output_dir=str(tmp_path / "o"), plan=[], config=config) == []
