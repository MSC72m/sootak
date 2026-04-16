# Investigation Notes

## 2026-04-15/16 - Large Upload Hang Root Cause and Fast API Response Refactor

- API endpoint already accepts `multipart/form-data` via FastAPI `UploadFile` in `src/sootak/app/api/routers/transcriptions.py`.
- Primary latency bottleneck was synchronous S3 upload in request lifecycle.
- Ingestion was refactored to return quickly and run upload in FastAPI background task:
  - request persists upload stream to temp file (async chunked write)
  - DB row is created immediately
  - API returns `202` quickly with poll URLs
  - background task uploads temp file to S3, updates status, and enqueues prepare message
- Storage config moved to settings-driven values in `src/sootak/common/config.py` and consumed in `src/sootak/platform/storage/s3.py`.

State model after refactor:
- `uploading`: ingestion accepted and background upload in progress
- `queued`: upload complete and prepare message published
- `processing`/`partial_available`/`completed`: existing worker pipeline
- `failed`: upload or downstream failure (with `job.upload.failed.v1` event for upload errors)

Conclusion:
- The hang was not due to missing multipart support in API schema.
- Main issue was synchronous upload during request handling.
- Current flow is asynchronous for responsiveness while preserving explicit failure states.

## Deferred QoL Item (not required now)

- Optional future enhancement: presigned multipart upload workflow (client-direct S3) for ultra-large files and better UX on unstable networks.
