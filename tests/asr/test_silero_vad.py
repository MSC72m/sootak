import math
import wave

import numpy as np
import pytest

from sootak.modules.audio_chunking.media import NormalizedWav
from sootak.modules.audio_chunking.silero import SileroVadModelError, SileroVadSegmenter


class _FakeSileroSession:
    def run(self, _output_names, inputs):
        samples = inputs["input"]
        probability = 0.9 if float(np.mean(np.abs(samples))) > 0.05 else 0.05
        return [np.array([[probability]], dtype=np.float32), inputs["state"]]


def _write_fixture(path) -> None:
    sample_rate = 16000
    t = np.arange(sample_rate, dtype=np.float32) / sample_rate
    speech = (0.3 * np.sin(2 * math.pi * 220 * t) * 32767).astype(np.int16)
    silence = np.zeros(sample_rate // 2, dtype=np.int16)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(np.concatenate((speech, silence, speech)).tobytes())


def test_silero_segments_streaming_wav_with_padding(monkeypatch, tmp_path) -> None:
    wav_path = tmp_path / "fixture.wav"
    _write_fixture(wav_path)
    monkeypatch.setattr(
        "sootak.modules.audio_chunking.silero._load_session",
        lambda _model_path: _FakeSileroSession(),
    )
    segmenter = SileroVadSegmenter(
        model_path="unused-by-fake.onnx",
        threshold=0.5,
        exit_threshold=0.35,
        min_speech_sec=0.2,
        min_silence_sec=0.2,
        speech_pad_sec=0.1,
        merge_gap_sec=0.1,
    )

    segments = segmenter.find_speech(reader=NormalizedWav(str(wav_path)), window_bytes=777)

    assert len(segments) == 2
    assert segments[0].start_sec == 0.0
    assert segments[0].end_sec == pytest.approx(1.1, abs=0.06)
    assert segments[1].start_sec == pytest.approx(1.4, abs=0.06)
    assert segments[1].peak_probability == pytest.approx(0.9)


def test_silero_model_path_is_required(tmp_path) -> None:
    segmenter = SileroVadSegmenter(
        model_path=str(tmp_path / "missing.onnx"),
        threshold=0.5,
        exit_threshold=0.35,
        min_speech_sec=0.2,
        min_silence_sec=0.2,
        speech_pad_sec=0.1,
        merge_gap_sec=0.1,
    )
    wav_path = tmp_path / "fixture.wav"
    _write_fixture(wav_path)

    with pytest.raises(SileroVadModelError, match="model not found"):
        segmenter.find_speech(reader=NormalizedWav(str(wav_path)), window_bytes=4096)
