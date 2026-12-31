# Sootak Final System Spec (Implementation-Ready)

## 1) Scope and Product Direction

This document defines the initial production architecture and delivery plan for Sootak.

Primary goal:
- Build a modular, scalable, and simple voice transcription platform with near-real-time progressive results using a pull-first client model.

In-scope (initial):
- Long-audio ingestion and chunked transcription pipeline.
- Progressive transcript delivery (`raw_partial`) and finalized raw transcript (`raw_complete`).
- Multi-client support with staged adapter rollout (Bale first).
- Queue-based async processing with resilient retries and idempotency.

Explicitly out-of-scope (initial, but designed for later):
- Full automatic high-cost AI refinement pipeline by default.
- Searchable transcripts, semantic retrieval, advanced analytics.
- Full payment execution; billing module scaffolding only.

Guiding constraints:
- KISS first; no microservice split.
- No stage-per-step queue explosion.
- Scale with worker count and async concurrency, not architecture complexity.

---

## 2) Architecture Style (Final Decision)

### 2.1 Chosen style

Use a **Modular Monolith** with a **Layered + Event-Driven Hybrid**:

- **Layered core** for maintainability and clear ownership:
  - API/Adapters layer
  - Application services layer
  - Domain layer
  - Infrastructure layer
- **Event-driven async workflows** for long-running processing:
  - RabbitMQ + Taskiq jobs and domain events.

This means:
- Synchronous commands for request/response APIs.
- Asynchronous command handling for heavy tasks.
- Domain events to coordinate independent modules (notification, aggregation, metrics) without tight coupling.

### 2.2 Why this combination

Pros:
- Clear code organization and testability.
- Natural fit for long-running jobs and progressive updates.
- Keeps single deployable codebase and low ops complexity.

Cons accepted:
- In-process module boundaries are social/discipline boundaries (not hard runtime isolation).
- Requires strict conventions to avoid cross-module shortcut coupling.

---

## 3) System Context and Components

Core runtime components:
- `api` service (FastAPI): ingestion, status APIs, client auth integration points, streaming endpoints.
- `worker-orchestrator`: job preparation, chunk plan dispatch, completion coordination.
- `worker-transcription`: chunk processing and raw transcript segment generation.
- `worker-aggregation` (optional optimization): ordered merge and final raw completion when inline aggregation becomes a bottleneck.

Infrastructure:
- Postgres: source of truth for jobs/chunks/status/events/user linkage.
- RabbitMQ: async commands/events transport.
- MinIO/S3: raw audio, chunk artifacts, optional result blobs.

External systems:
- Whisper API or selected ASR provider.
- Messaging APIs (Telegram/Bale/Rubika).
- Future: payment gateway (likely Zarinpal first).

MVP interaction model:
- Client uploads audio and receives `job_id`.
- Client polls backend APIs for progress, partial transcript, and final result.
- No webhook/push notifier infrastructure is required in MVP.

---

## 4) Module Boundaries

Proposed structure:

```text
src/sootak/
  app/
    api/
    bootstrap/
  modules/
    transcription/
      domain/
      application/
      infrastructure/
    audio_chunking/
      ... (from docs/audio_chunking_spec.md)
    clients/
      web/
      telegram/
      bale/
      rubika/
    notifications/
    users/
    billing/          # scaffold now, activate later
  platform/
    db/
    queue/
    storage/
    asr/
    observability/
  common/
    config.py
    ids.py
    errors.py
    contracts.py
```

Rules:
- Modules communicate via application services and domain events, not direct DB-table poking.
- `billing` module exists now as interfaces and hooks only.
- `audio_chunking` remains swappable and aligned to `docs/audio_chunking_spec.md`.

---

## 5) Processing Model and Transcript States

## 5.1 Final transcript state model

Transcription states (agreed):
- `raw_partial`: progressive ordered transcript emitted while chunks finish.
- `raw_complete`: full raw transcript when all required chunks are done.

Post-processing states (user-triggered):
- `refined_requested`
- `refined_in_progress`
- `refined_complete`
- `translation_complete` (optional target language variants)
- `summary_complete`

Decision:
- Advanced outputs are not default pipeline output.
- User explicitly triggers higher-cost transformations.

## 5.2 Cheap refinement during partial phase

Allowed in partial path (must stay cheap):
- punctuation normalization,
- whitespace cleanup,
- simple sentence-boundary smoothing,
- deterministic casing rules.

Not allowed in partial path:
- expensive LLM rewrite,
- heavy context reinterpretation,
- long-chain augmentation.

Rationale:
- preserve low latency and predictable cost.

---

## 6) Queue Topology and Responsibilities

Minimal queues by workload type (MVP required):

