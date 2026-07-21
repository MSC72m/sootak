# Audio Chunking Specification

## Status

This is the authoritative chunking design. It replaces the former PyAV, energy-scoring, FFmpeg-silencedetect, and WebRTC-VAD proposals. Production uses exactly one segmentation backend: the vendored **Silero VAD 5.1.2 ONNX** model at `models/silero-vad.onnx` (SHA-256 `2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f`). Its license is included in `models/SILERO-VAD-LICENSE`.

## Invariants

1. Normalize incoming audio with FFmpeg to mono, 16 kHz, PCM16 WAV.
2. Scan that WAV incrementally. No operation may load an entire recording into a PCM array.
3. Silero speech intervals are padded, short gaps are merged, and no detected speech produces a zero-chunk `NO_AUDIO` job.
4. A chunk always has two ranges:
   - **core**: its non-overlapping, exclusive transcript ownership interval;
   - **decode**: the audio submitted to ASR.
5. Decode range equals core range except at an unavoidable forced split. Only then `ASR_FORCED_SPLIT_OVERLAP_SEC` is added on both sides of that boundary.
6. Core ranges are the sole source of ownership. The aggregate merger runs once in repository assembly:
   - use word timestamp midpoint ownership when every non-empty chunk provides words;
   - otherwise deduplicate a contiguous suffix/prefix only across a forced boundary;
   - never deduplicate across a Silero gap.
7. Provider timing is optional and is never fabricated. Text-only providers use the boundary-only fallback merger.
8. Billing and rate estimation use decode duration, including forced overlap.

## Runtime controls

```text
ASR_SILERO_VAD_MODEL_PATH=models/silero-vad.onnx
ASR_SILERO_VAD_THRESHOLD=0.50
ASR_SILERO_VAD_EXIT_THRESHOLD=0.35
ASR_SILERO_VAD_MIN_SPEECH_SEC=0.25
ASR_SILERO_VAD_MIN_SILENCE_SEC=0.25
ASR_SILERO_VAD_SPEECH_PAD_SEC=0.15
ASR_SILERO_VAD_MERGE_GAP_SEC=0.30
ASR_FORCED_SPLIT_OVERLAP_SEC=0.75
```

The model is mandatory. A missing or incompatible model fails preparation with an actionable error; there is no energy or WebRTC fallback path.

## Validation cases

- Silence/noise produces no chunks and releases the transcription reservation.
- Speech near a pause is not cut before configured padding.
- Continuous speech forced at `CHUNK_MAX_SEC` has decode overlap but partitioned core ownership.
- Timestamp-capable output emits every word exactly once according to core ownership.
- Text-only output deduplicates only a verified contiguous overlap at a forced boundary.
- 12–18-hour media remains bounded by WAV scan window, chunk duration, and worker fanout.

See `docs/asr-quality-pipeline-v1.md` for operational settings, provider policy, cleanup, and telemetry.
