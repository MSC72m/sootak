"""Media normalization and bounded (streaming) WAV access.

This module implements OpenWhispr Mechanism 3 (FFmpeg normalization) and the
root-cause fix for out-of-memory on long audio: instead of decoding an entire
recording into a single in-memory PCM array, we normalize once into a
deterministic 16 kHz / mono / ``pcm_s16le`` WAV on disk and then read it in
bounded windows or by byte range.

The normalized format is intentionally simple and seekable so that a 15-second
clip and an 18-hour recording travel the exact same, memory-safe path.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
import subprocess
import tempfile
from typing import TYPE_CHECKING
import wave

import numpy as np


if TYPE_CHECKING:
    from collections.abc import Iterator


_INT16_FULL_SCALE = 32768.0


class MediaNormalizationError(RuntimeError):
    """Raised when the input cannot be normalized into a usable WAV."""


@dataclass(frozen=True, slots=True)
class AudioMetadata:
    """Deterministic facts about a normalized WAV, computed by streaming scan."""

    duration_sec: float
    sample_rate: int
    channels: int
    sample_width_bytes: int
    frame_count: int
    size_bytes: int
    peak_rms: float
    peak_amp: float


def normalize_to_wav(
    input_path: str,
    *,
    ffmpeg_binary: str = "ffmpeg",
    sample_rate: int = 16000,
    channels: int = 1,
    timeout_sec: float = 3600.0,
    output_path: str | None = None,
) -> str:
    """Normalize arbitrary audio (or video's audio track) into a WAV file.

    Produces ``-ar sample_rate -ac channels -c:a pcm_s16le`` output, mirroring
    OpenWhispr's ``convertToWav``. Returns the output path.
    """
    if output_path is None:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
            output_path = handle.name

    cmd = [
        ffmpeg_binary,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        input_path,
        "-vn",  # drop any video stream; keep only audio (video->audio seam)
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        "-c:a",
        "pcm_s16le",
        output_path,
    ]
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
    except FileNotFoundError as exc:
        raise MediaNormalizationError(
            f"ffmpeg binary not found: {ffmpeg_binary!r}"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaNormalizationError(
            f"ffmpeg normalization timed out after {timeout_sec}s"
        ) from exc

    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise MediaNormalizationError(
            f"ffmpeg normalization failed (code {completed.returncode}): {detail[:500]}"
        )
    if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
        raise MediaNormalizationError("ffmpeg produced no output audio")
    return output_path


def normalize_media_to_wav(
    input_path: str,
    *,
    ffmpeg_binary: str = "ffmpeg",
    sample_rate: int = 16000,
    channels: int = 1,
    timeout_sec: float = 3600.0,
    output_path: str | None = None,
) -> str:
    """Extract any supported media's audio track and normalize it into PCM16 WAV.

    The ``-vn`` FFmpeg option deliberately discards video. This is the stable
    media-normalization seam for future video uploads; current API validation
    still accepts audio only.
    """
    return normalize_to_wav(
        input_path,
        ffmpeg_binary=ffmpeg_binary,
        sample_rate=sample_rate,
        channels=channels,
        timeout_sec=timeout_sec,
        output_path=output_path,
    )


class NormalizedWav:
    """Bounded, seekable accessor over a normalized PCM16 WAV file.

    Never loads the whole file; callers either stream fixed-size windows or read
    a single time range. Safe for multi-hour recordings.
    """

    def __init__(self, path: str) -> None:
        self._path = path
        with wave.open(path, "rb") as wf:
            self._sample_rate = wf.getframerate()
            self._channels = wf.getnchannels()
            self._sample_width = wf.getsampwidth()
            self._frame_count = wf.getnframes()
        self._size_bytes = os.path.getsize(path)

    @property
    def path(self) -> str:
        return self._path

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    @property
    def channels(self) -> int:
        return self._channels

    @property
    def sample_width_bytes(self) -> int:
        return self._sample_width

    @property
    def frame_count(self) -> int:
        return self._frame_count

    @property
    def duration_sec(self) -> float:
        if self._sample_rate <= 0:
            return 0.0
        return float(self._frame_count) / float(self._sample_rate)

    def iter_windows(self, *, window_bytes: int) -> Iterator[np.ndarray]:
        """Yield consecutive int16 sample windows, reading at most ``window_bytes``.

        Windows are aligned to whole frames so multi-byte samples are never split.
        """
        frame_bytes = max(1, self._sample_width * self._channels)
        window_frames = max(1, window_bytes // frame_bytes)
        with wave.open(self._path, "rb") as wf:
            while True:
                raw = wf.readframes(window_frames)
                if not raw:
                    return
                yield np.frombuffer(raw, dtype=np.int16)

    def read_range(self, *, start_sec: float, end_sec: float) -> np.ndarray:
        """Read a single time range as an int16 array (bounded to the range)."""
        start_frame = max(0, int(start_sec * self._sample_rate))
        end_frame = min(self._frame_count, int(end_sec * self._sample_rate))
        if end_frame <= start_frame:
            return np.array([], dtype=np.int16)
        with wave.open(self._path, "rb") as wf:
            wf.setpos(start_frame)
            raw = wf.readframes(end_frame - start_frame)
        return np.frombuffer(raw, dtype=np.int16)

    def read_range_bytes(self, *, start_sec: float, end_sec: float) -> bytes:
        """Read a single time range as raw PCM bytes (for chunk export)."""
        start_frame = max(0, int(start_sec * self._sample_rate))
        end_frame = min(self._frame_count, int(end_sec * self._sample_rate))
        if end_frame <= start_frame:
            return b""
        with wave.open(self._path, "rb") as wf:
            wf.setpos(start_frame)
            return wf.readframes(end_frame - start_frame)

    def scan_metadata(self, *, window_bytes: int) -> AudioMetadata:
        """Compute duration/RMS/peak by streaming the file in bounded windows."""
        window_samples = max(1, self._sample_rate // 10)  # ~100ms analysis windows
        peak_rms = 0.0
        peak_amp = 0.0
        for block in self.iter_windows(window_bytes=window_bytes):
            if block.size == 0:
                continue
            floats = block.astype(np.float32) / _INT16_FULL_SCALE
            for start in range(0, floats.size, window_samples):
                sub = floats[start : start + window_samples]
                if sub.size == 0:
                    continue
                rms = float(np.sqrt(np.mean(np.square(sub))))
                amp = float(np.max(np.abs(sub)))
                if rms > peak_rms:
                    peak_rms = rms
                if amp > peak_amp:
                    peak_amp = amp
        if math.isnan(peak_rms):
            peak_rms = 0.0
        return AudioMetadata(
            duration_sec=self.duration_sec,
            sample_rate=self._sample_rate,
            channels=self._channels,
            sample_width_bytes=self._sample_width,
            frame_count=self._frame_count,
            size_bytes=self._size_bytes,
            peak_rms=peak_rms,
            peak_amp=peak_amp,
        )


def probe_media_duration(input_path: str, *, ffprobe_binary: str = "ffprobe") -> float:
    """Read container duration without decoding or retaining PCM samples."""
    command = [
        ffprobe_binary,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        input_path,
    ]
    completed = subprocess.run(command, check=False, capture_output=True, text=True, timeout=15)
    if completed.returncode != 0:
        raise ValueError(completed.stderr.strip() or "ffprobe failed to read media duration")
    try:
        return max(0.0, float(completed.stdout.strip()))
    except ValueError as exc:
        raise ValueError("ffprobe returned an invalid media duration") from exc
