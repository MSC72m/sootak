# Acoustic Audio Chunking — Spec-Driven Implementation Plan

## 1) Purpose

Build a **fast, acoustic-only audio chunking pipeline** that splits long audio files into chunks while minimizing cuts during active speech.

The system must:
- Prefer cut points at low-energy / non-speech regions.
- Respect chunk duration constraints.
- Avoid unbounded waiting for ideal cut points.
- Be deterministic and configurable.
- Be implementable with **FFmpeg + Python**, with optional **PyAV + VAD** accuracy upgrades.

---

## 2) Goals and Non-Goals

### 2.1 Goals
1. Chunk audio with dynamic boundaries using acoustic signals only.
2. Enforce duration bounds: `min_sec`, `target_sec`, `max_sec`.
3. Keep runtime efficient for long files.
4. Expose clear tuning knobs for different recording conditions.
5. Produce machine-readable metadata for each chunk.

### 2.2 Non-Goals
1. Sentence-level semantic splitting (ASR/NLP-based).
2. Speaker diarization.
3. Real-time streaming (initial version is offline/batch).

---

## 3) Requirements

### 3.1 Functional Requirements
- Input formats: any format decodable by FFmpeg.
- Output formats: WAV (required), optional compressed codec (future).
- Chunking behavior:
  - Never cut before `min_sec` from current chunk start unless end-of-file.
  - Prefer cuts near `target_sec`.
  - Must cut by `max_sec` if no valid boundary is found.
- Boundary candidates from:
  - Silence detection (`silencedetect`) in baseline.
  - Optional VAD + energy scoring in upgraded path.
- Metadata output (JSON):
  - global config used,
  - source duration,
  - chunk list with `index`, `start_sec`, `end_sec`, `duration_sec`, `cut_reason`.

### 3.2 Non-Functional Requirements
- Speed: optimized for long recordings.
- Determinism: same input + config => same boundaries.
- Reliability: handle noisy files and edge cases.
- Observability: logs and metrics for force-cut rate and boundary quality.

---

## 4) Architecture

## 4.1 Baseline (Fast Path): FFmpeg-only Analysis + Python Planner
1. Run FFmpeg analysis with:
   - mono conversion,
   - 16k resampling,
   - `silencedetect`.
2. Parse silence intervals from logs.
3. Convert silence intervals to candidate cut points.
4. Apply dynamic boundary planner (`min/target/max`).
5. Export chunks with FFmpeg.

## 4.2 Accuracy Upgrade: PyAV + VAD + Energy Fusion
1. Decode audio with PyAV to mono PCM16 @ 16k.
2. Compute frame features:
   - VAD speech/non-speech (WebRTC VAD),
   - RMS dBFS.
3. Create scored candidate boundaries.
4. Use same planner and constraints.
5. Export chunks.

---

## 5) Data Model

```sootak/docs/audio_chunking_spec.md#L88-152
ChunkConfig:
  min_sec: float
  target_sec: float
  max_sec: float
  search_radius_sec: float
  analysis_sample_rate: int                # default 16000
  analysis_channels: int                   # default 1
  silence_noise_db: float                  # default -38.0
  silence_min_duration_sec: float          # default 0.25
  vad_enabled: bool                        # default false (baseline)
  vad_mode: int                            # 0..3, default 2
  frame_ms: int                            # 10/20/30, default 30
  output_codec: str                        # default pcm_s16le
  output_ext: str                          # default wav

CandidateBoundary:
  time_sec: float
  confidence: float                        # 0..1
  source: str                              # silence | vad_energy
  aux: dict                                # e.g. silence_duration_sec

ChunkRecord:
  index: int
  start_sec: float
  end_sec: float
  duration_sec: float
  cut_reason: str                          # target_match | fallback_candidate | forced_max | eof
  selected_candidate_source: str | null
  selected_candidate_confidence: float | null
```

---

## 6) Boundary Selection Algorithm (Normative)

Given current `start_sec`:

1. Compute:
   - `min_cut = start_sec + min_sec`
   - `target_cut = start_sec + target_sec`
   - `max_cut = min(start_sec + max_sec, total_duration)`
2. If `max_cut == total_duration`, final chunk ends at EOF.
3. Search candidates in `[min_cut, max_cut]`.
4. Preferred window is `[target_cut - search_radius_sec, target_cut + search_radius_sec]` intersected with `[min_cut, max_cut]`.
5. Selection priority:
   1. Best candidate in preferred window (highest confidence; tie-breaker: closest to `target_cut`).
   2. Else best candidate in `[min_cut, max_cut]`.
   3. Else force cut at `max_cut`.
6. Append chunk and continue from selected cut.

Deterministic tie-breaking rules:
1. Higher confidence first.
2. Smaller absolute distance to `target_cut`.
3. Earlier timestamp wins.

---

## 7) Scoring (When VAD/Energy Path Enabled)

Define normalized score:
- `speech_penalty` from VAD smoothed value (speech likely => higher penalty).
- `energy_bonus` from low dBFS near threshold.
- `run_bonus` for sustained non-speech run length.

Example combined confidence:
- `confidence = 0.55 * (1 - speech_penalty) + 0.35 * energy_bonus + 0.10 * run_bonus`

Minimum acceptance threshold:
- `confidence >= boundary_min_confidence` (configurable; default 0.45)

If no candidates pass threshold in allowed range, force `max_cut`.

