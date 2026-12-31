# Voice Transcribing Service - Product Requirements

This document is the cleaned and actionable product requirements baseline.
It aligns with `docs/final-spec.md` and `docs/audio_chunking_spec.md`.

## 1) Product Goal

Build a multi-client voice transcription platform that:
- handles long audio reliably (target: up to 3-4 hours),
- streams progressive transcript updates (`raw_partial`) fast,
- produces final raw transcript (`raw_complete`) deterministically,
- supports optional user-triggered AI outputs (summary, tasks, translation) as later phases.

## 2) Scope by Phase

## 2.1 In Scope (Initial)
- Async job-based transcription pipeline.
- Progressive partial transcript delivery.
- Final raw transcript output.
- Multi-client support with staged rollout: Bale first, then Telegram, then Rubika.
- User profile basics (language and formatting preferences).
- History retrieval of completed jobs.
- Configurable retention and deletion policies.
- Usage metering and billing policy hooks (charging deferred).

## 2.2 Deferred (Later)
- Automatic high-cost refinement by default.
- Searchable semantic transcript and Q&A.
- Deep enrichment/research with citations.
- Advanced diarization and overlap speaker analytics.
- Payment execution flows (billing module scaffold exists, charging later).

## 2.3 Communication Model (MVP)
- MVP is client-server pull first.
- Client uploads audio and receives `job_id`.
- Client polls job APIs for status/progress/partial/final outputs.
- No mandatory webhook/push/broadcast infrastructure in MVP.
- Optional push mechanisms may be added later after polling path stability.

---

## 3) Functional Requirements

## 3.1 Ingestion and Job Lifecycle
1. User submits audio from supported client (web, Telegram, Bale, Rubika).
2. System creates a transcription job and returns/links job tracking.
3. Job transitions through defined states (queued, processing, partial, complete, failed, canceled).
4. System supports resume/retry from failed chunk level.
5. Users can query job status and retrieve outputs.

## 3.2 Audio Handling and Chunking
1. System accepts common audio formats decodable by FFmpeg.
2. Chunking must follow `docs/audio_chunking_spec.md` constraints.
3. Chunking strategy must be acoustic and deterministic in MVP.
4. Corrupted audio is detected early with actionable error.
5. Silence-heavy and noisy audio must be handled without hallucinated output.

## 3.3 Transcription Core
1. Chunk transcription runs asynchronously with parallel workers.
2. Output guarantees stable ordering despite out-of-order chunk completion.
3. Pipeline emits `raw_partial` updates as contiguous chunks complete.
4. Pipeline emits `raw_complete` only when completion policy is met.
5. Cheap text normalization is allowed during partial stage:
   - punctuation restoration,
   - whitespace cleanup,
   - basic sentence segmentation.

## 3.4 Progressive Delivery and Client Behavior
1. Client polls API for progress and transcript updates in MVP.
2. Web can use polling by default; SSE is optional and may be enabled later.
3. Bale adapter is implemented first; Telegram and Rubika follow.
4. Message/output length constraints are enforced per platform.
5. User receives clear progress state (`processing`, `% complete`, `done`, `failed`).

## 3.5 User-Triggered AI Features (Post-MVP Path)
1. User can request summary from completed raw transcript.
2. User can request action items/tasks extraction.
3. User can request translation (priority target: English).
4. User can choose short/detailed output style when supported.
5. AI features are separate jobs and do not block raw transcription path.

Default policy:
- Raw pipeline returns `raw_partial` and `raw_complete` only.
- Heavy contextual rewrite/refinement remains user-triggered to control cost and latency.

## 3.6 User Preferences and History
1. Persist per-user preferences:
   - preferred language,
   - output style,
   - optional custom vocabulary (later activation).
2. Users can list and fetch previous transcript jobs.
3. Transcript retrieval supports platform-compatible formatting.

## 3.7 Safety and Abuse Controls
1. Rate limits apply per user and per client channel.
2. Backpressure policy protects the system during overload.
3. Max audio duration and file size are configurable.
4. Retry and failure thresholds are configurable centrally.

---

## 4) Non-Functional Requirements

## 4.1 Performance
- Near-real-time perception for long files through progressive output.
- Target first partial update within 5-15 seconds for typical workload.
- Support long-audio processing with bounded resource usage.

