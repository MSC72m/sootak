# Sootak Implementation Phases

This document names and scopes implementation phases for agent execution.

## Phase 0 - Foundation Contracts

- Lock docs alignment (`final-spec`, product requirements, chunking spec).
- Finalize API contracts, internal schemas, data model, DB schema, S3 contract.

## Phase 1 - Core Platform

- Project skeleton with module boundaries.
- Central config and environment loading.
- Postgres migrations and repository layer.
- RabbitMQ + Taskiq queue wiring.
- MinIO/S3 storage adapter.

## Phase 2 - Transcription Pipeline MVP

- `POST /v1/jobs` ingestion endpoint.
- `q.job.prepare` worker with chunking integration.
- `q.chunk.transcribe` worker with ASR integration.
- Inline aggregation watermark updates.
- Polling endpoints for status/partial/result.

Phase 2 status in this repository:

- Functionally complete with equivalent route naming under `/v1/transcriptions` and queue names `q.transcription.prepare` / `q.transcription.chunk`.
- Includes responsive direct-upload ingestion (`initiated -> uploading -> uploaded`) and end-to-end chunked transcription processing.
- Includes direct upload control plane under `/v1/uploads/*` for presigned multipart ingestion.
- Keeps `POST /v1/transcriptions` canonical; completed `upload_id` can be reused there to avoid re-upload.

## Phase 3 - Bale Integration First

- Bale adapter authentication and identity mapping.
- Bale upload-to-job flow.
- Bale polling/status UX and result formatting.

## Phase 4 - Additional Client Adapters

- Telegram adapter.
- Rubika adapter.
- Shared adapter contract hardening.

## Phase 5 - Reliability and Operations Hardening

- Idempotency persistence and replay tests.
- Retry tuning and DLQ handling.
- Metrics, logs, tracing, alert thresholds.
- Retention and lifecycle cleanup jobs.

## Phase 6 - Business and Billing Scaffolding

- Usage metering integration in pipeline.
- Plan/subscription data activation.
- Entitlement checks in request admission.
- Billing usage API endpoints.

## Phase 7 - User-Triggered AI Features

- Feature request endpoints (`summary`, `tasks`, `translation`).
- Feature processing queue and outputs.
- Entitlement gating for premium features.

## Phase 8 - Payment Activation (Deferred)

- Zarinpal payment intent flow.
- Payment callback processing.
- Ledger and reconciliation activation.

## Phase 9 - Optional Aggregation Optimization

- Enable `q.job.aggregate` only if inline aggregation bottlenecks.
- Move heavier stitching/context cleanup into optional worker.
- Keep API contracts unchanged.
