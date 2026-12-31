# Sootak API Contracts v1

This document describes the current production-oriented API contract for v1.

The public surface is intentionally simpler than the internal worker graph:
- upload is direct-to-object-storage,
- transcription is an async resource,
- status and partial text are polled,
- adapters can consume either snapshot partials or delta-based partial revisions.

## 1) Principles

- Versioning: `/v1/...`
- Auth: bearer token or integration token
- Transport: JSON for control-plane endpoints
- Async pattern: create request -> poll status/partial/result
- Idempotency: `Idempotency-Key` is supported on create endpoints
- Canonical resource name: `transcription`

## 2) Canonical Resources

- `Transcription`
- `UploadSession`
- `Output`
- `AiRun`
- `UserProfile`
- `BillingUsage`
- `BillingEntitlements`

Note:
- `transcription_id` maps to the internal transcription aggregate.
- External adapters must treat backend status as the source of truth.

## 3) Status Enums

## 3.1 Transcription Status

- `uploading`
- `queued`
- `processing`
- `partial_available`
- `completed`
- `failed`
- `canceled`

Semantics:
- `uploading`: raw media is still being uploaded or finalized
- `queued`: upload is complete and the request is waiting for prepare work
- `processing`: prepare/chunk execution is active, but no contiguous partial text is available yet
- `partial_available`: at least one contiguous partial revision exists
- `completed`: all required chunks were assembled and final text is persisted
- `failed`: terminal failure
- `canceled`: terminal user/system cancel accepted

## 3.2 AI Run Status

- `queued`
- `processing`
- `completed`
- `failed`
- `canceled`

## 4) Endpoints

## 4.1 Initiate Upload

`POST /v1/uploads/initiate`

Body (`application/json`):
- `source_channel` required (`web|bale|telegram|rubika`)
- `filename` required
- `content_type` required
- `size_bytes` required
- `language_hint` optional
- `single_speaker_mode` optional, default `false`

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

Notes:
- This is the canonical ingestion path in the current system.
- Upload sessions are created before the transcription row exists.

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

## 4.3 Report Upload Progress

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

Notes:
- Progress is part-count based.
- Adapter-facing progress rendering may map this into a different display scale.

## 4.4 Complete Upload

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

## 4.5 Start Transcription

`POST /v1/transcriptions`

Body (`application/json`):
- `upload_id` required and must reference a completed upload session
- `language_hint` optional
- `single_speaker_mode` optional, default `false`

Behavior notes:
- The current canonical path is upload-first then transcription creation by `upload_id`.
- `upload_id` reuse is supported for repeated client runs against the same raw media.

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
    "progress_percentage": 64,
    "chunk_total": 220,
    "chunk_done": 57,
    "chunk_failed": 1,
    "percent": 26
  },
  "updated_at": "2026-04-11T12:36:20Z"
}
```

Notes:
- `progress.progress_percentage` is the stored canonical backend progress.
- `progress.percent` is the status-oriented percent projection used by some clients.
- Adapters may map this again for UX, for example upload `0-50` then processing `50-100`.

## 4.7 Get Partial Transcript Snapshot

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
- no newer assembled revision exists after `since_revision`

Current semantics:
- This endpoint returns the latest assembled snapshot text.
- It is useful for simple clients and manual status refresh.
- It is not the preferred adapter streaming feed anymore.

## 4.8 Get Partial Transcript Delta

`GET /v1/transcriptions/{transcription_id}/partial-delta?since_revision=14`

Response `200`:

```json
{
  "transcription_id": "trn_01J...",
  "status": "partial_available",
  "revision": 15,
  "assembled_until_chunk": 60,
  "delta_text": "...",
  "full_text": "...",
  "updated_at": "2026-04-11T12:36:20Z"
}
```

Response `204`:
- no newer assembled revision exists after `since_revision`

Current semantics:
- This endpoint is the adapter-facing incremental feed.
- `delta_text` is the newly assembled text since the previous revision.
- `full_text` is the full assembled text at that revision.
- Revisions are stored when contiguous assembly advances.
- A revision is deterministic, but not guaranteed to represent exactly one raw ASR chunk. If several gaps close before aggregate recompute completes, one revision can contain multiple newly contiguous chunks.
- Older transcriptions created before partial revision persistence fall back to a synthetic delta based on current `partial_text`.

## 4.9 Get Final Transcript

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
- final text is not ready yet

## 4.10 Cancel Transcription

`POST /v1/transcriptions/{transcription_id}/cancel`

Response `202`:

```json
{
  "transcription_id": "trn_01J...",
  "status": "canceled"
}
```

Current semantics:
- Cancel is accepted for active requests in `uploading|queued|processing|partial_available`.
- Terminal transcription state is persisted first.
- Worker-side guard clauses prevent later processing from mutating a canceled transcription.
- Remaining non-terminal chunk rows are finalized as `canceled` so they do not remain unresolved.

## 4.11 List Transcriptions

> **Status: not implemented.** There is no raw list endpoint; the MiniApp
> surface uses `GET /v1/miniapp/transcriptions` (see §4.14).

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

## 4.12 Get User Profile

> **Status: not implemented.** Identity comes from the platform
> initData exchange (`POST /v1/miniapp/auth/exchange`); there is no
> `/v1/me` endpoint.

`GET /v1/me`

## 4.13 Update Preferences

> **Status: not implemented.** Per-user preferences are not exposed yet.

`PATCH /v1/me/preferences`

## 4.14 MiniApp, Internal, and Metrics Endpoints (implemented)

These are the surfaces the bots and MiniApp actually use (auth = Bearer
session JWT from the initData exchange, except internal/metrics):

| Endpoint | Purpose |
| --- | --- |
| `POST /v1/miniapp/auth/exchange` | initData → JWT (`platform: bale\|telegram`) |
| `POST /v1/miniapp/auth/validate` / `revoke` | session check / logout |
| `GET /v1/miniapp/balance` · `/usage` · `/plans` | billing views |
| `POST /v1/miniapp/purchase/initiate` | Zarinpal / Bale Wallet checkout |
| `GET /v1/miniapp/transactions[/{id}]` · `/{id}/receipt` | history + receipt |
| `GET /v1/miniapp/transcriptions[/{id}]` · `PATCH /{id}` | list/detail/rename |
| `POST /v1/miniapp/transcriptions/{id}/cancel` · `DELETE /{id}` | cancel/delete own job |
| `POST|GET /v1/miniapp/transcriptions/{id}/{summary,tasks,translation,chapters}` | AI features (202 on trigger) |
| `POST /v1/internal/auth/bale-token` · `telegram-token` | bot→API shared-secret minting |
| `GET /metrics` | Prometheus (optional `X-Prometheus-Token`) |
| `GET /health/live` · `/health/ready` | liveness / readiness probes |
| `PUT|GET|DELETE /v1/internal/admin/asr-limits[/{provider}]` | ASR rate-limit admin (`X-Internal-Admin-Token`) |
| `GET /v1/internal/admin/metrics` · `/usage-cost[/aggregate]` · `GET|PUT /fx-rates` | admin observability/pricing |

## 5) Adapter Integration Notes

- `/partial` is the simple snapshot API.
- `/partial-delta` is the current preferred API for bot adapters that stream text incrementally.
- Clients that care about exact continuity across platform message limits should append `delta_text` revision-by-revision and use `full_text` only as a verification surface, not as the primary render body.
- The Bale adapter currently uses:
  - one editable status card,
  - one or more transcript stream messages,
  - continuation messages when text exceeds platform-safe size.
