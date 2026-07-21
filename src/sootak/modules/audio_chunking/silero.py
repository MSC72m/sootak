"""Bounded-memory Silero VAD segmentation for normalized 16 kHz WAV audio."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import os
from typing import TYPE_CHECKING, Any

import numpy as np
import onnxruntime as ort  # type: ignore[import-untyped]


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sootak.modules.audio_chunking.media import NormalizedWav


_FRAME_SAMPLES = 512
_STATE_SHAPE = (2, 1, 128)


class SileroVadModelError(RuntimeError):
    """The configured Silero model is missing or incompatible with this worker."""


@dataclass(frozen=True, slots=True)
class SpeechSegment:
    """A padded, merged interval that contains speech according to Silero VAD."""

    start_sec: float
    end_sec: float
    mean_probability: float
    peak_probability: float


@lru_cache(maxsize=4)
def _load_session(model_path: str) -> Any:
    if not os.path.isfile(model_path):
        raise SileroVadModelError(f"Silero VAD model not found: {model_path}")
    try:
        session = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
    except Exception as exc:
        raise SileroVadModelError(
            f"Unable to initialize Silero VAD model {model_path}: {exc}"
        ) from exc

    input_names = {item.name for item in session.get_inputs()}
    required = {"input", "state", "sr"}
    if not required.issubset(input_names):
        raise SileroVadModelError(
            "Silero VAD model must expose ONNX inputs 'input', 'state', and 'sr'"
        )
    if len(session.get_outputs()) < 2:
        raise SileroVadModelError("Silero VAD model must expose probability and state outputs")
    return session


def _iter_frames(reader: NormalizedWav, *, window_bytes: int) -> Iterator[tuple[int, np.ndarray]]:
    """Yield exact Silero frames without accumulating the source recording."""
    remainder: np.ndarray[Any, Any] = np.empty(0, dtype=np.int16)
    sample_offset = 0
    for window in reader.iter_windows(window_bytes=window_bytes):
        if window.size == 0:
            continue
        samples = window if remainder.size == 0 else np.concatenate((remainder, window))
        complete_samples = (samples.size // _FRAME_SAMPLES) * _FRAME_SAMPLES
        for frame_start in range(0, complete_samples, _FRAME_SAMPLES):
            yield sample_offset + frame_start, samples[frame_start : frame_start + _FRAME_SAMPLES]
        sample_offset += complete_samples
        remainder = samples[complete_samples:]
    # Silero VAD requires a fixed 512-sample input. Zero-pad the final bounded tail.
    if remainder.size:
        padded = np.pad(remainder, (0, _FRAME_SAMPLES - remainder.size))
        yield sample_offset, padded.astype(np.int16, copy=False)


class SileroVadSegmenter:
    """Run a bundled-compatible Silero VAD ONNX model over a WAV incrementally."""

    def __init__(
        self,
        *,
        model_path: str,
        threshold: float,
        exit_threshold: float,
        min_speech_sec: float,
        min_silence_sec: float,
        speech_pad_sec: float,
        merge_gap_sec: float,
    ) -> None:
        if not 0 < exit_threshold <= threshold < 1:
            raise ValueError("expected 0 < exit_threshold <= threshold < 1")
        if min_speech_sec <= 0 or min_silence_sec <= 0 or speech_pad_sec < 0 or merge_gap_sec < 0:
            raise ValueError("invalid Silero VAD timing configuration")
        self._model_path = model_path
        self._threshold = threshold
        self._exit_threshold = exit_threshold
        self._min_speech_sec = min_speech_sec
        self._min_silence_sec = min_silence_sec
        self._speech_pad_sec = speech_pad_sec
        self._merge_gap_sec = merge_gap_sec

    def find_speech(self, *, reader: NormalizedWav, window_bytes: int) -> list[SpeechSegment]:
        if reader.sample_rate != 16000 or reader.channels != 1 or reader.sample_width_bytes != 2:
            raise SileroVadModelError("Silero VAD requires normalized 16 kHz mono PCM16 WAV audio")

        session = _load_session(self._model_path)
        state: np.ndarray[Any, Any] = np.zeros(_STATE_SHAPE, dtype=np.float32)
        active_start_sec: float | None = None
        last_speech_end_sec: float | None = None
        probabilities: list[float] = []
        segments: list[SpeechSegment] = []

        for sample_offset, frame in _iter_frames(reader, window_bytes=window_bytes):
            frame_start_sec = sample_offset / reader.sample_rate
            frame_end_sec = frame_start_sec + (_FRAME_SAMPLES / reader.sample_rate)
            try:
                output, state = session.run(
                    None,
                    {
                        "input": (frame.astype(np.float32) / 32768.0).reshape(1, _FRAME_SAMPLES),
                        "state": state,
                        "sr": np.array(reader.sample_rate, dtype=np.int64),
                    },
                )[:2]
            except Exception as exc:
                raise SileroVadModelError(f"Silero VAD inference failed: {exc}") from exc
            probability = float(np.asarray(output).reshape(-1)[0])

            if probability >= self._threshold:
                if active_start_sec is None:
                    active_start_sec = frame_start_sec
                    probabilities = []
                last_speech_end_sec = frame_end_sec
                probabilities.append(probability)
                continue

            if active_start_sec is not None and probability >= self._exit_threshold:
                last_speech_end_sec = frame_end_sec
                probabilities.append(probability)
                continue

            if (
                active_start_sec is not None
                and last_speech_end_sec is not None
                and frame_start_sec - last_speech_end_sec >= self._min_silence_sec
            ):
                self._append_if_long_enough(
                    segments=segments,
                    start_sec=active_start_sec,
                    end_sec=last_speech_end_sec,
                    probabilities=probabilities,
                    duration_sec=reader.duration_sec,
                )
                active_start_sec = None
                last_speech_end_sec = None
                probabilities = []
                state = np.zeros(_STATE_SHAPE, dtype=np.float32)

        if active_start_sec is not None and last_speech_end_sec is not None:
            self._append_if_long_enough(
                segments=segments,
                start_sec=active_start_sec,
                end_sec=last_speech_end_sec,
                probabilities=probabilities,
                duration_sec=reader.duration_sec,
            )
        return self._merge_segments(segments)

    def _append_if_long_enough(
        self,
        *,
        segments: list[SpeechSegment],
        start_sec: float,
        end_sec: float,
        probabilities: list[float],
        duration_sec: float,
    ) -> None:
        if end_sec - start_sec < self._min_speech_sec:
            return
        segments.append(
            SpeechSegment(
                start_sec=max(0.0, start_sec - self._speech_pad_sec),
                end_sec=min(duration_sec, end_sec + self._speech_pad_sec),
                mean_probability=sum(probabilities) / len(probabilities),
                peak_probability=max(probabilities),
            )
        )

    def _merge_segments(self, segments: list[SpeechSegment]) -> list[SpeechSegment]:
        merged: list[SpeechSegment] = []
        for segment in segments:
            if not merged or segment.start_sec - merged[-1].end_sec > self._merge_gap_sec:
                merged.append(segment)
                continue
            previous = merged[-1]
            merged[-1] = SpeechSegment(
                start_sec=previous.start_sec,
                end_sec=max(previous.end_sec, segment.end_sec),
                mean_probability=(previous.mean_probability + segment.mean_probability) / 2.0,
                peak_probability=max(previous.peak_probability, segment.peak_probability),
            )
        return merged


def validate_silero_model(model_path: str) -> None:
    """Load and validate the configured model once without processing user audio."""
    _load_session(model_path)
