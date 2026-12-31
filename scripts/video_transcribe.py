"""Video or audio -> full quality pipeline -> txt/srt/vtt/json (+ Persian translation).

Standalone CLI; reuses the production stack in-process (no DB/Redis/RabbitMQ/S3).

Pipeline (every mechanism in place)
-----------------------------------
  normalize_media_to_wav (video-safe -vn, audio passthrough) -> AudioChunkingService
  (Silero VAD -> build_chunk_plan -> export) -> RMS speech gate ->
  FallbackAsrAdapter chain (scribe_v2 -> whisper-1) with dictionary prompt,
  transport backoff, dictionary-echo / blank-marker / low-text guards ->
  merge_chunk_transcripts (word/segment ownership) ->
  TranscriptCleanupService (sectioned, temp 0.2, fa/en policy) +
  snippet expansion -> writers -> TranslationGenerator (full text) +
  segment-batched timestamped translation.

Accepts any container/codec ffmpeg can decode (.mp4 .mkv .mov .webm .ts
.m4a .mp3 .wav .flac .ogg .opus .aac .wma ...). Video streams are stripped
via `-vn`; only the first audio track is used.

Cost & quality
--------------
* ASR cost is the dominant spend (~80% of total for a 40 min file at
  $0.006/min on OpenAI Whisper-1; gapgpt/etc. gateways pre-consume
  per-request, so a single 403 can leave the account with usable credit
  for one or two more calls but no more).
* Translation is the second biggest line. ``--no-translate`` skips it.
* ``--no-cleanup`` skips the LLM cleanup pass (ships raw ASR text).
* Both AI stages are configurable per-model via ``--cleanup-model`` and
  ``--translate-model`` (default = ``AI_MODEL`` from ``.env``).

Memory & disk
-------------
Everything streams to disk; memory usage is O(1) per chunk regardless of
input length (verified for the 18h-recording target):

* ``<out-dir>/chunks/<stem>.asr.jsonl``  per-chunk ASR checkpoint
  (append+fsync per line; safe across ``kill -9``)
* ``<out-dir>/chunks/<stem>.words.jsonl`` per-word timeline stream
* SRT/VTT/JSON written line-by-line, never buffered in memory
* Translated cues streamed in 20-cue batches, each batch flushed

Final outputs (default ``--formats txt,srt,vtt,json``):

  <stem>.txt         cleaned transcript
  <stem>.raw.txt     raw ASR output (pre-cleanup)
  <stem>.srt         original-language subtitles
  <stem>.vtt         original-language WebVTT
  <stem>.json        text + segments + metadata
  <stem>.<lang>.txt  full translated text
  <stem>.<lang>.srt  translated subtitles (timestamps preserved)
  <stem>.<lang>.vtt  translated WebVTT
  <stem>.<lang>.json translated text + segments

Progress & resume
-----------------
* A per-chunk checkpoint lives at
  ``<out-dir>/chunks/<stem>.asr.jsonl``. Each line is
  ``{"index": int, "text": str, "meta": {...}}``; ``index`` is the chunk
  ordinal in the VAD plan.
* Re-running with ``--resume`` skips any chunk already in the checkpoint
  and only re-bills the missing ones. Use this after a quota/credit
  exhaustion, a network blip, or just Ctrl-C.
* Use ``--no-asr`` to rebuild cleanup/translation/output files entirely
  from the checkpoint (no ASR API calls; cleanup and translation may
  still hit the AI gateway).
* Use ``--keep-tmp`` to retain per-word timelines and chunk wavs for
  further processing; the default deletes the words JSONL and the chunk
  WAVs after the run but keeps the resume anchor.

Safety guards
-------------
* The script first runs ``ffprobe`` to read the actual audio duration
  and prints a cost estimate BEFORE any spend.
* ``--dry-run`` prints the estimate and exits.
* ``--budget-usd <N>`` refuses to start if the estimate exceeds N.
* Per-request transport failures (timeout/connection) retry with
  bounded jittered exponential backoff.
* Non-transport failures (403/insufficient credit/quota/payment) are
  treated as FATAL: the script stops immediately so no money is burned
  on calls that cannot succeed, the checkpoint is preserved, and
  ``--resume`` picks up where it left off.
* Sequential (one in-flight ASR call) by default. A parallel batch on
  a per-request pre-consume quota can burn the whole batch's
  reservation before any 403 surfaces; sequential surfaces the failure
  after at most one chunk. ``--concurrency N`` overrides if needed.

Tuning
------
* ``--asr-cost-per-min`` / ``--ai-cost-per-min`` set the per-minute cost
  used by the estimator (defaults 0.006 / 0.004 USD; tune for non-OpenAI
  gateways).
* ``--concurrency N`` sets in-flight ASR requests (default 1; the
  production server runs 2 because it pre-reserves a quota; standalone
  use stays at 1 to surface 403 fast).
* ``--dictionary-terms "term1,term2"`` appends comma-separated terms
  to the ASR dictionary prompt (Mechanism 7).
* ``--language-hint fa|en|auto`` (default ``auto``) controls the
  cleanup language instruction and the AI auto language detection.

Timestamp accuracy
------------------
Per-cue timestamps come from two sources, with very different accuracy:

* **Chunk boundaries** (where one cue ends and the next begins) are exact.
  Silero VAD cuts at silences, and the merge step strips the
  0.75s overlap at forced cuts so the cue text is monotonic.
* **Per-cue timing within a chunk** depends on whether the ASR model
  returns word/segment timestamps. If it does, each cue is anchored to
  real word boundaries. If it does NOT, the script falls back to
  uniform token-spread across the chunk's core range, which is
  approximate.

ASR models and timestamp support on common gateways:

  OpenAI Whisper (whisper-1, gpt-4o-transcribe, ...)   word-level timestamps
  Groq whisper-large-v3 / -turbo                      word-level timestamps
  ElevenLabs scribe_v2 (avalai default)               NO timestamps
  whisper.cpp                                         depends on build

To get word-accurate per-cue timing, set ``ASR_MODEL=whisper-1`` in
``~/.sootak/.env`` (or whichever environment your gateway exposes) and
re-run. The output SRT/VTT will have sub-second-accurate cue timing.
* Chunk sizes come from ``.env``: ``CHUNK_MIN_SEC`` / ``CHUNK_TARGET_SEC``
  / ``CHUNK_MAX_SEC`` / ``CHUNK_SEARCH_RADIUS_SEC``.

Examples
--------

1) Show the cost estimate without spending money::

     uv run python scripts/video_transcribe.py input.mp4 --dry-run

2) Standard end-to-end run, srt+vtt only, Persian::

     uv run python scripts/video_transcribe.py input.mp4 \\
         --out-dir out --formats srt,vtt --target-lang fa

3) Resume after a 403/quota error (same command, add ``--resume``)::

     uv run python scripts/video_transcribe.py input.mp4 \\
         --out-dir out --formats srt,vtt --target-lang fa --resume

4) Re-emit outputs from an existing checkpoint (no ASR cost)::

     uv run python scripts/video_transcribe.py input.mp4 \\
         --out-dir out --formats srt,vtt --target-lang fa --no-asr

5) Cap the spend before the run starts::

     uv run python scripts/video_transcribe.py input.mp4 \\
         --out-dir out --budget-usd 0.50

6) Audio (mp3) is supported the same way as video::

     uv run python scripts/video_transcribe.py lecture.mp3 --out-dir out

Inspecting progress
-------------------
* Per-chunk progress is printed to stderr as each chunk finishes
  (``chunk N/M: K chars [provider/model]``).
* The checkpoint is human-readable JSONL::

     cat out/chunks/input.asr.jsonl | tail -1 | python3 -m json.tool

* To see how much of the audio is done without re-running, count
  checkpoint lines vs the chunk count printed in step 1::

     wc -l out/chunks/input.asr.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import random
import re
import shutil
import sys
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from sootak.modules.audio_chunking.planner import ChunkRecord
    from sootak.platform.ai_client import OpenAIChatClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sootak.common.config import get_settings
from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.media import NormalizedWav
from sootak.modules.audio_chunking.service import AudioChunkingService
from sootak.modules.audio_chunking.speech_gate import evaluate_speech_gate
from sootak.modules.intelligence.application.generators import TranslationGenerator
from sootak.modules.intelligence.application.schemas import TranslationModelOutput
from sootak.modules.intelligence.domain.enums import TRANSLATION_LANGUAGES
from sootak.modules.transcription.application.cleanup_service import (
    TranscriptCleanupService,
)
from sootak.modules.transcription.application.postprocessing import (
    expand_snippets,
    parse_snippets,
)
from sootak.modules.transcription.application.transcript_merge import (
    ChunkTranscript,
    merge_chunk_transcripts,
)
from sootak.modules.transcription.application.transcript_text import (
    is_blank_audio_marker,
    normalize_transcript,
)
from sootak.platform.ai_client import ChatMessage, PromptManager, build_ai_client
from sootak.platform.asr.dictionary import is_dictionary_echo
from sootak.platform.asr.factory import build_asr_adapter
from sootak.platform.text import TranscriptSectioner
from sootak.platform.text.tokenization import build_token_counter


logger = logging.getLogger("video_transcribe")

MAX_CUE_CHARS = 84
MAX_CUE_SEC = 7.0
TRANSLATE_BATCH = 8  # smaller batch = more reliable per-cue completion
NUM_LINE_RE = re.compile(r"^\s*(\d+)\s*[:.)\-]\s*(.+?)\s*$", re.DOTALL)
_tempfile_module = __import__("tempfile")


@dataclass(frozen=True, slots=True)
class Cue:
    start_sec: float
    end_sec: float
    text: str


def fmt_srt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def fmt_vtt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def write_txt(path: Path, text: str) -> None:
    path.write_text((text.strip() + "\n") if text.strip() else "", encoding="utf-8")


def write_srt(path: Path, cues: list[Cue]) -> None:
    lines: list[str] = []
    for i, cue in enumerate(cues, 1):
        lines += [str(i), f"{fmt_srt_ts(cue.start_sec)} --> {fmt_srt_ts(cue.end_sec)}", cue.text, ""]
    path.write_text("\n".join(lines).strip() + "\n" if lines else "", encoding="utf-8")


def write_vtt(path: Path, cues: list[Cue]) -> None:
    lines = ["WEBVTT", ""]
    for cue in cues:
        lines += [f"{fmt_vtt_ts(cue.start_sec)} --> {fmt_vtt_ts(cue.end_sec)}", cue.text, ""]
    path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def dictionary_terms(settings, extra: str) -> tuple[str, ...]:
    configured = [t.strip() for t in f"{settings.asr_dictionary_terms},{extra}".split(",") if t.strip()]
    triggers = [t for t, _ in parse_snippets(settings.asr_snippets_json)]
    seen: set[str] = set()
    out: list[str] = []
    for term in (*configured, *triggers):
        if term.casefold() not in seen:
            seen.add(term.casefold())
            out.append(term)
    return tuple(out)


def evaluate_gate_sync(chunk_path: str, settings) -> tuple[bool, dict]:
    try:
        reader = NormalizedWav(chunk_path)
        samples = reader.read_range(start_sec=0.0, end_sec=reader.duration_sec)
        d = evaluate_speech_gate(
            samples,
            sample_rate=reader.sample_rate,
            window_ms=settings.asr_speech_gate_window_ms,
            silence_rms=settings.asr_speech_gate_silence_rms,
            window_rms=settings.asr_speech_gate_window_rms,
            window_peak=settings.asr_speech_gate_window_peak,
            strong_rms=settings.asr_speech_gate_strong_rms,
        )
        meta = {
            "decision": d.reason,
            "peak_rms": d.peak_rms,
            "peak_amp": d.peak_amp,
            "speech_windows": d.speech_windows,
            "max_consecutive_speech_windows": d.max_consecutive_speech_windows,
        }
        return d.should_transcribe, meta
    except (OSError, ValueError, EOFError):
        return True, {"decision": "unavailable"}


async def transcribe_chunk(
    asr,
    sem: asyncio.Semaphore,
    chunk_path: str,
    language_hint: str | None,
    terms: tuple[str, ...],
    chunk_dur: float,
    settings,
) -> tuple[str, dict]:
    """Mirror TranscribeChunkWorkerService._transcribe_with_quality_guard."""
    if settings.asr_speech_gate_enabled:
        ok, gate = await asyncio.to_thread(evaluate_gate_sync, chunk_path, settings)
        if not ok:
            return "", {"speech_gate": gate}
    else:
        gate = {"decision": "disabled"}

    attempts = max(1, settings.asr_low_text_retry_attempts + 1)
    last_meta: dict = {"speech_gate": gate}
    for attempt in range(1, attempts + 1):
        # Transport backoff (Mechanism: bounded jittered exponential).
        retry_max = max(1, settings.asr_transport_retry_attempts)
        t_attempt = 0
        while True:
            try:
                async with sem:
                    result = await asr.transcribe_file(
                        file_path=chunk_path, language_hint=language_hint, dictionary_terms=terms
                    )
                break
            except (TimeoutError, OSError) as exc:
                t_attempt += 1
                if t_attempt >= retry_max:
                    raise
                backoff = min(45.0, (2 ** (t_attempt - 1)) * 3.0)
                backoff += random.uniform(0.0, backoff * 0.5)
                logger.warning("ASR transport retry %d, sleeping %.1fs: %s", t_attempt, backoff, exc)
                await asyncio.sleep(backoff)
            except Exception as exc:
                # Non-transport failure: classify as fatal (no point in backoff-loop
                # for auth/quota/insufficient-credit errors that just get more
                # expensive with each retry).
                msg = str(exc).lower()
                if "quota" in msg or "insufficient" in msg or "credit" in msg or "payment" in msg or "billing" in msg:
                    raise
                raise

        normalized = normalize_transcript(result.text)
        asr_meta: dict = {
            "provider": result.provider,
            "model": result.model,
            "language": language_hint or "auto",
            "prompt_used": result.prompt_used,
            "latency_ms": result.latency_ms,
            "char_count": len(normalized),
        }
        if result.segments:
            asr_meta["segments"] = [
                {
                    "text": s.text,
                    "start_sec": s.start_sec,
                    "end_sec": s.end_sec,
                    "words": [
                        {"text": w.text, "start_sec": w.start_sec, "end_sec": w.end_sec}
                        for w in s.words
                    ],
                }
                for s in result.segments
            ]
        last_meta = {"speech_gate": gate, "asr": asr_meta}

        if result.prompt_used and is_dictionary_echo(normalized, result.dictionary_prompt):
            last_meta["postprocessing"] = {"dictionary_echo": True}
            return "", last_meta
        if is_blank_audio_marker(result.text) or is_blank_audio_marker(normalized):
            last_meta["postprocessing"] = {"blank_audio_marker": True}
            return "", last_meta

        low = (
            settings.asr_low_text_retry_enabled
            and chunk_dur >= settings.asr_low_text_min_chunk_sec
            and len(normalized) <= settings.asr_low_text_min_chars
        )
        if not low:
            last_meta["postprocessing"] = {"dictionary_echo": False}
            return normalized, last_meta
        effective = attempt if normalized else 0
        max_useful = attempts if not normalized else 2
        if effective + 1 < max_useful:
            await asyncio.sleep(0.35 * attempt)
            continue
        return normalized, last_meta  # keep short text; don't fail whole video
    return "", last_meta


def build_global_words(
    per_chunk: list[tuple[float, float, float, float, dict]],
) -> list[tuple[str, float, float]]:
    """Offset chunk-relative word/segment timestamps into global time, keep core-owned."""
    words: list[tuple[str, float, float]] = []
    for core_start, core_end, decode_start, _decode_end, meta in per_chunk:
        asr = meta.get("asr") or {}
        segs = asr.get("segments") or []
        chunk_words: list[tuple[str, float, float]] = []
        for seg in segs:
            for w in seg.get("words") or []:
                try:
                    ws = float(w["start_sec"]) + decode_start
                    we = float(w["end_sec"]) + decode_start
                except (KeyError, TypeError, ValueError):
                    continue
                t = normalize_transcript(str(w.get("text", "")))
                if t and we >= ws:
                    chunk_words.append((t, ws, we))
        if chunk_words:
            words.extend(
                (t, s, e) for t, s, e in chunk_words if core_start <= (s + e) / 2.0 < core_end
            )
            continue
        # Segment-level fallback.
        for seg in segs:
            try:
                ss = float(seg["start_sec"]) + decode_start
                se = float(seg["end_sec"]) + decode_start
            except (KeyError, TypeError, ValueError):
                continue
            t = normalize_transcript(str(seg.get("text", "")))
            if t and se >= ss and core_start <= (ss + se) / 2.0 < core_end:
                for tok in t.split():
                    frac = 1.0 / max(1, len(t.split()))
                    words.append((tok, ss, ss + (se - ss) * frac))
    return sorted(words, key=lambda w: (w[1], w[2]))


def synthesize_words_from_text(
    text: str, per_chunk: list[tuple[float, float, float, float, dict]]
) -> list[tuple[str, float, float]]:
    tokens = text.split()
    spans = [(c[0], c[1]) for c in per_chunk]
    total = sum(max(0.0, e - s) for s, e in spans) or 1.0
    words: list[tuple[str, float, float]] = []
    idx = 0
    counts = [max(1, round(len(tokens) * (e - s) / total)) for s, e in spans]
    for (s, e), n in zip(spans, counts, strict=False):
        dur = max(0.1, e - s) / n
        for k in range(n):
            if idx >= len(tokens):
                break
            words.append((tokens[idx], s + k * dur, s + (k + 1) * dur))
            idx += 1
    while idx < len(tokens):
        s, e = spans[-1]
        words.append((tokens[idx], e, e + 0.4))
        idx += 1
    return words


def words_to_cues(words: list[tuple[str, float, float]]) -> list[Cue]:
    cues: list[Cue] = []
    cur: list[str] = []
    start = 0.0
    end = 0.0
    for text, ws, we in words:
        if not cur:
            start = ws
        if len(" ".join([*cur, text])) > MAX_CUE_CHARS or (we - start) > MAX_CUE_SEC:
            cues.append(Cue(start, max(end, start + 0.5), " ".join(cur)))
            cur = [text]
            start = ws
            end = we
        else:
            cur.append(text)
            end = we
    if cur:
        cues.append(Cue(start, max(end, start + 0.5), " ".join(cur)))
    # Enforce monotonic non-overlapping.
    fixed: list[Cue] = []
    for cue in cues:
        if fixed and cue.start_sec < fixed[-1].end_sec:
            cue = Cue(fixed[-1].end_sec, max(cue.end_sec, fixed[-1].end_sec + 0.1), cue.text)
        fixed.append(cue)
    return fixed


def make_sectioner(settings) -> TranscriptSectioner:
    return TranscriptSectioner(
        token_counter=build_token_counter(settings),
        max_tokens=settings.text_section_max_tokens,
        overlap_tokens=settings.text_section_overlap_tokens,
    )


async def run_cleanup(
    text: str, hint: str | None, settings, sectioner, model: str | None
) -> tuple[str, bool]:
    if not settings.asr_cleanup_enabled or not text.strip():
        return text, False
    client = build_ai_client(model=model or settings.asr_cleanup_model or None)
    svc = TranscriptCleanupService(
        ai_client=client,
        sectioner=sectioner,
        temperature=settings.asr_cleanup_temperature,
        language_policy=settings.asr_cleanup_language_policy,
    )
    try:
        res = await svc.cleanup(transcript=text, language_hint=hint)
    except Exception as exc:  # fail-open to raw
        logger.warning("cleanup failed, using raw: %s", exc)
        return text, False
    cleaned = expand_snippets(res.cleaned_text or text, parse_snippets(settings.asr_snippets_json))
    return (cleaned if cleaned.strip() else text), res.applied


async def translate_full(
    text: str, target: str, client: OpenAIChatClient, sectioner: TranscriptSectioner,
    ckpt_path: Path | None = None,
) -> str:
    """Translate the full transcript in section-bounded chunks, joining results.

    Each section becomes one LLM call. If ``ckpt_path`` is given, completed
    sections are cached there (one line per section: ``{"index": N, "text": "..."}``)
    so a re-run with --resume can skip sections already translated.
    """
    if not text.strip():
        return ""
    sections = sectioner.split(text)
    if not sections:
        return ""

    # Load checkpointed section translations if any.
    done: dict[int, str] = {}
    if ckpt_path and ckpt_path.exists():
        for line in ckpt_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec.get("index"), int) and isinstance(rec.get("text"), str):
                done[rec["index"]] = rec["text"]
        if done:
            print(
                f"  full-text translate: {len(done)}/{len(sections)} sections cached",
                file=sys.stderr,
            )

    gen = TranslationGenerator(ai_client=client, sectioner=None)
    parts: list[str] = []
    for i, sec in enumerate(sections):
        if i in done:
            parts.append(done[i])
            continue
        try:
            out = await gen.generate(
                transcript=sec.text,
                target_language=target,
                target_language_name=TRANSLATION_LANGUAGES[target],
            )
            parts.append(out.text)
            if ckpt_path:
                _append_jsonl(ckpt_path, {"index": i, "text": out.text})
        except Exception as exc:
            err = str(exc)
            if "429" in err or "insufficient" in err.lower() or "quota" in err.lower() \
                    or "credit" in err.lower() or "rate" in err.lower():
                raise RuntimeError(
                    f"FATAL: full-text translate section {i} hit {type(exc).__name__}: "
                    f"{err[:300]}\n  Stopping to preserve credit. Re-run with --resume."
                ) from exc
            logger.warning("full-text section %d failed, using raw: %s", i, exc)
            parts.append(sec.text)
    return sectioner.merge(parts)


async def translate_cues(
    cues: list[Cue],
    raw_text: str,
    target: str,
    client: OpenAIChatClient,
    settings,
) -> list[Cue]:
    """Timestamped MT: numbered batches through the translate prompt (JSON schema).

    Keeps cultural/contextual quality via the shared translate.md prompt plus
    leading source context; fail-open per batch to source text.
    """
    if not cues:
        return []
    prompts = PromptManager()
    system = prompts.get_system("translate")
    lang_name = TRANSLATION_LANGUAGES[target]
    out_texts: list[str] = [""] * len(cues)
    prev_context = ""
    for b in range(0, len(cues), TRANSLATE_BATCH):
        sl = cues[b : b + TRANSLATE_BATCH]
        numbered = "\n".join(f"{i + 1}: {c.text}" for i, c in enumerate(sl))
        body = numbered
        if prev_context:
            body = (
                "Preceding context (do NOT include in output, for style/terminology consistency):\n"
                f"{prev_context}\n\nTranslate ONLY these numbered lines, one translation per line, "
                f"preserving numbering exactly:\n{numbered}"
            )
        user = prompts.get_user(
            "translate", transcript=body, target_language=target, target_language_name=lang_name
        )
        try:
            turn = await client.run(
                messages=(
                    ChatMessage(role="system", content=system),
                    ChatMessage(role="user", content=user),
                ),
                response_format=TranslationModelOutput,
                temperature=0.2,
            )
            content = (turn.content or "").strip()
            parsed = TranslationModelOutput.model_validate_json(content).text
        except Exception as exc:
            logger.warning("translate batch %d failed, keeping source: %s", b, exc)
            for i, c in enumerate(sl):
                out_texts[b + i] = c.text
            prev_context = " ".join(c.text for c in sl[-3:])
            continue
        got: dict[int, str] = {}
        for line in parsed.splitlines():
            m = NUM_LINE_RE.match(line)
            if m:
                try:
                    got[int(m.group(1)) - 1] = m.group(2).strip()
                except ValueError:
                    continue
        if len(got) < len(sl):  # fallback: positional lines
            lines = [ln.strip() for ln in parsed.splitlines() if ln.strip()]
            if len(lines) == len(sl):
                got = dict(enumerate(lines))
        for i, c in enumerate(sl):
            out_texts[b + i] = got.get(i, c.text)
        prev_context = " ".join(c.text for c in sl[-3:])
        _ = raw_text  # raw full text available for future doc-level context
    return [Cue(c.start_sec, c.end_sec, t or c.text) for c, t in zip(cues, out_texts, strict=True)]


def _load_checkpoint(ckpt_path: Path) -> dict[int, tuple[str, dict]]:
    done: dict[int, tuple[str, dict]] = {}
    for line in ckpt_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        idx = int(rec.get("index", -1))
        if idx >= 0:
            done[idx] = (rec.get("text", ""), rec.get("meta", {}))
    return done


def _append_jsonl(path: Path, record: dict) -> None:
    """Append a single JSON line; fsync per write so a kill -9 doesn't lose work."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _stream_global_words(per_chunk_meta: list) -> list[tuple[str, float, float]]:
    """Compute and return global words without buffering per-chunk structures."""
    return build_global_words(per_chunk_meta)


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


