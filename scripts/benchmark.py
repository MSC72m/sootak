#!/usr/bin/env python3
"""Benchmark: Sootak VAD-chunked pipeline vs single-pass faster-whisper.

Methods (each run in a fresh subprocess for honest timing/memory):
  * single_pass      — faster-whisper tiny over the whole file (word timestamps)
  * single_pass_plain— faster-whisper tiny, no word timestamps (cheapest baseline)
  * sootak_chunked   — Sootak AudioChunkingService (FFmpeg normalize + Silero
                       VAD planning) then faster-whisper tiny per chunk,
                       concatenated in chunk order

Reports wall time, real-time factor, peak RSS, chunk count, and word-error
rate (WER) of each method against the single-pass transcript as reference
(agreement metric — both methods use the same ASR model, so WER here
measures chunking/merge loss, not ASR accuracy vs human ground truth).

Requires: faster-whisper (`uv pip install faster-whisper`), ffmpeg.
Audio inputs default to the Harvard fixtures in tests/fixtures/.

Usage:
    uv pip install faster-whisper
    .venv/bin/python scripts/benchmark.py            # short + long
    .venv/bin/python scripts/benchmark.py --skip-long
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time


REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "tests" / "fixtures"


def _audio_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(out.stdout.strip())


def _wer(reference: str, hypothesis: str) -> float:
    """Word-level Levenshtein WER (DP over word sequences)."""
    ref = reference.split()
    hyp = hypothesis.split()
    if not ref:
        return 0.0 if not hyp else 1.0
    previous = list(range(len(hyp) + 1))
    for i, ref_word in enumerate(ref, start=1):
        current = [i] + [0] * len(hyp)
        for j, hyp_word in enumerate(hyp, start=1):
            current[j] = min(
                previous[j] + 1,
                current[j - 1] + 1,
                previous[j - 1] + (0 if ref_word.casefold() == hyp_word.casefold() else 1),
            )
        previous = current
    return previous[-1] / len(ref)


def _peak_rss_mb() -> float:
    # ru_maxrss is KiB on Linux, bytes on macOS.
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return raw / (1024 * 1024) if sys.platform == "darwin" else raw / 1024


def _run_single_pass(audio: Path, *, word_timestamps: bool) -> dict:
    from faster_whisper import WhisperModel

    model = WhisperModel("tiny", device="cpu", compute_type="int8")
    started = time.monotonic()
    segments, _info = model.transcribe(str(audio), word_timestamps=word_timestamps, vad_filter=False)
    text = "".join(segment.text for segment in segments).strip()
    elapsed = time.monotonic() - started
    return {"text": text, "elapsed_sec": elapsed, "chunks": 1}


def _run_sootak_chunked(audio: Path) -> dict:
    sys.path.insert(0, str(REPO_ROOT / "src"))
    from faster_whisper import WhisperModel

    from sootak.modules.audio_chunking.config import ChunkConfig
    from sootak.modules.audio_chunking.service import AudioChunkingService

    model = WhisperModel("tiny", device="cpu", compute_type="int8")

    async def _plan():
        return await AudioChunkingService().plan_and_export(
            input_path=str(audio),
            config=ChunkConfig(
                min_sec=15.0,
                target_sec=25.0,
                max_sec=40.0,
                search_radius_sec=6.0,
                analysis_sample_rate=16000,
                analysis_channels=1,
            ),
        )

    started = time.monotonic()
    plan, chunk_paths, _manifest, _analysis, _timings = asyncio.run(_plan())
    parts: list[str] = []
    for chunk_path in chunk_paths:
        segments, _info = model.transcribe(chunk_path, word_timestamps=False, vad_filter=False)
        parts.append("".join(segment.text for segment in segments).strip())
    elapsed = time.monotonic() - started
    return {"text": " ".join(p for p in parts if p), "elapsed_sec": elapsed, "chunks": len(plan)}


def _run_method(method: str, audio: Path) -> dict:
    if method == "single_pass":
        result = _run_single_pass(audio, word_timestamps=True)
    elif method == "single_pass_plain":
        result = _run_single_pass(audio, word_timestamps=False)
    elif method == "sootak_chunked":
        result = _run_sootak_chunked(audio)
    else:
        raise ValueError(method)
    result["method"] = method
    result["peak_rss_mb"] = round(_peak_rss_mb(), 1)
    return result


def _bench_one(audio_label: str, audio: Path) -> dict:
    duration = _audio_duration(audio)
    print(f"\n### {audio_label}: {audio.name} ({duration:.1f}s audio)", flush=True)
    rows = []
    reference_text = ""
    for method in ("single_pass_plain", "single_pass", "sootak_chunked"):
        out = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--worker", method, str(audio)],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
        )
        if out.returncode != 0:
            print(f"  {method}: FAILED\n{out.stderr[-1500:]}")
            continue
        result = json.loads(out.stdout.strip().splitlines()[-1])
        if method == "single_pass_plain":
            reference_text = result["text"]
        result["wer_vs_reference"] = round(_wer(reference_text, result["text"]), 4)
        result["rtf"] = round(result["elapsed_sec"] / duration, 4) if duration else 0
        result["audio_sec"] = round(duration, 1)
        rows.append(result)
        print(
            f"  {method:18s} {result['elapsed_sec']:7.2f}s  RTF={result['rtf']:.3f}  "
            f"RSS={result['peak_rss_mb']}MB  chunks={result['chunks']}  "
            f"WER={result['wer_vs_reference']:.3f}  words={len(result['text'].split())}"
        )
    return {"audio": audio_label, "duration_sec": round(duration, 1), "results": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", nargs=2, metavar=("METHOD", "AUDIO"), help=argparse.SUPPRESS)
    parser.add_argument("--skip-long", action="store_true", help="only benchmark the short clip")
    args = parser.parse_args()

    if args.worker:
        method, audio = args.worker
        print(json.dumps(_run_method(method, Path(audio))))
        return 0

    print(f"Benchmark host: {platform.platform()} / {platform.machine()} / {platform.processor()}")
    print("ASR model: faster-whisper 'tiny' (int8, CPU) for every method")
    results = [_bench_one("short (Harvard clip)", FIXTURES / "harvard.wav")]
    if not args.skip_long:
        results.append(_bench_one("long (Harvard 4 min)", FIXTURES / "harvard_4min.wav"))

    out_path = REPO_ROOT / "docs" / "benchmarks" / "results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"host": platform.platform(), "runs": results}, indent=2) + "\n")
    print(f"\nFull results (with transcripts) written to {out_path.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