---

## 8) FFmpeg and Audio Normalization Decisions

### 8.1 Why mono
- Speech boundary detection does not require stereo imaging.
- Reduces compute and ambiguity across channels.
- Better consistency for thresholds.

### 8.2 Why 16k sample rate
- Sufficient temporal detail for speech/non-speech decisions.
- Lower CPU and memory than 44.1k/48k.
- Common standard for speech-oriented analysis.

### 8.3 Why PCM16 for analysis
- Stable and efficient numerical operations.
- Works directly with common VAD/frame processing assumptions.

---

## 9) CLI and Execution Contract

Proposed command:

```sootak/docs/audio_chunking_spec.md#L220-228
uv run python -m src.audio_chunker \
  --input path/to/audio.mp3 \
  --out-dir chunks \
  --min-sec 15 \
  --target-sec 25 \
  --max-sec 40 \
  --silence-noise-db -38 \
  --silence-min-duration-sec 0.25
```

Required outputs:
1. Chunk files in output directory.
2. `manifest.json` with full metadata.
3. `analysis.log` with candidate stats and force-cut metrics.

---

## 10) File/Module Plan

```sootak/docs/audio_chunking_spec.md#L239-286
src/sootak/modules/audio_chunking/
  __init__.py
  config.py             # dataclasses + validation
  ffmpeg_analysis.py    # run silencedetect + parse
  pyav_analysis.py      # optional VAD+energy feature extraction
  candidates.py         # candidate fusion/scoring
  planner.py            # core min/target/max boundary selector
  exporter.py           # chunk export via ffmpeg (or pyav optional)
  manifest.py           # metadata assembly + json writer
  cli.py                # argument parsing + orchestration
  logging_utils.py      # structured logs and metrics

docs/
  audio_chunking_spec.md
```

Integration note:
- In system runtime, this module is invoked from job preparation/orchestration flow.
- It outputs chunk artifact references + manifest metadata consumed by transcription workers.

---

## 11) Error Handling and Edge Cases

System must handle:
1. No silence found at all:
   - produce forced-max chunks only.
2. Audio shorter than `min_sec`:
   - single EOF chunk.
3. Last remainder shorter than `min_sec`:
   - merge into previous chunk **unless** it would exceed `max_sec + tail_tolerance_sec`.
4. Corrupt input:
   - fail fast with actionable error.
5. Extreme noise floor:
   - warn and report high force-cut ratio.

---

## 12) Validation Rules

Config constraints:
- `0 < min_sec <= target_sec <= max_sec`
- `search_radius_sec >= 0`
- `analysis_sample_rate in {8000, 16000, 32000, 48000}` (default 16000)
- `frame_ms in {10, 20, 30}` if VAD enabled
- `silence_min_duration_sec > 0`

On invalid config:
- Exit non-zero with descriptive message.

---

## 13) Testing Strategy

### 13.1 Unit Tests
- Planner selection behavior across synthetic candidate sets.
- Tie-breaking determinism.
- Config validation.
- Parser correctness for silence logs.

### 13.2 Integration Tests
- End-to-end chunking on:
  - clean speech,
  - noisy background speech,
  - music-heavy sample.
- Assert:
  - chunks cover full duration with no gaps/overlap,
  - chunk durations respect constraints,
  - force-cut rate below target thresholds on clean samples.

### 13.3 Regression Metrics
Track per run:
- total chunks,
- mean/median chunk length,
- % forced cuts,
- average boundary confidence,
- analysis runtime and export runtime.

---

## 14) Performance Plan

1. Keep analysis pass at mono/16k.
2. Parse FFmpeg logs in streaming mode (avoid large memory spikes).
3. Use batched export jobs (optional controlled parallelism).
4. Prefer stream copy only when acceptable; default to accurate re-encode for boundary precision.
5. Add optional `--jobs N` for export concurrency.

---

## 15) Roadmap

### Milestone 1 (MVP)
- FFmpeg `silencedetect` + planner + export + manifest.

### Milestone 2
- PyAV decode + WebRTC VAD + energy scoring integration.

### Milestone 3
- Candidate fusion (silence + VAD/energy), confidence metrics, advanced tuning presets.

### Milestone 4
- Optional API/service wrapper and monitoring dashboard for quality metrics.

---

## 16) Definition of Done (DoD)

Feature is complete when:
1. CLI runs successfully on sample files and outputs chunks + manifest.
2. Duration constraints are always enforced.
3. Force-cut behavior is correct and logged.
4. Unit + integration tests pass.
5. Documentation includes tuning guide and troubleshooting.

---

## 17) Initial Recommended Defaults

```sootak/docs/audio_chunking_spec.md#L384-397
min_sec: 15
target_sec: 25
max_sec: 40
search_radius_sec: 6
analysis_sample_rate: 16000
analysis_channels: 1
silence_noise_db: -38
silence_min_duration_sec: 0.25
vad_enabled: false        # true in Milestone 2
vad_mode: 2
frame_ms: 30
output_codec: pcm_s16le
output_ext: wav
```

---

## 18) Implementation Notes for Developer

- Start with planner correctness first (unit-test heavily).
- Keep analysis and planner interfaces decoupled so FFmpeg-only and PyAV paths are swappable.
- Make manifest schema stable early for downstream consumers.
- Add verbose diagnostics from day one; tuning acoustic thresholds requires visibility.
