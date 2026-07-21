# ASR quality pipeline v1

## Operational model

Sootak uses a queue-based batch ASR pipeline designed for clips through 12–18-hour recordings. Input is normalized by FFmpeg to mono 16 kHz `pcm_s16le` WAV, then segmented by the vendored Silero VAD ONNX model and exported through bounded byte windows. No production path decodes a whole recording into a NumPy buffer. Every chunk has a non-overlapping core range and a decode range; decode context is added only on an unavoidable forced split. Chunk workers apply an RMS speech gate before ASR, normalize transcript text, and persist provider/gate/postprocessing/ownership metadata per chunk.

`ASR_NORMALIZE_ENABLED=true` requires `ASR_FFMPEG_BINARY`. Bale cost estimates use `ASR_FFPROBE_BINARY` to read container duration only. Startup fails fast if required FFmpeg is unavailable; `/health` reports FFmpeg, primary ASR configuration, and an enabled whisper.cpp sidecar. Ensure worker temporary disk can hold the normalized WAV plus bounded chunk artifacts for the longest accepted recording; memory stays bounded by `ASR_WAV_SCAN_WINDOW_BYTES`, chunk duration, and configured worker fanout.

A zero-chunk plan and an all-empty final transcript terminate as `FAILED` with `no_audio` or `insufficient_speech`; reservations are released. This avoids a completed-but-unreadable blank result.

## Provider and context policy

The primary provider is configured by `ASR_PROVIDER` (normally `scribe_v2`). `ASR_FALLBACK_ON_ERROR`, `ASR_SECONDARY_PROVIDER`, and `ASR_SECONDARY_MODEL` build an ordered fallback chain. `openai_whisper` and whisper.cpp receive the safe custom dictionary prompt; Scribe does **not** receive the unsupported Whisper `prompt` field. `ASR_WHISPER_CPP_ENABLED=true` enables the local `/inference` adapter.

`TEXT_SECTION_MAX_TOKENS` is an effective quality threshold, deliberately below any model’s advertised context window. `tiktoken` (`TEXT_TOKEN_COUNTER=tiktoken`) is used when available; the configured character heuristic is an explicit fallback. The same `TranscriptSectioner` is used for cleanup and intelligence. Translation, tasks, and chapters merge every mapped section. Summaries use a bounded map/reduce pass using `summarize_reduce` prompts; a failed reduce fails the feature rather than silently dropping later sections.

## Configuration

Copy the quality block in `.env.example`. Important controls are:

- normalization/VAD: `ASR_NORMALIZE_*`, `ASR_FFMPEG_*`, `ASR_WAV_SCAN_WINDOW_BYTES`, `ASR_SILERO_VAD_*`, `ASR_FORCED_SPLIT_OVERLAP_SEC`;
- silence protection: `ASR_SPEECH_GATE_*`;
- cleanup: `ASR_CLEANUP_*`, `QUEUE_NAME_CLEANUP`, `TASK_RETRY_CLEANUP_MAX`;
- dictionary/snippets: `ASR_DICTIONARY_TERMS`, `ASR_DICTIONARY_PROMPT_MAX_CHARS`, `ASR_SNIPPETS_JSON`;
- context: `TEXT_TOKEN_COUNTER`, `TEXT_TIKTOKEN_ENCODING`, `TEXT_SECTION_MAX_TOKENS`, `TEXT_SECTION_OVERLAP_TOKENS`.

Dictionary terms are global configuration today, not per-user data. Snippets are JSON spoken-trigger-to-replacement mappings, applied after cleanup at Unicode-aware word boundaries, longest trigger first.

## OpenWhispr mechanism audit

| # | Mechanism | Sootak status |
|---:|---|---|
| 1 | Capture constraints | Client-side capture is not applicable to the server API. Upload limits and server-side silence checks are the substitute. |
| 2 | Microphone robustness | Client-side microphone UI is not applicable. Server-side normalization, gate, and no-audio termination defend downstream quality. |
| 3 | Deterministic audio normalization | Implemented with FFmpeg, `-vn`, mono/16 kHz/PCM16 output. |
| 4 | RMS speech gate | Implemented before each ASR request with configurable OpenWhispr-style thresholds. |
| 5 | VAD-aware boundaries | Implemented with the vendored Silero 5.1.2 ONNX model; energy/WebRTC production paths were removed. |
| 6 | Silence-aware chunking | Implemented with Silero speech intervals, explicit core/decode ranges, and overlap only at forced splits. |
| 7 | Custom dictionary prompting | Implemented for Whisper-compatible adapters; normalized, deduplicated, complete-term capped global hints. |
| 8 | Dictionary echo filtering | Implemented conservatively after ASR when a prompt was used, including Unicode/Persian text. |
| 9 | Forced language | Implemented via base language codes (`en-US` → `en`, etc.); `auto` remains explicit. |
| 10 | Transcript cleanup | Implemented as a separate post-assembly LLM stage with raw-text fallback. |
| 11 | Preserve language/technical terms | Implemented in English, Persian, and generic cleanup instructions. |
| 12 | Context-aware sectioning | Implemented with tiktoken-first token counting, pseudo-semantic splits, and context-only overlap. |
| 13 | Long-transcript postprocessing | Implemented for cleanup and all intelligence features; no section is silently discarded. |
| 14 | Dictation routing | Safe resolver exists. Default routing is cleanup/skip; no transcript can invoke commands by itself. |
| 15 | Agent processing | Product-specific and intentionally disabled: no executor contract is wired, even when the config flag exists. |
| 16 | Spoken snippets | Implemented post-cleanup with config JSON and Unicode-aware boundaries. |
| 17 | Model-agnostic provider contract | Implemented with structured provider/model/latency result metadata. |
| 18 | Local whisper.cpp | Implemented as an opt-in HTTP `/inference` adapter with health probing. |
| 19 | Provider fallback | Implemented as ordered primary/secondary retry on provider error. |
| 20 | Streaming ASR | Not applicable to the current queue/batch product. Progressive text is assembled from completed chunks; live partial-token ASR is not claimed. |
| 21 | Dependency and health checks | Implemented: startup FFmpeg validation and readiness reporting without sending user audio to cloud ASR. |
| 22 | Quality telemetry | Implemented with per-chunk persisted gate/provider/latency/prompt/postprocessing metadata plus metrics. |

## Schema rollout

Apply Alembic migrations `0022_cleanup_metadata` and `0023_chunk_ownership` after the existing `0021_canonicalize_plan_catalog` lineage. They add cleanup/quality metadata and replace ambiguous chunk ranges with explicit core/decode ownership ranges. The repository currently has a pre-existing unrelated Alembic head (`0013_add_transcription_title`); deployments should use the project’s established `alembic upgrade heads` procedure.


`0023_chunk_ownership` also changes the chunk message to `transcription.chunk.v2`. Stop prepare/chunk workers, allow or explicitly cancel all existing `transcription.chunk.v1` messages, run `alembic upgrade heads`, then start the new workers. The new worker intentionally has no v1 payload reader or ambiguous `start_sec`/`end_sec` compatibility path.
