# Phase 2 Plan - Transcription Pipeline MVP

This plan follows `docs/implementation-phases.md` and `docs/final-spec.md` for Phase 2.

## Scope

Implement only Phase 2 foundations in small increments:

1. `POST /v1/transcriptions` ingestion endpoint.
2. Prepare queue message contract and enqueue path.
3. `q.transcription.prepare` worker baseline behavior.
4. Polling endpoints for status, partial, and final result.
5. `q.transcription.chunk` baseline contract and worker scaffold.

Current implementation note:

- Ingestion uses direct-to-S3 multipart upload sessions with explicit `initiated -> uploading -> uploaded` upload lifecycle.
- Prepare queue publish is triggered only by canonical `POST /v1/transcriptions` with completed `upload_id`.
- This keeps API responsive for large files while preserving deterministic keying and event tracking.

Out of scope for this pass:

- Full ASR integration.
- Full chunk planner/export implementation.
- Client adapters (Bale/Telegram/Rubika).
- AI feature execution.

## Step Breakdown

## Step 1 - Ingestion contract and persistence

Problem:
- Need deterministic `POST /v1/transcriptions` with idempotency and upload-session reuse.

Tasks:
- Validate completed `upload_id` input.
- Persist transcription row with `queued` status from upload-session object key.
- Return 202 response with canonical poll URLs.

Acceptance:
- Endpoint returns API shape from `docs/api-contracts-v1.md`.

Status: completed (updated for upload-first canonical ingestion)

Update:

- Phase 2 ingestion now uses direct-to-S3 multipart upload sessions via `/v1/uploads/*`.
- `POST /v1/transcriptions` is canonical and now accepts completed `upload_id` to create/continue processing.

## Step 2 - Prepare queue contract and publisher

Problem:
- Need stable internal `transcription.prepare.v1` payload and queue handoff.

Tasks:
- Define typed envelope and payload model.
- Publish to `q.transcription.prepare`.
- Use deterministic idempotency key.

Acceptance:
- Message structure matches `docs/internal-schemas-v1.md`.

Status: completed

## Step 3 - Prepare worker baseline

Problem:
- Need a minimal worker behavior to move jobs from `queued` to `processing` and record events.

Tasks:
- Add Taskiq worker entrypoint.
- Consume `transcription.prepare.v1` payload.
- Mark transcription status `processing`.
- Persist event log entry for observability.

Acceptance:
- Jobs transition to `processing` when prepare task runs.

Status: completed (integrated with PyAV chunk planning/export via async wrapper)

## Step 4 - Polling endpoints baseline

Problem:
- Need stable polling contract before chunk/ASR depth.

Tasks:
- Implement status endpoint with progress fields.
- Implement partial endpoint with `since_revision` and `204` behavior.
- Implement result endpoint with `409` when not ready.

Acceptance:
- Endpoints match `docs/api-contracts-v1.md` behavior.

Status: completed

## Step 5 - Chunk worker scaffold

Problem:
- Need early worker boundary for later chunking/ASR integration.

Tasks:
- Define `transcription.chunk.v1` message model.
- Add `q.transcription.chunk` task handler scaffold.
- Persist placeholder chunk progress updates safely.

Acceptance:
- Typed contract and runnable scaffold exist without implementing full ASR path.

Status: completed (scaffold with safe progress/partial aggregation updates)

## Step 6 - Replace mock chunking with real chunking integration

Problem:
- Prepare worker must use `modules/audio_chunking` spec path rather than generated mock chunk ranges.

Tasks:
- Implement `modules/audio_chunking` service using PyAV analysis + planner + export.
- Wrap heavy chunking operations in `asyncio.to_thread` for worker safety.
- Persist chunk rows based on chunking output and upload chunk artifacts/manifest/analysis logs.

Acceptance:
- `q.transcription.prepare` creates chunk records from real audio boundaries and dispatches chunk tasks.

Status: completed (PyAV service integrated in prepare worker)

## Step 7 - Standards hardening for async workers

Problem:
- Initial scaffold had reliability/perf gaps versus async worker standards and queue idempotency rules.

Tasks:
- Use OpenAI async client for ASR in chunk worker path.
- Move queue publishing to broker-backed publisher (not worker function calls).
- Add internal-message idempotency claim/complete/release flow for at-least-once semantics.
- Use async file operations (`aiofiles`) in storage and ASR upload paths.

Acceptance:
- Worker paths satisfy non-blocking async standards and idempotent message processing requirements.

Status: completed
