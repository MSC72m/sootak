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
- Transport: JSON + multipart for upload.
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

## 4.1 Start Transcription

`POST /v1/transcriptions`

Body (`multipart/form-data`):
- `file` required
- `source_channel` required (`web|bale|telegram|rubika`)
- `language_hint` optional
- `single_speaker_mode` optional (default false)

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

## 4.2 Get Transcription Status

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

## 4.3 Get Partial Transcript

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

## 4.4 Get Final Transcript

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

## 6) Status Codes

- `200`, `202`, `204`
- `400`, `401`, `403`, `404`, `409`, `413`, `415`, `429`, `501`

## 7) Bale-First Note

- Bale is the first adapter implementation.
- It uses the same transcription and AI endpoints.
- No webhook push requirement for MVP; polling is canonical.