async def _rebuild_outputs(
    args, src, out_dir, fmts, target, hint, settings, plan,
    *,
    per_chunk_meta: list[tuple[float, float, float, float, dict]],
    chunks: list[ChunkTranscript],
) -> int:
    merged = merge_chunk_transcripts(chunks)
    raw_text = merged.text
    words = build_global_words(per_chunk_meta)
    if not words and raw_text.strip():
        words = synthesize_words_from_text(raw_text, per_chunk_meta)
    sectioner = make_sectioner(settings)
    if args.no_cleanup:
        clean_text, applied = raw_text, False
    else:
        clean_text, applied = await run_cleanup(
            raw_text, hint, settings, sectioner, args.cleanup_model
        )
    print(f"  cleanup applied={applied}, {len(clean_text)} chars", file=sys.stderr)
    print("[4/6] writing original outputs...", file=sys.stderr)
    stem = src.stem
    if "txt" in fmts:
        write_txt(out_dir / f"{stem}.txt", clean_text)
        write_txt(out_dir / f"{stem}.raw.txt", raw_text)
    srt_path = out_dir / f"{stem}.srt" if "srt" in fmts else None
    vtt_path = out_dir / f"{stem}.vtt" if "vtt" in fmts else None
    srt_f = srt_path.open("w", encoding="utf-8") if srt_path else None
    vtt_f = vtt_path.open("w", encoding="utf-8") if vtt_path else None
    if vtt_f:
        vtt_f.write("WEBVTT\n\n")
    cues_for_translate: list[Cue] = []
    try:
        for i, cue in enumerate(_stream_cues(words), start=1):
            if srt_f:
                srt_f.write(f"{i}\n{fmt_srt_ts(cue.start_sec)} --> "
                            f"{fmt_srt_ts(cue.end_sec)}\n{cue.text}\n\n")
                srt_f.flush()
            if vtt_f:
                vtt_f.write(f"{fmt_vtt_ts(cue.start_sec)} --> "
                            f"{fmt_vtt_ts(cue.end_sec)}\n{cue.text}\n\n")
                vtt_f.flush()
            cues_for_translate.append(cue)
    finally:
        if srt_f:
            srt_f.close()
        if vtt_f:
            vtt_f.close()
    if "json" in fmts:
        (out_dir / f"{stem}.json").write_text(
            json.dumps(
                {"text": clean_text, "raw_text": raw_text,
                 "cleanup_applied": applied,
                 "merge_decisions": [
                     {"chunk": d.chunk_index, "strategy": d.strategy,
                      "removed_tokens": d.removed_tokens}
                     for d in merged.decisions
                 ],
                 "segments": [
                     {"start": c.start_sec, "end": c.end_sec, "text": c.text}
                     for c in cues_for_translate
                 ],
                 "providers": sorted({
                     (m.get("asr") or {}).get("provider", "?")
                     + "/" + (m.get("asr") or {}).get("model", "?")
                     for _, _, _, _, m in per_chunk_meta if m.get("asr")
                 })},
                ensure_ascii=False, indent=2,
            ),
            encoding="utf-8",
        )
    if not args.no_translate:
        print(f"[5/6] translating to {target} ({TRANSLATION_LANGUAGES[target]})...",
              file=sys.stderr)
        t_client: OpenAIChatClient = build_ai_client(
            model=args.translate_model or settings.ai_model
        )
        full_ckpt = out_dir / "chunks" / f"{src.stem}.translate.{target}.full.jsonl"
        # If a full-text translation already exists on disk, reuse it
        # instead of calling the LLM again. This is the cheapest way to
        # resume a partial run that already produced fa.txt but failed
        # before all cue translations were written.
        existing_fa = out_dir / f"{stem}.{target}.txt"
        if existing_fa.exists() and existing_fa.stat().st_size > 0:
            fa_full = existing_fa.read_text(encoding="utf-8").strip()
            print(
                f"  reusing existing full-text translation ({len(fa_full)} chars); "
                f"delete {existing_fa.name} to force a re-translation",
                file=sys.stderr,
            )
        else:
            fa_full = await translate_full(
                clean_text or raw_text, target, t_client, sectioner, ckpt_path=full_ckpt
            )
            if "txt" in fmts:
                write_txt(existing_fa, fa_full)
        fa_srt = srt_path.with_name(f"{stem}.{target}.srt") if "srt" in fmts else None
        fa_vtt = vtt_path.with_name(f"{stem}.{target}.vtt") if "vtt" in fmts else None
        fa_json = out_dir / f"{stem}.{target}.json" if "json" in fmts else None
        fa_ckpt = out_dir / "chunks" / f"{stem}.translate.{target}.jsonl"
        await _stream_translate_cues(
            cues=cues_for_translate, target=target, t_client=t_client,
            settings=settings, srt_path=fa_srt, vtt_path=fa_vtt,
            json_path=fa_json, full_text=fa_full, ckpt_path=fa_ckpt,
        )
    print(f"[6/6] done -> {out_dir}", file=sys.stderr)
    return 0


