# Sootak API Contracts v1

This is the simplified, product-facing API contract for v1.

Design goals:
- Keep MVP simple (KISS).
- Use product terminology (`transcriptions`) externally.
- Preserve async job model internally.
- Include business and billing-facing contracts without forcing full payment implementation now.

## 1) Principles

- Versioning: `/v1/...`
- Auth: bearer token or integration token.
- Transport: JSON (upload + transcription control plane).
- Async pattern: create request -> poll status/partial/result.
- Idempotency: `Idempotency-Key` supported on create endpoints.

## 2) Canonical Resources

- `Transcription`
- `AiRun` (user-triggered summary/tasks/translation run)
- `Output`
- `UserProfile`
- `BillingUsage`
- `BillingEntitlements`

Note:
- `transcription_id` maps to internal job id.

## 3) Status Enums

## 3.1 Transcription Status
- `uploading`
- `queued`
- `processing`
- `partial_available`
- `completed`
- `failed`
- `canceled`

## 3.2 AI Run Status
- `queued`
- `processing`
- `completed`
- `failed`
- `canceled`

## 4) Endpoints

## 4.1 Initiate Upload (Direct-to-S3)

`POST /v1/uploads/initiate`

Body (`application/json`):
- `source_channel` required (`web|bale|telegram|rubika`)
- `filename` required
- `content_type` required
- `size_bytes` required
- `language_hint` optional
- `single_speaker_mode` optional (default false)

Response `202`:

```json
{
  "upload_id": "upl_01J...",
  "status": "uploading",
  "progress_percentage": 0,
  "object_key": "raw/2026/04/upl_01J.../input.mp3",
  "multipart_upload_id": "2~AbCd",
  "total_parts": 8,
  "expires_at": "2026-04-11T13:34:56Z",
  "complete_url": "/v1/uploads/upl_01J.../complete"
}
```

## 4.2 Sign Upload Parts

`POST /v1/uploads/{upload_id}/parts/sign`

Body (`application/json`):
- `part_numbers` required integer array

Response `200`:

```json
{
  "upload_id": "upl_01J...",
  "parts": [
    {"part_number": 1, "url": "https://..."},
    {"part_number": 2, "url": "https://..."}
  ]
}
```

## 4.3 Complete Upload

`POST /v1/uploads/{upload_id}/complete`

Body (`application/json`):
- `parts` required array of `{part_number, etag}`

Response `200`:

```json
{
  "upload_id": "upl_01J...",
  "status": "uploaded",
  "progress_percentage": 100
}
```

## 4.4 Report Upload Progress

`POST /v1/uploads/{upload_id}/progress`

Body (`application/json`):
- `uploaded_parts` required integer

Response `200`:

```json
{
  "upload_id": "upl_01J...",
  "status": "uploading",
  "progress_percentage": 18
}
```

## 4.5 Start Transcription (Canonical)

`POST /v1/transcriptions`

Body (`application/json`):
- `upload_id` required (must reference a completed upload session)
- `language_hint` optional
- `single_speaker_mode` optional (default false)

Behavior notes:
- Canonical ingestion path is upload-first (`/v1/uploads/*`) then transcription creation by `upload_id`.
- `upload_id` reuse is supported to avoid re-uploading the same media in repeated test/client runs.

Response `202`:

```json
{
  "transcription_id": "trn_01J...",
  "status": "queued",
  "created_at": "2026-04-11T12:34:56Z",
  "poll": {
    "status_url": "/v1/transcriptions/trn_01J...",
    "partial_url": "/v1/transcriptions/trn_01J.../partial",
    "result_url": "/v1/transcriptions/trn_01J.../result"
  }
}
```

## 4.6 Get Transcription Status

`GET /v1/transcriptions/{transcription_id}`

Response `200`:

```json
{
  "transcription_id": "trn_01J...",
  "status": "partial_available",
  "progress": {
    "chunk_total": 220,
    "chunk_done": 57,
    "chunk_failed": 1,
    "percent": 26
  },
  "updated_at": "2026-04-11T12:36:20Z"
}
```

## 4.7 Get Partial Transcript

`GET /v1/transcriptions/{transcription_id}/partial?since_revision=14`