1. `q.job.prepare` (file-level)
- Validate request and quotas.
- Persist job and input artifact reference.
- Run chunk planner integration.
- Enqueue chunk tasks in batches.

2. `q.chunk.transcribe` (chunk/batch-level, high volume)
- Fetch chunk artifact.
- Perform transcription call.
- Apply cheap deterministic cleanup.
- Persist segment and update job progress.

Optional queue (enable only when needed):

3. `q.job.aggregate` (file-level, low volume)
- Maintain ordered segment assembly.
- Produce `raw_partial` snapshots as watermark advances.
- Mark `raw_complete` when finished under policy.

4. `q.dlq.*` (dead-letter)
- Capture poison tasks with reason metadata.

Do not create queues for every tiny step.

MVP default aggregation mode:
- Keep aggregation watermark update inline after each chunk write.
- Add `q.job.aggregate` only if lock contention or CPU-heavy stitching degrades throughput.

---

## 7) Internal Event/Task Contract (Core)

Internal events/tasks (versioned):
- `job.created.v1`
- `job.chunked.v1`
- `chunk.transcription.completed.v1`
- `chunk.transcription.failed.v1`
- `job.partial.updated.v1`
- `job.raw.completed.v1`
- `job.failed.v1`
- `postprocess.requested.v1`
- `postprocess.completed.v1`

Event envelope fields:
- `event_id`, `event_type`, `event_version`, `occurred_at`
- `job_id`, optional `chunk_id`
- `idempotency_key`
- `trace_id` / `correlation_id`
- payload

Schema must be backward-compatible per version.

Note:
- These events are internal coordination contracts for workers and API read models.
- MVP does not require outbound webhook/push event delivery.

---

## 8) Ordering, Idempotency, and Reliability

Mandatory policies:
- At-least-once processing assumed for all queues.
- Every task handler idempotent by `idempotency_key`.
- Per-job chunk ordering via sequence index + aggregation watermark.
- Outbound client notifications deduped and replay-safe.

Chunk completion ordering approach:
- Persist each chunk result with `chunk_index`.
- Aggregator computes contiguous completed window.
- Emit partial update only for newly contiguous range.

Failure policy knobs (configurable):
- `max_failed_chunks_pct`
- `max_chunk_retry_count`
- `aggregation_wait_timeout_sec`

If threshold exceeded:
- mark job `failed_partial` or `failed` depending on policy.

---

## 9) Progressive Delivery to Clients (Pull-First MVP)

Client flow:
1. Upload audio -> receive `job_id`.
2. Poll job status/progress endpoint.
3. Poll partial transcript endpoint while processing.
4. Fetch final transcript endpoint when completed.

Web:
- Polling is required in MVP.
- SSE is optional and may be enabled after polling endpoints are stable.

Messaging clients:
- Bale adapter is implemented first.
- Telegram and Rubika follow after Bale.
- Delivery is request/response or polling driven; no mandatory broadcast notifier.

Per-platform limits handled inside adapters:
- max text length,
- max update frequency,
- platform API retry semantics.

---

## 10) Data Model (Initial)

Core tables (initial):
- `users`
- `client_accounts` (platform identity mapping)
- `jobs`
- `job_chunks`
- `job_outputs`
- `job_events` (internal processing events/audit)

Optional later tables:
- `outbox_events`
- `delivery_attempts`

Key job fields:
- `job_id`, `user_id`, `source_channel`, `status`, `priority`
- `audio_object_key`, `duration_sec`
- `partial_text`, `raw_complete_text`
- `chunk_total`, `chunk_done`, `chunk_failed`
- timestamps

Key chunk fields:
- `chunk_id`, `job_id`, `chunk_index`
- `start_sec`, `end_sec`, `status`
- `transcript_raw`, `confidence` (if available)
- retry metadata

Billing placeholders now:
- `usage_counters` (seconds processed, requests count)
- `billing_holds` optional placeholder

---

## 11) Configuration and Policy Surface

Centralized typed config (`common/config.py`) with env-backed settings:

- Queue and worker:
  - concurrency per queue
  - retry/backoff
  - prefetch and QoS
- Transcription:
  - ASR provider and timeouts
  - max in-flight ASR requests
  - chunk batch size
- Reliability:
  - idempotency TTL
  - failure thresholds
- Delivery:
  - notifier rate limits per platform
  - partial update interval throttle
- Data lifecycle:
  - raw/chunk/transcript retention TTL
  - deletion mode and schedule

All policy knobs must be configurable without code changes.

---

## 12) Security, Auth, and Privacy

Identity model:
- Users authenticate through client channels (web auth or messenger identity proof).
- Backend issues/validates internal user linkage and permissions.

