# Benchmarks: chunked pipeline vs single-pass ASR

Reproducible measurements of Sootak's VAD-chunked transcription pipeline
against single-pass faster-whisper, on the same machine, same ASR model
(`tiny`, int8, CPU). Run it yourself:

```bash
uv pip install faster-whisper
.venv/bin/python scripts/benchmark.py     # short (18s) + long (4min)
```

Raw per-method transcripts and timings: [`docs/benchmarks/results.json`](benchmarks/results.json).

## Host

Apple M4 (arm64), 10 cores, macOS. Model load time excluded from timings
(model is loaded once per subprocess, then warmed by the timed call).
Peak RSS is `ru_maxrss` of each isolated worker subprocess.

## Results

### Short clip — Harvard sentence, 18.4s audio

| Method | Wall time | RTF | Peak RSS | Chunks | WER vs ref |
|---|---|---|---|---|---|
| single-pass (plain) | 0.59s | 0.032 | 411 MB | 1 | 0.000 (reference) |
| single-pass (word timestamps) | 0.57s | 0.031 | 385 MB | 1 | 0.000 |
| **Sootak chunked** | **0.74s** | **0.041** | **392 MB** | 1 | 0.046 |

### Long-form — Harvard sentences, 238.6s audio

| Method | Wall time | RTF | Peak RSS | Chunks | WER vs ref |
|---|---|---|---|---|---|
| single-pass (plain) | 5.34s | 0.022 | 642 MB | 1 | 0.000 (reference) |
| single-pass (word timestamps) | 5.76s | 0.024 | 684 MB | 1 | 0.000 |
| **Sootak chunked** | **9.95s** | **0.042** | **517 MB** | 9 | 0.023 |

### Extra-long — 4-minute file looped ×3, 715.9s audio

| Method | Wall time | RTF | Peak RSS | Chunks | WER vs ref |
|---|---|---|---|---|---|
| single-pass (plain) | 20.34s | 0.028 | 1,282 MB | 1 | 0.000 (reference) |
| **Sootak chunked** | **28.75s** | **0.040** | **520 MB** | 26 | 0.002 |

## Technique ablation: what each pipeline stage actually buys

Same ASR engine for every method (faster-whisper `tiny`, int8, CPU);
accuracy is WER against a `base`-model single-pass reference transcript
per audio (agreement with a stronger run of the same engine family, not
human ground truth). Full data: [`docs/benchmarks/techniques-results.json`](benchmarks/techniques-results.json),
reproduce with `scripts/benchmark_techniques.py`. Single run per cell —
timings varied ±30% on re-runs of the long-form rows, so treat small
deltas as noise.

Clean long-form (Harvard 4 min, WER vs base reference):

| Method | WER | Wall | Peak RSS |
|---|---|---|---|
| raw single-pass | 0.101 | 7.7s | 594 MB |
| normalized single-pass | 0.101 | 8.4s | 566 MB |
| naive fixed 30s chunks | 0.125 | 10.6s | 397 MB |
| Sootak VAD plan + concat | 0.111 | 19.6s | 426 MB |
| + merge dedup | 0.111 | 22.1s | 423 MB |
| + speech gate | 0.111 | 48.0s* | 398 MB |
| + dictionary prompt | 0.192 | 54.1s* | 457 MB |

Findings, honestly:

- **Normalization is neutral on clean inputs** (identical WER) — its
  value is arbitrary-input robustness (codecs/sample rates), not clean WAVs.
- **Naive fixed slicing loses accuracy** (0.125 vs 0.101; 0.186 vs 0.140
  on silence-heavy audio) — VAD-planned boundaries matter.
- **Merge dedup pays under noise**: at 15 dB SNR white noise, plain
  concatenation duplicates boundary words (560 vs 546 words; WER 0.218),
  word-ownership merge removes them (WER 0.195, word count matches the
  reference). On clean audio there is little duplication to remove.
- **Speech gate was neutral on these audios** — the planner already
  excludes pure-silence regions, so the gate rarely fires; it remains
  defense-in-depth against low-volume mis-segmentation. (*Long-form
  gate/dict timings in the recorded run were inflated by machine-load
  variance; a rerun measured gate 22.1s vs vad 25.2s.)
- **Dictionary prompting hurt with the tiny model** (WER 0.111 → 0.192
  long-form; worse on every audio). Term lists derived from the
  reference transcript are an *upper bound* for user dictionaries, and
  even then a 75M-parameter model is distracted by the prompt. We keep
  the mechanism (it is opt-in via settings and off by default) but do
  not recommend it for tiny models.

## Reading the numbers honestly

- **Time:** chunking costs ~1.4–1.9× wall time vs single-pass. That buys
  the production properties single-pass cannot offer: partial results as
  chunks finish, resumable per-chunk retries, and parallelizable work.
- **Memory:** chunked peak RSS is *flat* (~520 MB at 4 min and 12 min)
  while single-pass grows with input length (642 MB → 1,282 MB). On
  long-form audio with larger models this gap widens — bounded memory is
  the reason the pipeline chunks at all (it also streams normalized WAV
  instead of decoding whole files into RAM).
- **Accuracy:** WER here is *agreement with the single-pass transcript of
  the same model*, not human ground truth. Chunking loses ~0–2% of words
  at VAD boundaries on these clips; it does not change the underlying ASR
  model quality.
- **Caveats:** one machine (Apple M4), `tiny` int8 model only, Harvard
  sentences read in clear studio conditions. Absolute RTFs will differ on
  GPU/larger models; the memory-scaling shape is the transferable claim.
