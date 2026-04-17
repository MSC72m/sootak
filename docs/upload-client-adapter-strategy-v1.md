# Upload Client and Adapter Strategy v1

## Goal

Keep API responsive and scalable by using direct client-to-S3 multipart uploads while preserving backend state tracking and deterministic pipeline behavior.

## Canonical Flow (Web and First-Party Clients)

1. Client calls `POST /v1/uploads/initiate`.
2. Backend creates upload session (`initiated`) and returns multipart upload metadata.
3. Client asks for signed part URLs via `POST /v1/uploads/{upload_id}/parts/sign`.
4. Client uploads each part directly to S3.
5. Client reports uploaded part count via `POST /v1/uploads/{upload_id}/progress`.
6. Client calls `POST /v1/uploads/{upload_id}/complete` with ETags.
7. Backend finalizes multipart upload and marks upload `uploaded`.
8. Client starts transcription with `POST /v1/transcriptions` and the completed `upload_id`.
9. Backend creates/returns transcription and publishes `transcription.prepare.v1`.

## Adapter Flow (Bale/Telegram/Rubika)

Adapter services may not support presigned browser uploads directly. Adapter strategy:

1. Adapter receives media reference from provider.
2. Adapter creates upload session via `/v1/uploads/initiate`.
3. Adapter downloads provider media server-side.
4. Adapter uploads to S3 using signed parts.
5. Adapter completes upload via `/v1/uploads/{upload_id}/complete`.
6. Adapter starts canonical transcription via `POST /v1/transcriptions` with `upload_id`.

This keeps the same state model and queue pipeline for all channels.

## State and Progress Semantics

Single `progress_percentage` plus explicit `status`:

- `uploading`: `0..30`
- `queued`: `30`
- `processing`: `30..95`
- `partial_available`: `95..99`
- `completed|failed|canceled`: `100`

Rationale:
- one stable client field
- no schema churn when steps evolve
- status keeps semantics explicit

Progress reporting contract:
- Clients/adapters should call `/progress` after each successful part upload.
- Backend maps uploaded part count to `progress_percentage` while status is `uploading`.

## Failure Rules

- Upload complete failure sets upload session to `failed`.
- Processing failures follow existing chunk worker error transitions.
- Idempotency protects initiate/complete replay.

## Why This Is Phase-2 Compatible

- Preserves existing `transcription.prepare` and `transcription.chunk` contracts.
- Keeps polling endpoints stable.
- Moves data-plane upload off API request path.
