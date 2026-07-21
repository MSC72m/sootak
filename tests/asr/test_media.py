"""Task 2: media normalization + bounded WAV reader (OOM root-cause fix)."""

import math
from pathlib import Path
import wave

import numpy as np
import pytest

from sootak.modules.audio_chunking.ffmpeg_analysis import probe_media_duration
from sootak.modules.audio_chunking.media import (
    AudioMetadata,
    MediaNormalizationError,
    NormalizedWav,
    normalize_to_wav,
)


FIXTURE_WAV = Path(__file__).resolve().parents[1] / "fixtures" / "harvard.wav"


def _write_sine_wav(path: str, *, seconds: float, rate: int = 16000, freq: float = 220.0) -> None:
    n = int(seconds * rate)
    t = np.arange(n, dtype=np.float32) / rate
    samples = (0.5 * np.sin(2 * math.pi * freq * t) * 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(samples.tobytes())


def test_normalized_wav_metadata(tmp_path) -> None:
    wav_path = str(tmp_path / "sine.wav")
    _write_sine_wav(wav_path, seconds=3.0, rate=16000)

    reader = NormalizedWav(wav_path)
    assert reader.sample_rate == 16000
    assert reader.channels == 1
    assert reader.sample_width_bytes == 2
    assert reader.frame_count == 48000
    assert reader.duration_sec == pytest.approx(3.0, abs=0.01)


def test_read_range_matches_reference(tmp_path) -> None:
    wav_path = str(tmp_path / "sine.wav")
    _write_sine_wav(wav_path, seconds=2.0, rate=16000)

    reader = NormalizedWav(wav_path)
    segment = reader.read_range(start_sec=0.5, end_sec=1.0)
    assert segment.dtype == np.int16
    assert segment.size == pytest.approx(8000, abs=2)

    # Reference: read the whole file once and slice, must be identical.
    with wave.open(wav_path, "rb") as wf:
        full = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    expected = full[int(0.5 * 16000) : int(1.0 * 16000)]
    assert np.array_equal(segment, expected)


def test_iter_windows_is_bounded_and_complete(tmp_path) -> None:
    wav_path = str(tmp_path / "sine.wav")
    _write_sine_wav(wav_path, seconds=5.0, rate=16000)
    reader = NormalizedWav(wav_path)

    total = 0
    max_window = 0
    window_bytes = 64 * 1024
    for block in reader.iter_windows(window_bytes=window_bytes):
        total += block.size
        max_window = max(max_window, block.nbytes)
    assert total == reader.frame_count
    # No window ever exceeds the requested bound => bounded memory.
    assert max_window <= window_bytes


def test_scan_metadata_detects_signal(tmp_path) -> None:
    wav_path = str(tmp_path / "sine.wav")
    _write_sine_wav(wav_path, seconds=2.0, rate=16000)
    meta = NormalizedWav(wav_path).scan_metadata(window_bytes=64 * 1024)
    assert isinstance(meta, AudioMetadata)
    assert meta.duration_sec == pytest.approx(2.0, abs=0.02)
    assert meta.peak_rms > 0.1  # a 0.5-amplitude sine => rms ~0.35
    assert meta.peak_amp > 0.4


def test_scan_metadata_silence_is_near_zero(tmp_path) -> None:
    wav_path = str(tmp_path / "silence.wav")
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(np.zeros(16000, dtype=np.int16).tobytes())
    meta = NormalizedWav(wav_path).scan_metadata(window_bytes=64 * 1024)
    assert meta.peak_rms == 0.0
    assert meta.peak_amp == 0.0


@pytest.mark.skipif(not FIXTURE_WAV.exists(), reason="harvard.wav fixture missing")
def test_normalize_real_fixture_to_16k_mono(tmp_path) -> None:
    out = str(tmp_path / "normalized.wav")
    normalize_to_wav(str(FIXTURE_WAV), output_path=out)
    reader = NormalizedWav(out)
    assert reader.sample_rate == 16000
    assert reader.channels == 1
    assert reader.sample_width_bytes == 2
    assert reader.duration_sec > 0.0


def test_normalize_missing_binary_raises(tmp_path) -> None:
    wav_path = str(tmp_path / "sine.wav")
    _write_sine_wav(wav_path, seconds=0.5)
    with pytest.raises(MediaNormalizationError):
        normalize_to_wav(
            wav_path,
            ffmpeg_binary="ffmpeg-does-not-exist-xyz",
            output_path=str(tmp_path / "out.wav"),
        )


def test_probe_media_duration_reads_container_metadata(tmp_path) -> None:
    wav_path = str(tmp_path / "duration.wav")
    _write_sine_wav(wav_path, seconds=1.25, rate=16000)
    assert probe_media_duration(wav_path) == pytest.approx(1.25, abs=0.02)