Security requirements:
- Signed request verification for each client platform integration path used.
- Strict object storage key scoping by job/user.
- PII-safe logs (no raw secrets or full sensitive transcript dumps).

Privacy requirements:
- Configurable retention and auto-delete jobs.
- User-initiated delete flow for transcript and artifacts.

---

## 13) Observability and SLOs

Metrics required from day one:
- queue depth by queue,
- chunk processing latency p50/p95,
- time-to-first-partial token/segment,
- job completion latency p50/p95,
- partial update freshness,
- retry rate and DLQ rate,
- forced-cut ratio from chunking spec,
- platform integration error rate.

Structured logging fields:
- `job_id`, `chunk_id`, `event_type`, `worker`, `trace_id`.

Initial SLO targets:
- first partial visible in <= 15s for typical long audio workloads.
- successful raw completion rate >= 99% (excluding external API outages).

---

## 14) Audio Chunking Integration Contract

`modules/audio_chunking` must implement `docs/audio_chunking_spec.md`.

Hard requirements:
- deterministic planning,
- `min/target/max` enforcement,
- manifest output stability,
- force-cut metrics logging.

Integration outputs consumed by transcription module:
- chunk artifact references,
- chunk boundary metadata,
- manifest version.

Do not couple chunking internals to messaging adapters.

---

## 15) Billing Architecture (Deferred Execution)

Billing implementation is deferred, but architecture hooks are mandatory now.

Create interfaces:
- `BillingPolicyPort` (allow/reject request by quota/policy)
- `UsageMeterPort` (record seconds and feature usage)
- `PaymentGatewayPort` (future adapter)

Future provider plan:
- Zarinpal first adapter.
- Keep provider interchangeable behind `PaymentGatewayPort`.

No charge flow in initial phases; usage metering enabled.

MVP requirement:
- Billing is not executed, but usage accounting fields and policy hook call sites must exist from day one.

---

## 16) Anti-Patterns to Avoid

- Queue per pipeline micro-step.
- Non-idempotent task handlers.
- Introducing webhook/push subsystems before polling model is stable.
- Embedding platform-specific logic in transcription domain.
- Running expensive AI refinement in default partial path.
- Ignoring retention/deletion until late phase.

---

## 17) Delivery Phases (Final Order)

### Phase A - Foundation
- Project skeleton, modular boundaries, typed config.
- Postgres + RabbitMQ + MinIO wiring.
- Taskiq setup, retry policy, DLQ setup.
- Base observability and trace/correlation IDs.

### Phase B - Transcription MVP
- Ingest API and job lifecycle.
- Audio chunking integration (MVP path from spec).
- Chunk transcription workers.
- Inline aggregation watermark for `raw_partial` and `raw_complete`.
- Polling endpoints for progressive retrieval.

### Phase D - Client Adapters (moved before C)
- Bale adapter first.
- Telegram adapter second.
- Rubika adapter third.
- Poll-first client integration behavior.

### Phase C - Billing Scaffolding
- Usage metering in pipeline.
- Billing policy hooks (allow/reject) without charging.
- Billing module interfaces and persistence model.

### Phase E - Advanced Features
- User-triggered refinement/translation/summary.
- Optional searchable transcript and semantic features.
- Payment execution with Zarinpal adapter.

---

## 18) Definition of Done (Initial Production Baseline)

System is implementation-ready and acceptable when:
- Modular monolith codebase with enforced boundaries is in place.
- Queue-based async pipeline works end-to-end for long files.
- `raw_partial` updates stream progressively and in correct order.
- `raw_complete` is produced deterministically.
- Retries, idempotency, and DLQ behavior are verified.
- Bale-first adapter path works with pull/polling model.
- Audio chunking module complies with `docs/audio_chunking_spec.md`.
- Usage metering hooks exist for future billing.
- Core metrics and logs provide operational visibility.

---

## 19) Immediate Build Checklist

1. Create module skeleton and dependency direction rules.
2. Implement typed config and policy defaults.
3. Define DB schema for jobs/chunks/outputs/events/delivery attempts.
4. Wire RabbitMQ + Taskiq queues and worker entrypoints.
5. Implement ingest -> prepare job flow.
6. Implement audio chunking integration (MVP path).
7. Implement chunk transcription task with idempotency.
8. Implement aggregation watermark logic for ordered partials.
9. Implement polling endpoints for status, partial, and final retrieval.
10. Implement Bale adapter first and verify end-to-end flow.
11. Add Telegram and Rubika adapters.
12. Add usage metering hooks and billing interfaces.
13. Add integration tests for long-audio job lifecycle.

This checklist is the execution baseline for implementation start.