Response `200`:

```json
{
  "transcription_id": "trn_01J...",
  "status": "partial_available",
  "revision": 15,
  "assembled_until_chunk": 60,
  "text": "...",
  "updated_at": "2026-04-11T12:36:20Z"
}
```

Response `204`:
- no newer revision than `since_revision`.

## 4.8 Get Final Transcript

`GET /v1/transcriptions/{transcription_id}/result`

Response `200`:

```json
{
  "transcription_id": "trn_01J...",
  "status": "completed",
  "output_type": "raw_complete",
  "text": "...",
  "completed_at": "2026-04-11T12:44:10Z"
}
```

Response `409`:
- final not ready.

## 4.5 Cancel Transcription

`POST /v1/transcriptions/{transcription_id}/cancel`

Response `202`:

```json
{
  "transcription_id": "trn_01J...",
  "status": "canceled"
}
```

## 4.6 List Transcriptions

`GET /v1/transcriptions?limit=20&cursor=...`

Response `200`:

```json
{
  "items": [
    {
      "transcription_id": "trn_01J...",
      "status": "completed",
      "created_at": "2026-04-11T12:34:56Z"
    }
  ],
  "next_cursor": "..."
}
```

## 4.7 Get User Profile

`GET /v1/me`

## 4.8 Update Preferences

`PATCH /v1/me/preferences`

Body example:

```json
{
  "language": "fa",
  "output_style": "default"
}
```

## 4.9 Trigger AI Feature

`POST /v1/transcriptions/{transcription_id}/ai`

Body:

```json
{
  "feature": "summary",
  "options": {
    "length": "short",
    "target_language": "en"
  }
}
```

Allowed `feature`:
- `summary`
- `tasks`
- `translation`

Response `202`:

```json
{
  "ai_run_id": "air_01J...",
  "transcription_id": "trn_01J...",
  "feature": "summary",
  "status": "queued"
}
```

## 4.10 Get AI Run Status

`GET /v1/ai-runs/{ai_run_id}`

Response `200`:

```json
{
  "ai_run_id": "air_01J...",
  "transcription_id": "trn_01J...",
  "feature": "summary",
  "status": "completed",
  "output_url": "/v1/transcriptions/trn_01J.../outputs/summary"
}
```

## 4.11 Get Output by Type

`GET /v1/transcriptions/{transcription_id}/outputs/{output_type}`

Allowed `output_type`:
- `raw_partial`
- `raw_complete`
- `summary`
- `tasks`
- `translation`

## 4.12 Billing Usage

`GET /v1/billing/usage`

Response `200`:

```json
{
  "period": "2026-04",
  "audio_seconds_used": 12345,
  "jobs_used": 42,
  "plan_code": "free"
}
```

## 4.13 Billing Entitlements

`GET /v1/billing/entitlements`

Response `200`:

```json
{
  "can_transcribe": true,
  "can_use_summary": false,
  "max_audio_seconds_per_job": 14400,
  "max_jobs_per_day": 20
}
```

## 4.14 Create Payment Intent (Reserved)

`POST /v1/billing/payments/intents`

v1 behavior:
- may return `501 Not Implemented` until payment activation phase.

## 4.15 Internal Admin: Upsert ASR Provider Limits

`PUT /v1/internal/admin/asr-limits`

Purpose:
- Internal control-plane endpoint for live ASR rate-limit tuning.
- Updates DB source-of-truth and invalidates memory + Redis caches.

Operational notes:
- Intended for SRE/backend operators, not end-user clients.
- Safe to call while workers are processing; new limits propagate on next refresh/invalidation cycle.
- Recommended workflow: start conservative, observe deny/wait metrics, then tune upward.

Body (`application/json`):
- `provider` required (`openai_whisper` currently)
- `requests_per_minute` required integer > 0
- `tokens_per_minute` required integer > 0
- `burst_requests` required integer > 0
- `is_enabled` required boolean

Response `200`:

```json
{
  "provider": "openai_whisper",
  "requests_per_minute": 500,
  "tokens_per_minute": 500000,
  "burst_requests": 20,
  "is_enabled": true
}
```

## 4.16 Internal Admin: Get ASR Provider Limits

