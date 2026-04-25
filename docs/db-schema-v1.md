# Sootak DB Schema v1 (Postgres)

This document describes the current schema shape for transcription, upload, adapter-facing partial delivery, and billing scaffolding.

It is intentionally product-oriented, but the table descriptions below match the current implementation more closely than the original Phase 3 design draft.

## 1) Conventions

- IDs are text (`usr_...`, `upl_...`, `trn_...`, `chk_...`, `rev_...`)
- Timestamps are `timestamptz` in UTC
- Enum-like statuses are stored as validated SQLAlchemy string enums
- JSON fields use `json` or `jsonb` depending on table

## 2) Tables

## 2.1 `users`

- `id` pk
- `preferred_language` nullable
- `output_style` nullable
- `is_active` bool default true
- `created_at`
- `updated_at`

Indexes:
- `(created_at desc)`

## 2.2 `client_accounts`

Design intent table for provider identity linking.

Current runtime note:
- this table may be documented for the wider product model even if a given adapter path does not actively use it yet

## 2.3 `transcriptions`

- `id` pk
- `user_id` fk -> `users(id)`
- `source_channel`
- `status`
- `audio_object_key`
- `progress_percentage` int default `0`
- `chunk_total` int default `0`
- `chunk_done` int default `0`
- `chunk_failed` int default `0`
- `assembled_until_chunk` int default `-1`
- `partial_revision` int default `0`
- `partial_text` text default `''`
- `raw_complete_text` text nullable
- `created_at`
- `updated_at`
- `started_at` nullable
- `completed_at` nullable
- `canceled_at` nullable

Constraints:
- `status in ('uploading','queued','processing','partial_available','completed','failed','canceled')`

Indexes:
- `(user_id, created_at)`
- `(status, created_at)`
- `(updated_at)`

Current behavior:
- This is the aggregate root for the transcription lifecycle.
- `partial_text` is the latest contiguous assembled text snapshot.
- `partial_revision` increments when contiguous assembly advances.
- Parent progress fields are recomputed under lock from child chunk rows rather than naively incremented, to avoid lost updates under parallel chunk completion.

## 2.4 `transcription_chunks`

- `id` pk
- `transcription_id` fk -> `transcriptions(id)`
- `chunk_index` int
- `status`
- `start_sec` numeric
- `end_sec` numeric
- `chunk_object_key` text
- `transcript_raw` text nullable
- `processing_started_at` nullable
- `created_at`
- `updated_at`

Constraints:
- unique `(transcription_id, chunk_index)`
- `status in ('pending','processing','done','failed','canceled')`

Indexes:
- `(transcription_id, chunk_index)`
- `(transcription_id, status)`

Current behavior:
- `processing_started_at` is the authoritative marker that a chunk left the pure queued state.
- This field is used by orphan recovery to distinguish normal backlog from claimed-but-stuck work.
- On transcription cancel, remaining non-terminal chunk rows are finalized as `canceled`.

## 2.5 `transcription_partial_revisions`

- `id` pk
- `transcription_id` fk -> `transcriptions(id)`
- `revision` int
- `assembled_until_chunk` int
- `delta_text` text
- `full_text` text
- `created_at`

Constraints:
- unique `(transcription_id, revision)`

Indexes:
- `(transcription_id, revision)`

Current behavior:
- A row is inserted each time contiguous assembly advances.
- `delta_text` stores newly assembled text since the previous revision.
- `full_text` stores the assembled snapshot at that revision.
- This table exists to support deterministic adapter-side streaming and no-loss continuation across message boundaries.
- A revision can represent more than one chunk if several newly contiguous chunks become available in the same aggregate recompute pass.

## 2.6 `upload_sessions`

- `id` pk
- `transcription_id` nullable fk -> `transcriptions(id)`
- `user_id` fk -> `users(id)`
- `source_channel`
- `object_key`
- `bucket_name`
- `content_type`
- `expected_size_bytes`
- `multipart_upload_id`
- `total_parts`
- `uploaded_parts` int default `0`
- `uploaded_bytes` int default `0`
- `progress_percentage` int default `0`
- `status`
- `error_message` nullable
- `created_at`
- `updated_at`

Constraints:
- `status in ('initiated','uploading','uploaded','failed','aborted','expired')`

Indexes:
- `(status, created_at)`
- `(transcription_id)`

Current behavior:
- Upload sessions are created independently from transcription rows.
- `transcription_id` is attached when `POST /v1/transcriptions` is called with a completed `upload_id`.
- Upload progress is tracked separately and projected into transcription UX state by adapters.

## 2.7 `outputs`

Design intent table for derived outputs:
- `raw_partial`
- `raw_complete`
- `summary`
- `tasks`
- `translation`

Current runtime note:
- final transcript persistence relies primarily on fields in `transcriptions`
- higher-level output revisions remain available as the product expands

## 2.8 `ai_runs`

Scaffolding for summary/tasks/translation style follow-up runs.

## 2.9 `transcription_events`

- `id` pk
- `transcription_id` fk -> `transcriptions(id)`
- `event_type`
- `event_version`
- `payload`
- `trace_id`
- `created_at`

Indexes:
- `(transcription_id, created_at)`
- `(event_type, created_at)`

Use:
- append-only audit/event trail for lifecycle events

## 2.10 `idempotency_records`

- `id` pk
- `scope`
- `scope_key`
- `result_ref` nullable
- `created_at`

Constraints:
- unique `(scope, scope_key)`

Current behavior:
- used for external create idempotency and internal worker claim patterns
- orphan recovery joins worker/chunk state against these claims instead of assuming every old `pending` row is broken

## 2.11 `usage_counters`

Billing-adjacent scaffolding for future usage accounting.

Important current note:
- current recovery and cancellation behavior is designed to preserve future billing correctness
- terminal transcriptions are not mutated by orphan recovery
- recovered-orphan chunks are explicitly identifiable as started-but-not-successfully-finished work

## 2.12 `plans`

Plan catalog scaffolding.

## 2.13 `subscriptions`

Subscription scaffolding.

## 2.14 `wallet_ledger_entries`

Ledger scaffolding for future billing integration.

## 2.15 `asr_provider_limits`

- `provider` pk
- `requests_per_minute`
- `tokens_per_minute`
- `burst_requests`
- `is_enabled`
- `created_at`
- `updated_at`

Use:
- provider-level limiter configuration persisted in DB

## 2.16 `operational_metrics`

- `metric_name` pk component
- `bucket_start` pk component
- `tags_hash` pk component
- `tags`
- `sample_count`
- `sum_value`
- `min_value`
- `max_value`
- `updated_at`

Indexes:
- `(metric_name, bucket_start)`

Use:
- minute-bucketed operational metrics such as:
  - queue lag
  - time-to-first-text
  - partial fetch latency
  - cancel latency
  - delivery error rate
  - orphan recovery counts

## 3) Aggregate and Assembly Semantics

Current transcription assembly rules:
- chunk workers may run in parallel
- chunk text becomes user-visible only when it is contiguous from chunk `0`
- aggregate recompute under lock derives:
  - `chunk_done`
  - `chunk_failed`
  - `assembled_until_chunk`
  - `partial_text`
  - `partial_revision`
  - terminal transitions

This design preserves final ordering even when chunk completion is out of order.

## 4) Recovery Semantics

Orphan recovery is intentionally conservative:
- only non-terminal transcriptions are considered
- only chunks still `pending` or stuck after claim are candidates
- `processing_started_at` and idempotency claim age are both used
- recovery invalidates relevant caches and emits dedicated logs/metrics

This avoids turning normal backlog or canceled work into fake failures.