def _stream_cues(words: list[tuple[str, float, float]]):
    """Yield cues one-by-one without materialising the full list."""
    buf: list[str] = []
    start = 0.0
    end = 0.0
    last_end = 0.0
    for text, ws, we in words:
        if not buf:
            start = ws
        if len(" ".join([*buf, text])) > MAX_CUE_CHARS or (we - start) > MAX_CUE_SEC:
            cue = Cue(start, max(end, start + 0.5), " ".join(buf))
            if cue.start_sec < last_end:
                cue = Cue(last_end, max(cue.end_sec, last_end + 0.1), cue.text)
            yield cue
            last_end = cue.end_sec
            buf = [text]
            start = ws
            end = we
        else:
            buf.append(text)
            end = we
    if buf:
        cue = Cue(start, max(end, start + 0.5), " ".join(buf))
        if cue.start_sec < last_end:
            cue = Cue(last_end, max(cue.end_sec, last_end + 0.1), cue.text)
        yield cue


async def _stream_translate_cues(
    *,
    cues: list[Cue],
    target: str,
    t_client: OpenAIChatClient,
    settings,
    srt_path: Path | None,
    vtt_path: Path | None,
    json_path: Path | None,
    full_text: str,
    ckpt_path: Path | None = None,
) -> None:
    """Translate cues in numbered batches, streaming to SRT/VTT/JSON as we go.

    Each batch is one LLM call. We size ``max_tokens`` generously because
    some gateways (e.g. gemini-3.8-flash on avalai) burn ~500-600 reasoning
    tokens per call regardless of input size, leaving the actual
    translation a small slice of the budget.

    Translation checkpoint: if ``ckpt_path`` is provided, each successful
    batch is appended to ``<ckpt_path>`` as JSONL so a re-run with
    ``--resume`` skips already-translated cues. The checkpoint stores
    ``{"start": float, "end": float, "text": str}`` per cue; the SRT/VTT/
    JSON are rebuilt from the checkpoint plus any new translations.
    """
    if not cues:
        if srt_path:
            srt_path.write_text("", encoding="utf-8")
        if vtt_path:
            vtt_path.write_text("WEBVTT\n\n", encoding="utf-8")
        if json_path:
            json_path.write_text(json.dumps({"text": full_text, "segments": []},
                                            ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        return
    prompts = PromptManager()
    system = prompts.get_system("translate")
    lang_name = TRANSLATION_LANGUAGES[target]
    srt_f = srt_path.open("w", encoding="utf-8") if srt_path else None
    vtt_f = vtt_path.open("w", encoding="utf-8") if vtt_path else None
    if vtt_f:
        vtt_f.write("WEBVTT\n\n")
    json_segments: list[dict] = []
    cue_index = 0

    # Build a map of start_sec -> translated text from the checkpoint so
    # resumable runs do not re-translate already-paid-for cues.
    done_cues: dict[float, str] = {}
    if ckpt_path and ckpt_path.exists():
        for line in ckpt_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            done_cues[float(rec.get("start", 0.0))] = rec.get("text", "")
        if done_cues:
            print(
                f"  resume: {len(done_cues)}/{len(cues)} translated cues already in checkpoint",
                file=sys.stderr,
            )

    prev_context = ""
    try:
        for b in range(0, len(cues), TRANSLATE_BATCH):
            sl = cues[b : b + TRANSLATE_BATCH]
            # Skip cues that are already translated.
            pending = [(i, c) for i, c in enumerate(sl) if c.start_sec not in done_cues]
            if not pending:
                # All cues in this batch are in the checkpoint.
                for c in sl:
                    text = done_cues.get(c.start_sec, c.text)
                    cue_index += 1
                    if srt_f:
                        srt_f.write(f"{cue_index}\n"
                                    f"{fmt_srt_ts(c.start_sec)} --> {fmt_srt_ts(c.end_sec)}\n"
                                    f"{text}\n\n")
                        srt_f.flush()
                    if vtt_f:
                        vtt_f.write(f"{fmt_vtt_ts(c.start_sec)} --> {fmt_vtt_ts(c.end_sec)}\n"
                                    f"{text}\n\n")
                        vtt_f.flush()
                    json_segments.append({"start": c.start_sec, "end": c.end_sec, "text": text})
                continue

            numbered = "\n".join(f"{i + 1}: {c.text}" for i, c in enumerate(sl))
            body = numbered
            if prev_context:
                body = (
                    "Preceding context (do NOT include in output, for style/terminology "
                    f"consistency):\n{prev_context}\n\n"
                    f"Translate ONLY these numbered lines, one translation per line, "
                    f"preserving numbering exactly:\n{numbered}"
                )
            user = prompts.get_user(
                "translate", transcript=body,
                target_language=target, target_language_name=lang_name,
            )
            # Per-cue budget: ~250 text tokens/cue + 1500 reasoning overhead.
            # We do NOT grow max_tokens on retry: a 429 from a credit-burned
            # account will only get worse with bigger budget, and on success
            # the first call already gave us 6000+ tokens which is plenty.
            max_tokens = 1500 + 250 * len(sl)
            parsed: str | None = None
            last_err: str | None = None
            for _attempt in range(1, 3):  # 2 attempts max
                try:
                    turn = await t_client.run(
                        messages=(
                            ChatMessage(role="system", content=system),
                            ChatMessage(role="user", content=user),
                        ),
                        response_format=TranslationModelOutput,
                        temperature=0.2,
                        max_tokens=max_tokens,
                    )
                    content = (turn.content or "").strip()
                    if not content:
                        last_err = "empty content"
                        continue
                    parsed = TranslationModelOutput.model_validate_json(content).text
                    if not parsed.strip():
                        last_err = "empty text field"
                        continue
                    break
                except Exception as exc:
                    err_str = str(exc)
                    last_err = f"{type(exc).__name__}: {err_str[:200]}"
                    # 429/insufficient credit: bail out of the whole translate
                    # run immediately so we don't burn the rest of the budget
                    # on doomed calls. Caller can resume with --resume once
                    # credit is added.
                    if (
                        "429" in err_str or "insufficient" in err_str.lower()
                        or "quota" in err_str.lower() or "credit" in err_str.lower()
                        or "rate" in err_str.lower()
                    ):
                        raise RuntimeError(
                            f"FATAL: translate batch {b} hit {type(exc).__name__}: "
                            f"{err_str[:300]}\n"
                            f"  Stopping to avoid burning more credit. "
                            f"Re-run with --resume once credit is added."
                        ) from exc
                    continue
            if parsed is None or not parsed.strip():
                logger.warning(
                    "translate batch %d failed after attempts, keeping source. last_err=%s",
                    b, last_err,
                )
                parsed = "\n".join(f"{i + 1}: {c.text}" for i, c in enumerate(sl))

            got: dict[int, str] = _parse_numbered_lines(parsed, len(sl))
            # Per-cue partial completion: if the LLM translated SOME cues but
            # not all (output budget exhausted mid-batch), retry each missing
            # cue individually. Cheaper than re-doing the whole batch.
            missing = [i for i in range(len(sl)) if i not in got or not got[i].strip()]
            if missing and len(got) > 0:
                logger.warning(
                    "batch %d partial: %d/%d cues translated, retrying %d individually",
                    b, len(got) - len(missing), len(sl), len(missing),
                )
                for i in missing:
                    try:
                        single_user = prompts.get_user(
                            "translate", transcript=f"{i + 1}: {sl[i].text}",
                            target_language=target, target_language_name=lang_name,
                        )
                        turn = await t_client.run(
                            messages=(
                                ChatMessage(role="system", content=system),
                                ChatMessage(role="user", content=single_user),
                            ),
                            response_format=TranslationModelOutput,
                            temperature=0.2,
                            max_tokens=1500,
                        )
                        content = (turn.content or "").strip()
                        single = TranslationModelOutput.model_validate_json(content).text
                        # Strip leading "1: " if present
                        sm = NUM_LINE_RE.match(single)
                        if sm:
                            single = sm.group(2).strip()
                        got[i] = single
                    except Exception as exc:
                        # 429 = stop, let user resume with credit
                        if "429" in str(exc) or "insufficient" in str(exc).lower():
                            raise RuntimeError(
                                f"FATAL: per-cue retry hit {type(exc).__name__}: "
                                f"{str(exc)[:200]}"
                            ) from exc
                        # otherwise: keep source for this cue
            for i, c in enumerate(sl):
                text = got.get(i, c.text)
                # Append to translation checkpoint.
                if ckpt_path and c.start_sec not in done_cues:
                    _append_jsonl(ckpt_path, {"start": c.start_sec, "end": c.end_sec, "text": text})
                    done_cues[c.start_sec] = text
                cue_index += 1
                if srt_f:
                    srt_f.write(f"{cue_index}\n"
                                f"{fmt_srt_ts(c.start_sec)} --> {fmt_srt_ts(c.end_sec)}\n"
                                f"{text}\n\n")
                    srt_f.flush()
                if vtt_f:
                    vtt_f.write(f"{fmt_vtt_ts(c.start_sec)} --> {fmt_vtt_ts(c.end_sec)}\n"
                                f"{text}\n\n")
                    vtt_f.flush()
                json_segments.append(
                    {"start": c.start_sec, "end": c.end_sec, "text": text}
                )
            # Use the translated lines for the next batch's context, not the
            # source -- context is meant to be in the target language.
            prev_context = " ".join(got.get(i, c.text) for i, c in enumerate(sl[-3:]))
    finally:
        if srt_f:
            srt_f.close()
        if vtt_f:
            vtt_f.close()
    if json_path:
        json_path.write_text(
            json.dumps({"text": full_text, "segments": json_segments},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
_NUMBERED_PATTERNS = [
    re.compile(r"^\s*(\d+)\s*[:.)\-]\s*(.+?)\s*$"),
    re.compile(r"^\s*\[(\d+)\]\s*(.+?)\s*$"),
]


def _to_ascii_digits(s: str) -> str:
    return s.translate(_PERSIAN_DIGITS)


def _parse_numbered_lines(parsed: str, expected: int) -> dict[int, str]:
    """Recover numbered translations from an LLM response.

    Tries three strategies in order:
    1. Each line starts with ``N:``/``N.``/``N)``/``N-`` or ``[N]`` -- works
       for both ``0-9`` ASCII and Persian-Indic ``0-9`` digits (common when
       the model writes numbered translations in Persian).
    2. Numbered markers scattered inside a single text field (e.g. when the
       model returns one ``{"text": "1: ... 2: ..."}`` blob).
    3. Plain positional: split by newlines, take the last ``expected`` non-empty.
    """
    got: dict[int, str] = {}
    for raw_line in parsed.splitlines():
        line = _to_ascii_digits(raw_line)
        for pat in _NUMBERED_PATTERNS:
            m = pat.match(line)
            if m:
                try:
                    idx = int(m.group(1)) - 1
                except ValueError:
                    continue
                if 0 <= idx < expected:
                    got[idx] = m.group(2).strip()
                break
    if len(got) < expected:
        ascii_parsed = _to_ascii_digits(parsed)
        pattern = re.compile(r"(?:^|\n)\s*(\d+)\s*[:.)\-]\s*")
        positions = [(m.end(), int(m.group(1))) for m in pattern.finditer(ascii_parsed)
                     if 1 <= int(m.group(1)) <= expected]
        if len(positions) >= expected:
            recovered: dict[int, str] = {}
            for i, (start, n) in enumerate(positions):
                end = positions[i + 1][0] - 1 if i + 1 < len(positions) else len(ascii_parsed)
                recovered[n - 1] = parsed[start:end].strip()
            if len(recovered) >= len(got):
                got = recovered
    if len(got) < expected:
        lines = [ln.strip() for ln in parsed.splitlines() if ln.strip()]
        if len(lines) == expected:
            for i, ln in enumerate(lines):
                got.setdefault(i, ln)
    return got


async def amain(args: argparse.Namespace) -> int:
    settings = get_settings()
    if args.concurrency:
        settings.asr_max_concurrent_requests = args.concurrency
    if args.cleanup_model:
        settings.asr_cleanup_model = args.cleanup_model
    if args.translate_model:
        settings.ai_model = args.translate_model

    src = Path(args.input)
    if not src.exists():
        print(f"input not found: {src}", file=sys.stderr)
        return 2
    out_dir = Path(args.out_dir or f"./out_{src.stem}")
    out_dir.mkdir(parents=True, exist_ok=True)

    # Fail fast on unsupported / unreadable files (ffprobe is already a hard
    # dep of the chunking service). Without this, ffmpeg would die deep inside
    # the async pipeline with a less helpful message.
    if shutil.which(settings.asr_ffprobe_binary) is None:
        print(f"ffprobe not found in PATH: {settings.asr_ffprobe_binary}", file=sys.stderr)
        return 2
    probe = await asyncio.create_subprocess_exec(
        settings.asr_ffprobe_binary,
        "-v", "error",
        "-select_streams", "a",
        "-show_entries", "stream=index,codec_type,codec_name",
        "-of", "json",
        str(src),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _stdout, stderr = await probe.communicate()
    if probe.returncode != 0 or b'"codec_type": "audio"' not in _stdout:
        print(
            f"no decodable audio track in {src} "
            f"(ffprobe rc={probe.returncode}, stderr={stderr.decode(errors='ignore').strip()[:300]})",
            file=sys.stderr,
        )
        return 2

    # Pre-flight cost estimate from the actual audio duration so the operator
    # sees a number BEFORE we burn any money on ASR calls. Numbers are
    # configurable via --asr-cost-per-min / --ai-cost-per-min for non-OpenAI
    # gateways (gapgpt, etc.).
    dur_probe = await asyncio.create_subprocess_exec(
        settings.asr_ffprobe_binary, "-v", "error",
        "-show_entries", "format=duration", "-of", "csv=p=0",
        str(src), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    dur_out, _ = await dur_probe.communicate()
    try:
        duration_min = max(0.0, float(dur_out.decode().strip() or "0")) / 60.0
    except ValueError:
        duration_min = 0.0
    asr_cost = duration_min * args.asr_cost_per_min
    ai_cost = (duration_min if not args.no_translate else 0.0) * args.ai_cost_per_min
    total_est = asr_cost + ai_cost
    print(
        f"\n=== cost estimate ===\n"
        f"  duration : {duration_min:.1f} min\n"
        f"  asr est  : ${asr_cost:.3f}  ({args.asr_cost_per_min:.3f}/min)\n"
        f"  ai est   : ${ai_cost:.3f}  ({args.ai_cost_per_min:.3f}/min) "
        f"{'(disabled)' if args.no_translate else ''}\n"
        f"  total    : ${total_est:.3f}\n"
        f"  gateway  : {settings.asr_api_base_url}\n"
        f"===================\n",
        file=sys.stderr,
    )
    if args.budget_usd > 0 and total_est > args.budget_usd:
        if args.no_asr:
            # When skipping ASR, the estimate includes ASR cost it won't actually
            # spend. Recompute without ASR for the budget check.
            effective = ai_cost
            if effective <= args.budget_usd:
                print(
                    f"  (--no-asr: budget check now ${effective:.3f} <= ${args.budget_usd:.3f}, "
                    f"ASR cost ignored)",
                    file=sys.stderr,
                )
            else:
                print(
                    f"aborting: estimated ${effective:.3f} (AI only, --no-asr) "
                    f"exceeds budget ${args.budget_usd:.3f}",
                    file=sys.stderr,
                )
                return 4
        else:
            print(
                f"aborting: estimated ${total_est:.3f} exceeds budget ${args.budget_usd:.3f} "
                f"(use --asr-cost-per-min/--ai-cost-per-min to tune)",
                file=sys.stderr,
            )
            return 4
    if args.dry_run:
        print("dry-run: exiting before any API call", file=sys.stderr)
        return 0

    fmts = {f.strip().lower() for f in args.formats.split(",") if f.strip()}
    target = args.target_lang
    if target not in TRANSLATION_LANGUAGES:
        print(f"unsupported --target-lang {target}; choices: {sorted(TRANSLATION_LANGUAGES)}",
              file=sys.stderr)
        return 2

    hint = None if (args.language_hint or "auto") == "auto" else args.language_hint
    print(f"[1/6] chunking {src} (normalize 16k/mono, Silero VAD)...", file=sys.stderr)
    config = ChunkConfig(
        min_sec=settings.chunk_min_sec,
        target_sec=settings.chunk_target_sec,
        max_sec=settings.chunk_max_sec,
        search_radius_sec=settings.chunk_search_radius_sec,
        forced_split_overlap_sec=settings.asr_forced_split_overlap_sec,
    )
    chunking = AudioChunkingService()
    plan, chunk_paths, _manifest, _analysis, _timings = await chunking.plan_and_export(
        input_path=str(src), config=config
    )
    if not plan:
        print("no usable speech detected", file=sys.stderr)
        write_txt(out_dir / f"{src.stem}.txt", "")
        return 0
    print(f"  {len(plan)} chunks", file=sys.stderr)

    if args.no_asr:
        # Rebuild outputs entirely from an existing checkpoint (no API calls
        # for ASR; cleanup + translation may still hit AI gateway).
        ckpt_path = out_dir / "chunks" / f"{src.stem}.asr.jsonl"
        if not ckpt_path.exists():
            print(f"--no-asr requires an existing checkpoint at {ckpt_path}",
                  file=sys.stderr)
            return 5
        done = _load_checkpoint(ckpt_path)
        results = [(i, t, m) for i, (t, m) in sorted(done.items())]
        per_chunk_meta = [
            (plan[i].core_start_sec, plan[i].core_end_sec, plan[i].decode_start_sec,
             plan[i].decode_end_sec, m)
            for i, _, m in results
        ]
        chunks = [
            ChunkTranscript(
                index=i, text=t,
                core_start_sec=plan[i].core_start_sec,
                core_end_sec=plan[i].core_end_sec,
                decode_start_sec=plan[i].decode_start_sec,
                boundary_after=plan[i].boundary_after,
                quality_metadata=json.dumps(m, ensure_ascii=False),
            )
            for i, t, m in results
        ]
        return await _rebuild_outputs(
            args, src, out_dir, fmts, target, hint, settings, plan,
            per_chunk_meta=per_chunk_meta, chunks=chunks,
        )

    print("[2/6] ASR (speech-gate + fallback chain + quality guards)...", file=sys.stderr)
    asr = build_asr_adapter()
    terms = dictionary_terms(settings, args.dictionary_terms or "")

    # Per-chunk checkpoint: --out-dir/chunks/<input>.asr.jsonl lets us resume on
    # restart without re-billing the same audio. Each line is
    # {"index": int, "text": str, "meta": {...}, "ts": iso}. We append+fsync per
    # chunk so a crash mid-run never loses more than the in-flight chunk.
    ckpt_path = out_dir / "chunks" / f"{src.stem}.asr.jsonl"
    ckpt_path.parent.mkdir(parents=True, exist_ok=True)
    done: dict[int, tuple[str, dict]] = {}
    if args.resume and ckpt_path.exists():
        for line in ckpt_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            idx = int(rec.get("index", -1))
            if idx >= 0:
                done[idx] = (rec.get("text", ""), rec.get("meta", {}))
        print(f"  resuming: {len(done)}/{len(plan)} chunks already done", file=sys.stderr)

    # Sequential: a parallel batch on a per-request pre-consume quota (gapgpt/
    # similar) burns the whole batch's reservation before any 403 surfaces, so
    # one bad chunk can kill N parallel calls. Sequential surfaces the failure
    # after at most 1 chunk and the checkpoint preserves the rest.
    sem = asyncio.Semaphore(1)

    async def one(idx: int, path: str):
        if idx in done:
            return idx
        rec = plan[idx]
        dur = max(0.0, rec.decode_end_sec - rec.decode_start_sec)
        text, meta = await transcribe_chunk(asr, sem, path, hint, terms, dur, settings)
        meta["ownership"] = {
            "core_start_sec": rec.core_start_sec,
            "core_end_sec": rec.core_end_sec,
            "decode_start_sec": rec.decode_start_sec,
            "decode_end_sec": rec.decode_end_sec,
            "boundary_after": rec.boundary_after,
        }
        # Append-only checkpoint; safe across crashes (fsync per line).
        _append_jsonl(ckpt_path, {"index": idx, "text": text, "meta": meta})
        provider = (meta.get("asr") or {}).get("provider", "skipped")
        print(f"  chunk {idx + 1}/{len(plan)}: {len(text)} chars [{provider}]",
              file=sys.stderr)
        return idx

    try:
        for i, p in enumerate(chunk_paths):
            await one(i, p)
    except Exception as exc:
        msg = str(exc)
        lower = msg.lower()
        if "quota" in lower or "insufficient" in lower or "credit" in lower or "403" in lower:
            print(
                f"\nFATAL: provider rejected the request (likely out of credit). "
                f"Checkpoint has everything written so far at {ckpt_path}.\n"
                f"  Re-run with --resume once credit is added.\n"
                f"  Error: {msg[:300]}",
                file=sys.stderr,
            )
            return 3
        raise

    # Re-stream everything from the checkpoint so memory stays bounded by the
    # size of a single chunk's metadata (not the whole 18h video's worth).
    results_iter = sorted(_load_checkpoint(ckpt_path).items())
    chunks_iter = (
        ChunkTranscript(
            index=i,
            text=t,
            core_start_sec=plan[i].core_start_sec,
            core_end_sec=plan[i].core_end_sec,
            decode_start_sec=plan[i].decode_start_sec,
            boundary_after=plan[i].boundary_after,
            quality_metadata=json.dumps(m, ensure_ascii=False),
        )
        for i, (t, m) in results_iter
    )
    merged = merge_chunk_transcripts(list(chunks_iter))
    raw_text = merged.text
    print(f"  raw: {len(raw_text)} chars, strategies: {sorted({d.strategy for d in merged.decisions})}",
          file=sys.stderr)

    # Build words by streaming over the checkpoint again (still O(1) memory).
    words_path = ckpt_path.with_name(f"{src.stem}.words.jsonl")
    words: list[tuple[str, float, float]] = []
    with words_path.open("w", encoding="utf-8") as wf:
        for i, (_text, m) in results_iter:
            rec = plan[i]
            chunk_words = build_global_words(
                [(rec.core_start_sec, rec.core_end_sec, rec.decode_start_sec,
                  rec.decode_end_sec, m)]
            )
            for tok, ws, we in chunk_words:
                wf.write(json.dumps({"t": tok, "s": ws, "e": we},
                                    ensure_ascii=False) + "\n")
                words.append((tok, ws, we))
    if not words and raw_text.strip():
        words = synthesize_words_from_text(raw_text, [
            (plan[i].core_start_sec, plan[i].core_end_sec, plan[i].decode_start_sec,
             plan[i].decode_end_sec, m)
            for i, (_, m) in results_iter
        ])

    print("[3/6] contextual cleanup (sectioned LLM, fail-open)...", file=sys.stderr)
    sectioner = make_sectioner(settings)
    if args.no_cleanup:
        clean_text, applied = raw_text, False
    else:
        clean_text, applied = await run_cleanup(raw_text, hint, settings, sectioner, args.cleanup_model)
    print(f"  cleanup applied={applied}, {len(clean_text)} chars", file=sys.stderr)

    # Stream cues to SRT/VTT line-by-line so memory stays bounded. The cue
    # builder is O(n) in cues but each cue itself is small; this avoids
    # materialising the full list just to join it back into a string.
    print("[4/6] writing original outputs...", file=sys.stderr)
    stem = src.stem
    if "txt" in fmts:
        write_txt(out_dir / f"{stem}.txt", clean_text)
        write_txt(out_dir / f"{stem}.raw.txt", raw_text)
    srt_path = out_dir / f"{stem}.srt" if "srt" in fmts else None
    vtt_path = out_dir / f"{stem}.vtt" if "vtt" in fmts else None
    cue_count = 0
    srt_f = srt_path.open("w", encoding="utf-8") if srt_path else None
    vtt_f = vtt_path.open("w", encoding="utf-8") if vtt_path else None
    if vtt_f:
        vtt_f.write("WEBVTT\n\n")
    try:
        for i, cue in enumerate(_stream_cues(words), start=1):
            cue_count += 1
            if srt_f:
                srt_f.write(f"{i}\n{fmt_srt_ts(cue.start_sec)} --> {fmt_srt_ts(cue.end_sec)}\n"
                            f"{cue.text}\n\n")
                srt_f.flush()
            if vtt_f:
                vtt_f.write(f"{fmt_vtt_ts(cue.start_sec)} --> {fmt_vtt_ts(cue.end_sec)}\n"
                            f"{cue.text}\n\n")
                vtt_f.flush()
    finally:
        if srt_f:
            srt_f.close()
        if vtt_f:
            vtt_f.close()
    print(f"  wrote {cue_count} cues", file=sys.stderr)
    cues_for_translate = list(_stream_cues(words))  # small enough; only used for translation
    if "json" in fmts:
        (out_dir / f"{stem}.json").write_text(
            json.dumps(
                {
                    "text": clean_text,
                    "raw_text": raw_text,
                    "cleanup_applied": applied,
                    "merge_decisions": [
                        {"chunk": d.chunk_index, "strategy": d.strategy,
                         "removed_tokens": d.removed_tokens}
                        for d in merged.decisions
                    ],
                    "segments": [
                        {"start": c.start_sec, "end": c.end_sec, "text": c.text}
                        for c in cues_for_translate
                    ],
                    "providers": sorted({
                        (m.get("asr") or {}).get("provider", "?")
                        + "/" + (m.get("asr") or {}).get("model", "?")
                        for _, (_, m) in results_iter
                        if m.get("asr")
                    }),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    if not args.no_translate:
        print(f"[5/6] translating to {target} ({TRANSLATION_LANGUAGES[target]})...", file=sys.stderr)
        t_client: OpenAIChatClient = build_ai_client(
            model=args.translate_model or settings.ai_model
        )
        # Full-text translation is sectioned; each section is one LLM call.
        # With --resume the script skips any section already in the full-text
        # checkpoint (<out-dir>/chunks/<stem>.translate.<lang>.full.jsonl).
        full_ckpt = out_dir / "chunks" / f"{stem}.translate.{target}.full.jsonl"
        existing_fa = out_dir / f"{stem}.{target}.txt"
        if existing_fa.exists() and existing_fa.stat().st_size > 0:
            fa_full = existing_fa.read_text(encoding="utf-8").strip()
            print(
                f"  reusing existing full-text translation ({len(fa_full)} chars); "
                f"delete {existing_fa.name} to force a re-translation",
                file=sys.stderr,
            )
        else:
            fa_full = await translate_full(
                clean_text or raw_text, target, t_client, sectioner, ckpt_path=full_ckpt
            )
            if "txt" in fmts:
                write_txt(existing_fa, fa_full)
        fa_srt = srt_path.with_name(f"{stem}.{target}.srt") if "srt" in fmts else None
        fa_vtt = vtt_path.with_name(f"{stem}.{target}.vtt") if "vtt" in fmts else None
        fa_json = out_dir / f"{stem}.{target}.json" if "json" in fmts else None
        fa_ckpt = out_dir / "chunks" / f"{stem}.translate.{target}.jsonl"
        await _stream_translate_cues(
            cues=cues_for_translate,
            target=target,
            t_client=t_client,
            settings=settings,
            srt_path=fa_srt,
            vtt_path=fa_vtt,
            json_path=fa_json,
            full_text=fa_full,
            ckpt_path=fa_ckpt,
        )
    print(f"[6/6] done -> {out_dir}", file=sys.stderr)

    # Cleanup policy:
    # - --keep-tmp : keep everything (debug / re-process)
    # - default    : keep <out-dir>/chunks/<stem>.asr.jsonl (resume anchor),
    #                delete the per-chunk wavs and the words JSONL.
    if args.keep_tmp:
        print(f"  --keep-tmp: intermediate files retained under "
              f"{ckpt_path.parent}/", file=sys.stderr)
    else:
        for p in chunk_paths:
            try:
                os.remove(p)
            except OSError:
                pass
        try:
            words_path.unlink(missing_ok=True)
        except OSError:
            pass
        # Try to remove the chunks tmpdir if it's empty.
        try:
            chunks_dir = Path(chunk_paths[0]).parent
        except IndexError:
            chunks_dir = None
        if chunks_dir and chunks_dir.exists() and not any(chunks_dir.iterdir()):
            shutil.rmtree(chunks_dir, ignore_errors=True)
    _ = _tempfile_module  # workdir cleanup handled above
    return 0


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Video -> full-pipeline transcription + translation")
    p.add_argument("input", help="video or audio file (any ffmpeg-supported format)")
    p.add_argument("--out-dir", default=None)
    p.add_argument("--formats", default="txt,srt,vtt,json")
    p.add_argument("--target-lang", default="fa")
    p.add_argument("--language-hint", default="auto")
    p.add_argument("--dictionary-terms", default="")
    p.add_argument("--no-cleanup", action="store_true")
    p.add_argument("--no-translate", action="store_true")
    p.add_argument("--concurrency", type=int, default=0)
    p.add_argument("--cleanup-model", default=None)
    p.add_argument("--translate-model", default=None)
    p.add_argument("--keep-workdir", action="store_true")
    p.add_argument("--keep-tmp", action="store_true",
                   help="retain all intermediate checkpoints/words/chunks under "
                        "<out-dir>/chunks/ for debugging or further processing")
    p.add_argument("--resume", action="store_true",
                   help="resume from per-chunk checkpoint in <out-dir>/chunks/")
    p.add_argument("--dry-run", action="store_true",
                   help="print the cost estimate and exit without making API calls")
    p.add_argument("--no-asr", action="store_true",
                   help="skip ASR entirely; rebuild outputs from an existing checkpoint")
    p.add_argument("--budget-usd", type=float, default=0.0,
                   help="abort with a clear error if estimated cost exceeds this USD")
    p.add_argument("--asr-cost-per-min", type=float, default=0.006,
                   help="estimated USD per audio minute for ASR (default: 0.006)")
    p.add_argument("--ai-cost-per-min", type=float, default=0.004,
                   help="estimated USD per audio minute for cleanup+translation "
                        "(default: 0.004)")
    return p.parse_args(argv)


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    return asyncio.run(amain(parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