`GET /v1/internal/admin/asr-limits/{provider}`

Meaning:
- Returns the currently effective limit policy for a provider key.
- Use this endpoint to confirm a previous update has propagated.

Response `200`:

```json
{
  "provider": "openai_whisper",
  "requests_per_minute": 500,
  "tokens_per_minute": 500000,
  "burst_requests": 20,
  "is_enabled": true
}
```

## 4.17 Internal Admin: Delete ASR Provider Override

`DELETE /v1/internal/admin/asr-limits/{provider}`

Behavior:
- Removes provider override row from DB.
- Effective runtime config falls back to typed application defaults.

Response `200`:

```json
{
  "provider": "openai_whisper",
  "deleted": true
}
```

Internal endpoint policy:
- These endpoints are operational/admin contracts (not product-facing).
- Restrict to admin/trusted network access.
- Apply auditing/logging for all mutations.

## 4.18 Internal Admin: Query Operational Metrics

`GET /v1/internal/admin/metrics?metric_name=...&limit=200`

Purpose:
- Read DB-backed aggregated runtime metrics for workers and rate limiter behavior.

Metric semantics:
- `sample_count`: number of observed samples in the bucket.
- `sum_value`: total of all sample values in the bucket.
- `avg_value`: computed as `sum_value / sample_count`.
- `min_value` / `max_value`: extrema within the bucket.
- `tags`: low-cardinality dimensions (for example `provider=openai_whisper`, `result=ok`).
- `bucket_start`: UTC start time of aggregation bucket (minute-granularity currently).

Query params:
- `metric_name` optional exact filter.
- `limit` optional integer (max 1000).

Response `200`:

```json
{
  "items": [
    {
      "metric_name": "asr_limiter_wait_ms",
      "bucket_start": "2026-04-17T21:40:00+00:00",
      "tags": {"provider": "openai_whisper"},
      "sample_count": 84,
      "sum_value": 2319.4,
      "avg_value": 27.612,
      "min_value": 0.1,
      "max_value": 201.2
    }
  ]
}
```

Current metric catalog (v1):
- `asr_limiter_wait_ms`: end-to-end limiter waiting time before ASR call.
- `asr_estimated_tokens`: estimated token budget consumed per ASR call.
- `asr_global_reserve`: global reservation outcomes, tagged by `result=ok|denied|fallback_local`.
- `asr_local_wait_s`: local fallback wait duration when global reservation is unavailable.
- `worker_prepare_duration_ms`: prepare worker total handling duration.
- `worker_prepare_chunk_count`: number of chunks emitted by prepare phase.
- `worker_chunk_duration_ms`: chunk worker handling duration.
- `worker_chunk_transcript_chars`: produced transcript length for completed chunk tasks.

How to add a new metric (engineering contract):
1. Choose a stable `metric_name` that reflects one concern only.
2. Use low-cardinality `tags` only (`provider`, `result`, `phase`); avoid IDs like `job_id`/`chunk_id`.
3. Emit via the shared metrics store in hot paths (buffered, async, non-blocking).
4. Update this document with name, unit, and interpretation.
5. Validate with `GET /v1/internal/admin/metrics?metric_name=<name>` after deployment.

Retention and volume guidance:
- Metrics are aggregate buckets, not raw event rows, to keep write/read cost predictable.
- Prefer increasing aggregation coverage over adding high-cardinality dimensions.

## 5) Error Shape

```json
{
  "error": {
    "code": "RATE_LIMITED",
    "message": "Too many requests",
    "details": {}
  },
  "trace_id": "trc_01J..."
}
```

Common error codes:
- `VALIDATION_ERROR` (400/422)
- `UNAUTHORIZED` (401)
- `FORBIDDEN` (403)
- `NOT_FOUND` (404)
- `CONFLICT` (409)
- `INTERNAL_ERROR` (500)

## 6) Status Codes

- `200`, `202`, `204`
- `400`, `401`, `403`, `404`, `409`, `413`, `415`, `429`, `501`

## 7) Bale-First Note

- Bale is the first adapter implementation.
- It uses the same transcription and AI endpoints.
- No webhook push requirement for MVP; polling is canonical.
