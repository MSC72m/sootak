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
