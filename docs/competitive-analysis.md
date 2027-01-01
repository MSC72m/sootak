# Competitive analysis

How Sootak compares with the tools people usually reach for. Measured
numbers are ours (Apple M4, CPU, `tiny` int8 — see
[benchmarks](benchmarks.md)); everything else is labeled with its source
and is **not** a head-to-head claim.

## The landscape, honestly segmented

Sootak is not a whisper engine and not a desktop dictation app. It is a
**server-side, bot-native transcription product**: multi-tenant API +
Bale/Telegram bots + MiniApp, paid reservations with exactly-once
settlement, resumable chunked processing over a real queue, and
provider-swappable ASR (OpenAI-compatible API or self-hosted
whisper.cpp). Competitors mostly win on an axis Sootak doesn't play on,
and vice versa.

## Feature matrix

| Capability | Sootak | faster-whisper / whisper.cpp | WhisperX | OpenWhispr | Telegram Premium native |
|---|---|---|---|---|---|
| Deployment model | Self-hosted server (Docker Compose), multi-tenant | Library / CLI engine | Library / CLI pipeline | Desktop app (macOS/Win/Linux) + mobile | Inside Telegram only |
| Bot/API surface | REST API + Bale + Telegram bots + MiniApp (first-class) | Python library only | CLI/library | REST API + MCP for notes data | `messages.transcribeAudio` user API; bots cannot call it for users |
| Long-form audio | VAD-chunked, bounded RSS (flat ~520 MB at 4→12 min, measured) | Single-pass; RSS grows with input (642 MB → 1,282 MB measured) | VAD pre-segmentation + batched inference | Meeting recording with disk spooling | Voice messages only; length-capped |
| Partial results while processing | Yes — `raw_partial` watermark via polling | No (batch) | No (batch) | Live captions in meetings | Pending flag while transcribing |
| Word timestamps | Whisper-estimated, absolute timeline (exposed in result API + SRT/VTT) | Approximate | **Forced-aligned (wav2vec2), ~93% precision vs ~85%** | Streaming timestamps | None (flat text) |
| Speaker diarization | **No (known gap)** | No | **Yes (pyannote, needs HF token)** | Yes (local + cloud speakers) | No |
| Silence / hallucination gate | Silero VAD planning + RMS speech gate per chunk | Optional Silero VAD filter | Built-in VAD | Local speech gate | n/a |
| Billing / usage metering | Built-in credits, reserve→settle/release, cost ledger | None | None | Subscription plans (vendor's own) | Premium subscription |
| Summaries / tasks / translation | Built-in AI features over the transcript | No | No | Notes + AI actions | Chat translation (separate feature) |
| Offline / self-hosted ASR | whisper.cpp provider + cloud providers behind one port | Yes (that's the point) | Yes | Yes (local models default) | No (Telegram servers) |
| Cost model | Self-host infra; ASR at provider rates | Free (your hardware) | Free (your hardware) | Free local; Cloud plans paid | Premium subscription |

Sources: OpenWhispr docs/README (hybrid local/cloud dictation, meeting
diarization, notes, API/MCP, paid Cloud tiers); WhisperX/faster-whisper
comparisons (forced alignment precision, pyannote diarization, ~30–40%
alignment+diarization overhead over faster-whisper); Telegram API docs
(`messages.transcribeAudio`, trial quotas, boosted-group access) and
Premium feature descriptions (received voice/video messages only, flat
text under the bubble).

## Measured performance (ours, same methodology for all rows)

From `scripts/benchmark.py` (M4 CPU, `tiny` int8, both sides same model):

| Audio | Single-pass faster-whisper | Sootak chunked |
|---|---|---|
| 18s | RTF 0.032, 411 MB | RTF 0.041, 392 MB |
| 4 min | RTF 0.022, 642 MB | RTF 0.042, 517 MB |
| 12 min | RTF 0.028, 1,282 MB | RTF 0.040, 520 MB |

Third-party published numbers (different hardware/models — context only,
not a ranking): SYSTRAN's faster-whisper README benchmarks large-v2 on an
RTX 3070 Ti at roughly 4× the reference implementation's speed (int8 and
batched fp16 variants faster still); WhisperX reports up to 70× realtime
with batched large models on GPU. GPU numbers do not transfer to CPU
deployments; the transferable claim is the *memory shape*: single-pass
grows with input length, chunked streaming does not.

## Where Sootak genuinely wins

- **Bot-native, end-to-end**: no competitor here ships Telegram+Bale bots,
  a MiniApp, reservations, receipts, and AI features as one product.
  Telegram's own transcription can't be used by bots at all, caps length,
  and returns flat text with no exports or automation.
- **Paid reliability**: exactly-once settlement under concurrent
  callbacks (row-locked, regression-tested), reserve-before-work billing,
  idempotent chunk processing with stale-claim recovery — none of the
  engines/apps above have a billing/resource lifecycle to be correct
  about.
- **Long-form operability**: bounded RSS, per-chunk retry/resume,
  partials while processing, poison-message survival — proven by the
  real-queue e2e, not just claimed.
- **Provider freedom**: OpenAI-compatible APIs or self-hosted whisper.cpp
  behind one port, with fallback chaining and an RMS speech gate that
  refuses to hallucinate on silence.

## Known gaps (admitted, on the record)

- **No speaker diarization** — WhisperX/OpenWhispr win multi-speaker
  meetings outright today.
- **No forced alignment** — our word timestamps are Whisper's estimates
  rebased onto the timeline, not wav2vec2-aligned; expect drift.
- **No desktop dictation UX** — OpenWhispr owns "speak anywhere by
  hotkey"; Sootak is a server product.
- **Polling, not streaming** — partials arrive via poll/watermark, not a
  live token stream.
