#!/usr/bin/env python3
"""Technique ablation benchmark for the Sootak ASR pipeline.

Every method uses the SAME ASR engine (faster-whisper `tiny`, int8, CPU) so
deltas are attributable to the technique under test, not the model:

  raw_single        faster-whisper on the untouched file
  normalized_single our FFmpeg normalization (16kHz mono PCM) + single-pass
  naive_chunks      normalized + fixed 30s slicing + per-chunk ASR + concat
  sootak_vad        Silero VAD planning (AudioChunkingService) + per-chunk ASR
  sootak_merge      + transcript merge with word-ownership dedup
  sootak_gate       + RMS speech gate skipping silent chunks
  sootak_dict       + dictionary prompt boosting

Accuracy is word-error-rate against a stronger reference transcript
(faster-whisper `base`, single-pass) computed per audio — this measures
how much each technique preserves/loses vs a better-configured run of the
same engine family, not human ground truth.

Requires: faster-whisper (`uv pip install faster-whisper`), ffmpeg.
Usage:
    .venv/bin/python scripts/benchmark_techniques.py [--skip-long]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import random
import resource
import struct
import subprocess
import sys
import time
import wave


REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "tests" / "fixtures"
WORKDIR = Path("/tmp/sootak-bench-techniques")


def _wer(reference: str, hypothesis: str) -> float:
    ref, hyp = reference.split(), hypothesis.split()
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
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return raw / (1024 * 1024) if sys.platform == "darwin" else raw / 1024


def _duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(out.stdout.strip())


def _read_wav(path: Path) -> tuple[int, list[int]]:
    with wave.open(str(path), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
        rate = handle.getframerate()
    return rate, list(struct.unpack(f"<{len(frames) // 2}h", frames))


def _write_wav(path: Path, rate: int, samples: list[int]) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def _normalized(audio: Path) -> Path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
    from sootak.modules.audio_chunking.media import normalize_media_to_wav

    out = WORKDIR / f"{audio.stem}-norm.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    normalize_media_to_wav(str(audio), output_path=str(out))
    return out


def _make_silence_heavy(normalized: Path) -> Path:
    rate, samples = _read_wav(normalized)
    speech_secs = 6
    silence_secs = 8
    chunk = speech_secs * rate
    silence = [0] * (silence_secs * rate)
    pieces: list[int] = []
    for start in range(0, len(samples), chunk):
        pieces.extend(samples[start : start + chunk])
        pieces.extend(silence)
    out = WORKDIR / "silence_heavy.wav"
    _write_wav(out, rate, pieces)
    return out


def _make_noisy(normalized: Path, *, snr_db: float = 15.0) -> Path:
    rate, samples = _read_wav(normalized)
    rng = random.Random(42)
    signal_power = sum(s * s for s in samples) / max(1, len(samples))
    noise_power = signal_power / (10 ** (snr_db / 10))
    noise_std = noise_power**0.5
    noisy = [
        max(-32768, min(32767, int(s + rng.gauss(0, noise_std)))) for s in samples
    ]
    out = WORKDIR / f"noisy-{int(snr_db)}db.wav"
    _write_wav(out, rate, noisy)
    return out


def _slice_wav(normalized: Path, chunk_sec: float) -> list[Path]:
    rate, samples = _read_wav(normalized)
    size = int(chunk_sec * rate)
    paths = []
    WORKDIR.mkdir(parents=True, exist_ok=True)
    for index, start in enumerate(range(0, len(samples), size)):
        piece = samples[start : start + size]
        if len(piece) < rate:  # skip sub-second tail slivers
            continue
        path = WORKDIR / f"naive-{index:04d}.wav"
        _write_wav(path, rate, piece)
        paths.append(path)
    return paths


def _transcribe(model, path: Path, *, prompt: str | None, word_timestamps: bool) -> tuple[str, list]:
    segments, _info = model.transcribe(
        str(path),
        word_timestamps=word_timestamps,
        vad_filter=False,
        initial_prompt=prompt,
    )
    seg_list = list(segments)
    text = "".join(s.text for s in seg_list).strip()
    seg_dicts = [
        {
            "text": s.text.strip(),
            "start_sec": s.start,
            "end_sec": s.end,
            "words": [
                {"text": w.word.strip(), "start_sec": w.start, "end_sec": w.end}
                for w in (s.words or [])
            ],
        }
        for s in seg_list
    ]
    return text, seg_dicts


def _run_worker(method: str, audio: Path) -> dict:
    sys.path.insert(0, str(REPO_ROOT / "src"))
    from faster_whisper import WhisperModel

    terms = json.loads(os.environ.get("BENCH_TERMS_JSON", "[]"))
    model = WhisperModel("tiny", device="cpu", compute_type="int8")
    started = time.monotonic()
    chunks = 1
    if method == "raw_single":
        text, _segs = _transcribe(model, audio, prompt=None, word_timestamps=True)
    elif method == "normalized_single":
        text, _segs = _transcribe(model, _normalized(audio), prompt=None, word_timestamps=True)
    elif method == "naive_chunks":
        paths = _slice_wav(_normalized(audio), 30.0)
        chunks = len(paths)
        text = " ".join(
            t for t in (_transcribe(model, p, prompt=None, word_timestamps=False)[0] for p in paths) if t
        )
    elif method in {"sootak_vad", "sootak_merge", "sootak_gate", "sootak_dict"}:
        from sootak.modules.audio_chunking.config import ChunkConfig
        from sootak.modules.audio_chunking.service import AudioChunkingService
        from sootak.modules.transcription.application.transcript_merge import (
            ChunkTranscript,
            merge_chunk_transcripts,
        )
        from sootak.platform.asr.dictionary import build_dictionary_prompt

        service = AudioChunkingService()

        async def _plan():
            return await service.plan_and_export(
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

        plan, chunk_paths, _m, _a, _t = asyncio.run(_plan())
        chunks = len(plan)
        prompt = build_dictionary_prompt(terms) if method == "sootak_dict" else None
        chunk_transcripts = []
        plain_parts: list[str] = []
        for record, chunk_path in zip(plan, chunk_paths, strict=True):
            if method == "sootak_gate":
                decision = service.evaluate_speech_gate(chunk_path)
                if decision is not None and not decision.should_transcribe:
                    continue
            seg_text, seg_dicts = _transcribe(
                model, Path(chunk_path), prompt=prompt, word_timestamps=True
            )
            plain_parts.append(seg_text)
            metadata = {
                "segments": seg_dicts,
                "ownership": {
                    "decode_start_sec": record.decode_start_sec,
                    "core_start_sec": record.core_start_sec,
                    "core_end_sec": record.core_end_sec,
                },
            }
            chunk_transcripts.append(
                ChunkTranscript(
                    index=record.index,
                    text=seg_text,
                    core_start_sec=record.core_start_sec,
                    core_end_sec=record.core_end_sec,
                    decode_start_sec=record.decode_start_sec,
                    boundary_after=record.boundary_after,
                    quality_metadata=json.dumps(metadata),
                )
            )
        chunks = len(plan)
        if method == "sootak_vad":
            text = " ".join(p for p in plain_parts if p)
        else:
            text = merge_chunk_transcripts(chunk_transcripts).text
    else:
        raise ValueError(method)
    return {
        "method": method,
        "text": text,
        "elapsed_sec": time.monotonic() - started,
        "chunks": chunks,
        "peak_rss_mb": round(_peak_rss_mb(), 1),
    }


def _reference_transcript(audio: Path) -> str:
    from faster_whisper import WhisperModel

    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, _info = model.transcribe(str(audio), word_timestamps=False, vad_filter=False)
    return "".join(s.text for s in segments).strip()


def _dictionary_terms(reference: str) -> list[str]:
    seen: list[str] = []
    for word in reference.replace(".", " ").replace(",", " ").split():
        cleaned = word.strip().strip("\"'()")
        if len(cleaned) >= 6 and cleaned.casefold() not in {w.casefold() for w in seen}:
            seen.append(cleaned)
        if len(seen) >= 20:
            break
    return seen


METHODS = [
    "raw_single",
    "normalized_single",
    "naive_chunks",
    "sootak_vad",
    "sootak_merge",
    "sootak_gate",
    "sootak_dict",
]


def _bench_audio(label: str, audio: Path, reference: str) -> dict:
    duration = _duration(audio)
    terms = _dictionary_terms(reference)
    print(f"\n### {label}: {audio.name} ({duration:.1f}s)  dictionary terms: {terms[:6]}...")
    rows = []
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "src"), "BENCH_TERMS_JSON": json.dumps(terms)}
    for method in METHODS:
        out = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--worker", method, str(audio)],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
            env=env,
        )
        if out.returncode != 0:
            print(f"  {method}: FAILED\n{out.stderr[-1200:]}")
            continue
        result = json.loads(out.stdout.strip().splitlines()[-1])
        result["wer_vs_base_reference"] = round(_wer(reference, result["text"]), 4)
        result["rtf"] = round(result["elapsed_sec"] / duration, 4) if duration else 0
        result["audio_sec"] = round(duration, 1)
        rows.append(result)
        print(
            f"  {method:18s} {result['elapsed_sec']:7.2f}s RTF={result['rtf']:.3f} "
            f"RSS={result['peak_rss_mb']}MB chunks={result['chunks']} "
            f"WER={result['wer_vs_base_reference']:.3f} words={len(result['text'].split())}"
        )
    return {"audio": label, "duration_sec": round(duration, 1), "results": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", nargs=2, metavar=("METHOD", "AUDIO"), help=argparse.SUPPRESS)
    parser.add_argument("--skip-long", action="store_true")
    args = parser.parse_args()
    if args.worker:
        method, audio = args.worker
        print(json.dumps(_run_worker(method, Path(audio))))
        return 0

    WORKDIR.mkdir(parents=True, exist_ok=True)
    runs: list[dict] = []

    short_norm = _normalized(FIXTURES / "harvard.wav")
    silence_audio = _make_silence_heavy(short_norm)
    noisy_audio = _make_noisy(_normalized(FIXTURES / "harvard_4min.wav"))

    audios = [
        ("short (Harvard clip)", FIXTURES / "harvard.wav"),
        ("silence-heavy (Harvard + inserted silences)", silence_audio),
        ("noisy 15dB SNR (Harvard 4min + white noise)", noisy_audio),
    ]
    if not args.skip_long:
        audios.append(("long (Harvard 4min)", FIXTURES / "harvard_4min.wav"))

    for label, audio in audios:
        print(f"Computing base-model reference for {label}...", flush=True)
        reference = _reference_transcript(audio)
        runs.append(_bench_audio(label, audio, reference))

    out_path = REPO_ROOT / "docs" / "benchmarks" / "techniques-results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"runs": runs}, indent=2) + "\n")
    print(f"\nFull results written to {out_path.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
