# Sootak Implementation Status Report

Date: 2026-04-15

## 2026-04-17 Design Update

- Canonical ingestion design is now upload-control-plane first:
  1. `POST /v1/uploads/initiate`
  2. `POST /v1/uploads/{upload_id}/parts/sign`
  3. client uploads parts to S3
  4. `POST /v1/uploads/{upload_id}/complete`
  5. `POST /v1/transcriptions` with completed `upload_id`
- `POST /v1/transcriptions` no longer accepts direct file uploads.
- Reuse requirement is explicit: once uploaded and completed, the same `upload_id` can be reused to avoid re-uploading in repeated tests.

## Partial vs Result Endpoints

- `GET /v1/transcriptions/{id}/partial`
  - Purpose: progressive transcript snapshot while processing.
  - Contract: returns `204` when no newer revision; returns `200` with latest `revision`, `assembled_until_chunk`, and partial `text` when progress has advanced.
  - Behavior observed in long-run test: returned many `204` responses early, then `200` with increasing `revision` and text length as chunks completed.

- `GET /v1/transcriptions/{id}/result`
  - Purpose: final transcript only.
  - Contract: returns `409` until job is finished; returns `200` with `raw_complete` text once status is `completed`.
  - Behavior observed in long-run test: returned `200` with complete transcript at completion.

Key distinction:
- `partial` is for incremental UI updates and can be polled frequently.
- `result` is terminal and should be polled less often (or after status indicates completion).


## Deep E2E Investigation (3-4 minute audio)

Test file:
- `tests/fixtures/harvard_4min.wav` (~40 MB)

Final successful run:
- transcription id: `trn_96464747e1124d149beb8d7d02`
- final status: `completed`
- chunks: 10/10 done, 0 failed
- result endpoint: `200`, full transcript present
- partial endpoint: progressive revisions observed (`revision` advanced from 1 up to 9)

Pipeline verification by logs/DB:
- API accepted job (`202`).
- prepare worker executed and produced chunk tasks.
- chunk workers executed ASR calls successfully (`HTTP 200` from ASR provider).
- DB contains expected events and chunk statuses:
  - `job.created.v1` x1
  - `job.processing.started.v1` x1
  - `chunk.transcription.received.v1` x10

## Issues Found and Fixed During Investigation

### 1) Large upload path bottleneck and failures

Observed (historical):
- long upload via old direct file path in `POST /v1/transcriptions` took a long time and failed intermittently.

Current design:
- upload data-plane is now strictly direct-to-S3 multipart via `/v1/uploads/*`.
- `POST /v1/transcriptions` accepts completed `upload_id` and does not upload bytes.

Current known environment issue:
- intermittent provider/network SSL EOF can still happen on presigned-part PUT in this environment.
- integration test includes bounded retries and upload-id caching to reduce repeated upload attempts.

### 2) Bucket permission mismatch

Observed:
- some buckets were listable but not writable (`AccessDenied` on `PutObject`).

Fixes/actions:
- switched to writable bucket (`sootak-audio`) in `.env` for successful E2E.
- improved `scripts/bootstrap_bucket.py` to target configured bucket and provide clear permission diagnostics.

## Phase Alignment (Against docs/implementation-phases.md and docs/final-spec.md)

Current phase assessment:
- Core implementation sits in **Phase 2 (Transcription Pipeline MVP)** and is operational for web ingestion + queue workers + progressive/final polling.

Implemented (high confidence):
- Ingestion endpoint and persistence.
- Queue contracts and dispatch for prepare/chunk.
- Prepare worker with chunking integration.
- Chunk worker with ASR integration.
- Partial/final polling endpoints and revision semantics.
- Idempotency claims for internal message processing.

Partially implemented / missing vs broader spec:
- Phase 3 client adapters (Bale first): not implemented.
- Phase 4 additional adapters (Telegram/Rubika): not implemented.
- Phase 5 reliability hardening extras:
  - explicit DLQ strategy/automation: not complete.
  - rich metrics/tracing/alerts baseline: limited.
- Phase 6 billing scaffolding hooks and metering: largely missing.
- Phase 7+ advanced AI feature pipeline: missing.

Notable architecture gap to monitor:
- Long upload request remains synchronous from client to API and then to object storage in request lifecycle; adequate for now but could be improved with direct-to-S3 flow later.

## Quality-of-Life and Operational Considerations

- Add request logging around upload start/end and byte counts for easier incident diagnosis.
- Add storage operation metrics (upload latency, timeout count, retry count).
- Add explicit API error mapping for storage failures (return structured 5xx/4xx instead of raw tracebacks).
- Add integration test for large files (>=40 MB) in CI environment with S3-compatible backend.
- Add polling guidance in API docs (recommended intervals for `status`, `partial`, `result`).

## What Should Be Done Next

1. Reliability hardening pass (Phase 5 subset):
   - DLQ handling and retry observability.
   - standardized error contracts for upload/ASR failures.

2. Adapter roadmap execution (Phase 3 first):
   - implement Bale adapter flow using existing transcription core.

3. Billing scaffolding hooks (Phase 6 subset):
   - add usage metering interfaces and call sites in pipeline.

4. Optional upload-path optimization:
   - keep current behavior; consider direct-to-S3 presigned flow only if needed for very large uploads or weaker networks.
