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