## 4.2 Reliability
- At-least-once processing model with idempotent handlers.
- Durable job state in database.
- Retry with backoff and dead-letter handling.
- No data loss on worker restart.

## 4.3 Scalability
- Horizontal scaling by adding worker instances.
- Throughput controlled by queue concurrency and API rate budget.
- Queue topology remains minimal (workload-based, not micro-step based).

## 4.4 Accuracy and Quality
- Stable chunk ordering and deterministic stitching.
- Audio chunking quality measured by forced-cut ratio and boundary metrics.
- Raw transcript prioritizes fidelity over aggressive rewriting.

## 4.5 Security and Privacy
- Secure webhook verification per platform adapter.
- Controlled data retention windows and delete workflows.
- Sensitive logging policy (no secrets, avoid full transcript dumps in logs).

## 4.6 Observability
- Metrics for queue depth, latency, retries, completion rate, delivery failures.
- Correlated logs by `job_id`, `chunk_id`, and `trace_id`.
- Alerting-ready error classification.

## 4.7 Maintainability
- Modular monolith boundaries with clean interfaces.
- Centralized typed configuration.
- Versioned event payloads and stable output schemas.

---

## 5) Core Business Logic Rules

## 5.1 Job State Rules
1. A job starts as `queued` after ingestion validation.
2. Job becomes `processing` when chunk tasks are dispatched.
3. Job enters `partial_available` when first contiguous chunk range is assembled.
4. Job becomes `raw_complete` when completion policy passes.
5. Job becomes `failed` when failure threshold is exceeded.
6. Job can be `canceled` by user/admin policy.

## 5.2 Completion and Failure Policy
1. Completion requires contiguous assembly from chunk 0 to final chunk.
2. Missing chunks block `raw_complete` unless configured partial completion policy allows otherwise.
3. `max_failed_chunks_pct` determines fail-fast behavior.
4. Retries stop after `max_chunk_retry_count`.

## 5.3 Ordering Policy
1. Chunk results may complete out of order.
2. Only contiguous completed ranges are emitted as progressive text.
3. Aggregator owns ordering and watermark progression.

## 5.4 Delivery Policy
1. External client delivery is asynchronous and retryable.
2. Duplicate updates must be prevented by idempotency key.
3. Adapter-specific formatting and limits are enforced before response/send.
4. Polling endpoints are source of truth for MVP retrieval.

## 5.5 Cost and Usage Policy (Pre-Billing)
1. Every job records usage metrics (audio seconds, chunk count, API calls).
2. Quota checks are pluggable and can run in soft mode before billing launch.
3. Charging is disabled in MVP but metering is required.
4. Billing module interfaces are required now; payment execution is deferred.

## 5.6 Data Lifecycle Policy
1. Raw audio retention is configurable by environment/policy.
2. Chunk artifacts may be deleted earlier than transcript data.
3. User/account delete must cascade according to privacy rules.

---

## 6) Prioritized Feature Set

## 6.1 Must-Have (MVP)
- Long-audio async transcription pipeline.
- Progressive `raw_partial` + final `raw_complete`.
- Bale adapter support first, then Telegram and Rubika.
- Stable ordering and idempotent retries.
- Configurable rate limiting/backpressure.
- History retrieval and basic user preferences.

## 6.2 Should-Have (Next)
- User-triggered summary/tasks/translation.
- Better normalization and configurable quality modes.
- Admin tools for job inspection and requeue.

## 6.3 Could-Have (Later)
- Searchable semantic archive.
- Q&A over transcript.
- Diarization and key-moment extraction.

---

## 7) Explicit Non-Goals for Initial Release

- No queue-per-step micro-pipeline architecture.
- No always-on expensive LLM refinement in raw path.
- No hard dependency on payment gateway before transcription stability.
- No premature multi-service decomposition.

---

## 8) Acceptance Criteria (Product-Level)

1. User can submit long audio and receive progressive partial text.
2. Partial updates are correctly ordered and human-readable.
3. Final raw transcript is retrievable after completion.
4. Failures are visible, retryable, and do not corrupt job state.
5. Client adapters handle platform formatting constraints gracefully.
6. Core NFR metrics are measurable in production logs/metrics.
7. Config changes for limits/retries/retention do not require code changes.

This document is the functional and non-functional baseline for implementation.
