# Sootak Internal Schemas v1

This document defines minimal internal queue/task payloads for v1.
It intentionally avoids over-modeling.

## 1) Envelope

```json
{
  "message_id": "msg_01J...",
  "type": "transcription.prepare.v1",
  "occurred_at": "2026-04-11T12:34:56Z",
  "trace_id": "trc_01J...",
  "idempotency_key": "idem_01J...",
  "payload": {}
}
```

Required:
- `message_id`
- `type`
- `occurred_at`
- `trace_id`
- `idempotency_key`
- `payload`

## 2) Queues

Required:
- `q.transcription.prepare`
- `q.transcription.chunk`

Optional optimization:
- `q.transcription.aggregate`

Optional later:
- `q.ai.run`

Upload flow note:
- Direct-to-S3 upload control flow is API-driven and does not require a separate upload queue in Phase 2.
- `transcription.prepare.v1` is published by `POST /v1/transcriptions`:
  - when a completed `upload_id` is submitted.
- Reuse behavior:
  - completed uploads are reusable for repeated test runs and retries,
  - `upload_id` is the canonical reuse key between upload and transcription APIs.

## 3) Message Types

## 3.1 `transcription.prepare.v1`

Queue: `q.transcription.prepare`

```json
{
  "transcription_id": "trn_01J...",
  "user_id": "usr_01J...",
  "source_channel": "bale",
  "audio_object_key": "raw/2026/04/trn_01J.../input.mp3",
  "language_hint": "fa",
  "chunk_config": {
    "min_sec": 15,
    "target_sec": 25,
    "max_sec": 40,
    "search_radius_sec": 6
  }
}
```

## 3.2 `transcription.chunk.v2`

Queue: `q.transcription.chunk`

```json
{
  "transcription_id": "trn_01J...",
  "chunk_id": "chk_01J...",
  "chunk_index": 12,
  "chunk_object_key": "chunks/2026/04/trn_01J.../000012.wav",
  "core_start_sec": 300.0,
  "core_end_sec": 325.0,
  "decode_start_sec": 299.25,
  "decode_end_sec": 325.0,
  "boundary_after": "silero_gap",
  "language_hint": "fa"
}
```

## 3.3 `transcription.aggregate.v1` (optional)

Queue: `q.transcription.aggregate`

```json
{
  "transcription_id": "trn_01J...",
  "trigger_chunk_index": 12
}
```

MVP default:
- disabled unless inline aggregation bottlenecks.

## 3.4 `ai.run.v1` (later)

Queue: `q.ai.run`

```json
{
  "ai_run_id": "air_01J...",
  "transcription_id": "trn_01J...",
  "user_id": "usr_01J...",
  "feature": "summary",
  "options": {
    "length": "short",
    "target_language": "en"
  }
}
```

## 4) Idempotency Keys

- `transcription.prepare:{transcription_id}`
- `transcription.chunk:{chunk_id}`
- `transcription.aggregate:{transcription_id}:{revision}`
- `ai.run:{ai_run_id}`

## 5) Retry Defaults

- `q.transcription.prepare`: max 5 retries, backoff 2s -> 60s.
- `q.transcription.chunk`: max 7 retries, backoff 1s -> 90s.
- `q.transcription.aggregate` (if enabled): max 5 retries, backoff 2s -> 30s.
- `q.ai.run` (later): max 4 retries, backoff 2s -> 45s.

## 6) Evolution Rule

- Add fields in-place when backward compatible.
- Breaking changes require a new `type` version suffix (`.v2`).
