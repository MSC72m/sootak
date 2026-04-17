# Sootak Agent Engineering Playbook

This file defines mandatory engineering behavior for human and AI contributors.
It is optimized for this repository's product and architecture direction.

## 0) Purpose and Direction

- Build a modular, scalable, and simple voice transcription backend.
- Prioritize deterministic `raw_partial` and `raw_complete` delivery.
- Keep MVP pull-first (polling as source of truth).
- Prefer asyncio + Taskiq + RabbitMQ for async workloads.
- Follow KISS: choose the simplest design that meets current requirements.
- Follow spec-driven development: implementation must trace back to approved specs.

## 0.1 Human-in-the-Loop Operating Rule

- Human is always in the driver seat.
- If requirements are uncertain, conflicting, or materially ambiguous, ask before implementing.
- Never "decide silently" on behaviors that can change product/API/contracts.
- Offer a recommended default when asking, but wait for explicit human direction on ambiguous decisions.

## 1) Core Principles (Global)

### MUST

- Keep code simple, explicit, and maintainable.
- Preserve modular monolith boundaries (no premature service split).
- Keep domain logic out of adapters/controllers.
- Use idempotent handlers for all at-least-once async processing.
- Use centralized typed configuration in `common/config.py`.
- Optimize for correctness and observability before optimization tricks.
- Keep async non-blocking by default (`asyncio` first mindset).
- Treat specs as source of truth; code, tests, and PRs must map to them.
- Keep upload and transcription APIs decoupled:
  - `/v1/uploads/*` handles direct-upload orchestration only.
  - `POST /v1/transcriptions` remains canonical for creating/transferring work to transcription pipeline.
  - Upload session reuse is required for client/test efficiency (no forced re-upload per run).
  - Do not reintroduce direct file upload ingestion path for transcription creation.

### 1.0 API Shape Consistency Rule

- Do not return duplicated/derived links or IDs from multiple endpoints unless required by an explicit consumer contract.
- `POST /v1/uploads/initiate` and related upload endpoints should return upload-session-centric fields only.
- Poll URLs are owned by transcription create/status contracts, not upload contracts.
- Avoid pre-generating or leaking transcription response shape in upload endpoints.

### SHOULD

- Prefer composition over inheritance.
- Reuse long-lived, thread-safe/async-safe infrastructure clients as process-level singletons where practical (broker, storage session wrappers, ASR SDK clients, cache clients, publishers).
- Prefer pure, side-effect-free helpers for business logic.
- Keep functions short, focused, and single-purpose.
- Use early returns to flatten control flow.
- Use `match/case` when it materially improves readability over deep `if/elif`.
- Prefer `list`/`dict`/`set` comprehensions over manual `for` + `append`/assignment loops when this keeps code clear and removes mutable accumulator boilerplate.

### MUST NOT

- Over-engineer abstractions before a real second use case.
- Recreate heavy infra clients per request/task when safe singleton reuse is available.
- Create queue-per-micro-step pipelines.
- Put platform-specific client logic into transcription domain modules.
- Run expensive AI rewrite/refinement in default raw transcription path.
- Introduce push/webhook infrastructure before polling path is stable.
- Add sync/blocking calls inside async request/worker hot paths without isolation.
- Drift from specs/contracts without explicit human approval.

## 1.1 Spec-Driven Agentic Coding Best Practices

### MUST

- Start each implementation by identifying relevant spec files and versioned contracts.
- Derive acceptance criteria and non-goals from specs before coding.
- Keep a visible traceability map: `spec -> module -> tests`.
- Implement behavior exactly as defined for state machines, payload schemas, retries, and policy knobs.
- Keep internal message/API schema versions explicit (`*.v1`, `.v2` on breaking change).
- Update docs/specs with code changes when behavior changes are intentional.

### SHOULD

- Break work into small increments aligned with implementation phases in docs.
- Add contract tests for API payloads and queue message schemas.
- Prefer deterministic rules over heuristic behavior unless spec explicitly allows heuristics.
- Add "assumption notes" in PR description when a spec gap required a temporary interpretation.

### MUST NOT

- Implement speculative features not in current scope.
- Change state transitions or status semantics ad hoc.
- Introduce undocumented payload fields that affect consumers.
- Merge work that cannot be mapped back to a spec or approved decision.

## 1.2 Agent Decision Protocol

- If uncertain and non-blocking work exists, do the non-blocking work first.
- Then ask one precise question with:
  - what is uncertain,
  - recommended default,
  - what changes depending on answer.
- If uncertain and potentially irreversible/risky (security, data lifecycle, billing, external contracts), block and ask first.
- When specs conflict, treat it as a hard stop and ask for explicit priority.

## 2) Architecture and Boundaries

- Architecture style: Modular Monolith + Layered + Event-Driven Hybrid.
- Layer direction:
  - API/Adapters -> Application -> Domain -> Infrastructure ports/adapters.
- Modules communicate via application services and domain events, not direct table poking.
- Keep `audio_chunking` swappable and independent from client adapters.
- Keep billing scaffolding modular and disabled for charge execution in MVP.

## 3) Python and Code Style Rules

### Language and typing

- Use modern Python patterns and clear naming.
- Typing is required and important, but moderate strictness is acceptable for now.
- Type all public interfaces, service methods, domain entities, and repository contracts.
- Avoid type abuse that harms readability.
- Use `typing.Annotated` for validation/metadata at boundaries where framework integration benefits (FastAPI/Pydantic field constraints).
- Keep imports at the top of files by default; avoid function-local/lazy imports unless there is a measured startup or cycle-breaking requirement.
- Use absolute imports across the codebase; do not use relative imports.

### Model selection rules (Pydantic vs dataclass vs TypedDict)

- Use **Pydantic models** at trust boundaries:
  - HTTP request/response payloads.
  - Settings/config loading from environment.
  - Queue/event payloads crossing process boundaries.
- Use **dataclasses** for internal domain value objects and immutable-ish compute structures where runtime validation is not needed on every hop.
- Use **TypedDict** for lightweight dict-shaped internal objects when:
  - no behavior is needed,
  - allocation/validation overhead should stay minimal,
  - data remains internal and already validated upstream.

### Validation and performance policy

- Validate once at boundary, then pass typed internal objects without repeated re-validation.
- Avoid converting `dict -> Pydantic -> dict -> Pydantic` in hot paths.
- Do not run expensive deep validation for every chunk operation when invariants are already enforced.
- Keep strict validation on external input, relaxed internal transfer where safe.
- Prefer `model_validate`/`model_dump` intentionally; avoid accidental repeated serialization cycles.
- Add explicit perf-sensitive exceptions only when measured bottlenecks justify them.

### Structure and readability

- Prefer dataclasses/Pydantic models for explicit contracts.
- Replace boolean flag explosions with enums/value objects where appropriate.
- Avoid deep nesting; use guard clauses and early exits.
- Keep one level of abstraction per function.
- Prefer `match/case` for finite state transitions and message-type dispatch.
- Keep side effects at edges; keep core logic mostly pure.

### Error handling

- Fail fast on invalid inputs with actionable domain errors.
- Use specific exception classes; avoid broad `except Exception` unless re-raising with context.
- Never silently swallow errors.
- Classify retryable vs non-retryable errors explicitly for async handlers.
- Never allow blanket exceptions in production paths (`except Exception`, bare `except`) unless at a process boundary where error is immediately normalized/re-raised.
- API handlers must return sanitized, structured errors (no raw stack traces in responses).

### Performance and pythonic behavior

- Avoid needless copies, repeated parsing, and per-item DB round-trips.
- Batch I/O where practical.
- Use streaming/chunked processing for long artifacts.
- Keep algorithmic complexity visible and justified in hot paths.
- Prefer async I/O clients/drivers on hot paths.
- Isolate unavoidable blocking calls with dedicated worker threads/process boundaries.
- Use async-native filesystem/path libraries in async paths (`aiopathlib`, `aiofiles`) instead of sync `pathlib/open`.
- `asyncio.to_thread` / executors are allowed only when no async-native alternative exists or when the workload is intentionally CPU-bound.
- Every `to_thread` usage must include a short justification comment at callsite (why async-native is not viable, and why offload is required).
- Prefer comprehension forms (`list`/`dict`/`set`) when they improve clarity and reduce mutable accumulator noise.
- Prefer bulk async dispatch patterns (`asyncio.gather`) for independent I/O fanout, with bounded concurrency where needed.
- Keep temporary/path handling deterministic and non-blocking; avoid sync directory/file operations in async request/worker code.

## 4) FastAPI and Backend Rules

- Routers/controllers remain thin: validate, call service, map response.
- Business rules belong in application/domain services.
- Keep request/response schemas explicit and versioned.
- Use consistent error envelope and trace IDs.
- Enforce idempotency on create/trigger endpoints (`Idempotency-Key`).
- Keep API naming aligned with external product contract (`/v1/transcriptions`, etc.).
- Prefer dependency-injected service/repository dependencies.
- Keep response models explicit; avoid leaking ORM models directly to API responses.

## 5) Async Rules (Taskiq + RabbitMQ)

- Canonical async stack: asyncio + Taskiq + RabbitMQ.
- Celery is legacy; do not add new Celery-based flows.
- Required queues (MVP): prepare + chunk. Optional aggregate queue only if bottleneck is proven.
- All handlers must be idempotent using stable keys.
- Use bounded retries, exponential backoff, and DLQ for poison messages.
- Assume out-of-order chunk completion; ordering is owned by aggregation watermark logic.
- Use cooperative cancellation and timeout budgets for long-running tasks.
- Never block event loop with CPU-heavy or sync network operations.
- Set queue concurrency/prefetch from config, not hardcoded literals.
- Keep task payloads versioned (`*.v1`) and backward compatible.
- For independent I/O operations, prefer fanout execution with `asyncio.gather(...)` over serialized awaits.
- Use `asyncio.create_task(...)` + `asyncio.gather(...)` when explicit fire-and-join orchestration improves readability/ownership.
- Bound large fanout workloads (chunked gather or semaphore) to avoid unbounded connection/memory pressure.
- External provider calls (ASR, LLM, etc.) should use explicit rate-limit control with central config and bounded wait behavior to avoid 429/retry storms.
- Prefer global rate-limit coordination in multi-instance deployments (shared cache/store) with local fallback for resiliency.

## 6) Database and Persistence Rules

- Database stack: SQLAlchemy.
- Access pattern: repository-based access control (no raw DB access from controllers).
- Keep transactional boundaries explicit in application services.
- Chunk completion updates and transcription aggregate updates happen atomically.
- `assembled_until_chunk` must be monotonic.
- Migrations must be forward-safe and reversible where practical.
- Keep schema and enums aligned with docs contracts.
- Prevent N+1 patterns in polling/status endpoints.
- Prefer explicit selects and projections for hot read paths.
- Use optimistic/pessimistic locking only when race conditions are proven.

## 7) Config and Constants Policy

- Centralize all policy and environment knobs in `common/config.py`.
- Keep config typed and validated at startup.
- Shared constants go in config/constants modules.
- Local file-level constants are allowed at top of file in `ALL_CAPS`.
- No hidden magic values in core logic.
- Defaults must be explicit and documented.
- Runtime-tunable operational policies (provider RPM/TPM, burst, on/off) should have DB-backed source-of-truth and explicit cache invalidation strategy.

## 8) Domain Rules for Voice/Audio/STT/AI

- Chunking must follow `docs/audio_chunking_spec.md` deterministically.
- Respect `min/target/max` duration constraints and deterministic tie-break rules.
- Emit `raw_partial` only for newly contiguous ranges.
- Emit `raw_complete` only under completion policy.
- Keep partial-path normalization cheap and deterministic.
- AI summary/tasks/translation are user-triggered, decoupled jobs.

## 9) Observability, Reliability, and Security

- Structured logs must include `trace_id`; include `job_id`/`chunk_id` where applicable.
- Track queue depth, retries, processing latency, completion rate, and first-partial latency.
- Track limiter metrics (wait time, deny count, fallback mode usage, budget reservation failures).
- For MVP observability without external TSDB, prefer low-cardinality DB-backed aggregated metrics with fixed time buckets.
- Metric writes on hot paths must remain bounded and aggregate-friendly (no per-request raw event rows by default).
- Enforce retention/lifecycle cleanup policies from docs.
- Never log secrets or full sensitive payloads by default.
- Use strict storage key scoping by user/job.

## 10) Design Patterns Guidance

### SOLID

- Apply SRP and DIP strongly in service/repository boundaries.
- Do not introduce interfaces only for style; require a concrete substitution need.
- Apply OCP via stable ports at module boundaries, not by adding plugin systems everywhere.
- Keep LSP in mind: substitute implementations must preserve behavior contracts.

### GRASP

- Keep high cohesion in modules and low coupling across modules.
- Put behavior near the information expert (domain/application service that owns the data).
- Use Controller pattern in application layer, not in routers.
- Prefer Pure Fabrication for repositories/adapters to keep domain clean.
- Indirection is good only when it reduces coupling, not when it hides simple flow.

### GoF

- Use patterns selectively when they reduce complexity:
  - Strategy for ASR/provider or chunk-analysis selection.
  - Factory for adapter creation.
  - Template Method only when workflow skeleton is truly shared.
- Avoid pattern ceremony that obscures straightforward flow.

### KISS (highest priority)

- Prefer straightforward implementations with clear trade-offs.
- Do not optimize for speculative future variants.
- Build extension points at module boundaries, not in every class.

### Additional SWE principles

- DRY: remove accidental duplication, but do not merge logic with different change reasons.
- YAGNI: do not build features, abstractions, or flags for speculative futures.
- Principle of Least Astonishment: code should behave how an experienced engineer expects.
- Separation of Concerns: keep transport, domain logic, persistence, and infra concerns isolated.
- Fail Fast + Safe Defaults: invalid states rejected early; defaults are explicit and conservative.
- Reuse-first policy: when logic is repeated 2+ times, extract and reuse a helper/function/object with clear ownership.
- Avoid one-off helper clutter: do not create helpers for single-use code; prefer helpers that genuinely reduce duplication and keep call-sites cleaner.

## 11) Anti-Patterns to Reject

- God services that orchestrate everything with hidden side effects.
- Shared mutable global state across workers.
- Per-request/per-task construction of heavy infrastructure clients that can be safely reused.
- Deep inheritance trees for business logic.
- Non-idempotent consumers and duplicate side effects.
- Tight coupling between domain and external SDK response shapes.
- Blind retries without classification/backoff/dead-lettering.
- N+1 query behavior on status polling paths.
- Hidden config sourced ad hoc from environment throughout the codebase.
- Premature microservices and queue explosion.
- Re-validating the same trusted payload repeatedly in deep call chains.
- Blocking event loop with sync DB/network/file operations.
- Massive DTO/model churn causing serialization overhead in tight loops.
- Fat routers and anemic services.
- Catch-all utility modules (`utils.py`) that become dumping grounds.
- Blanket exception catching (`except Exception`, bare `except`) in non-boundary code.
- Copy-paste logic across services/routers when shared helper/abstraction is feasible and clearer.

## 12) Tooling and Quality Gates

- Formatter: Black.
- Linting: Ruff.
- Type checks: moderate strictness (enforced on changed modules at minimum).
- CI must fail on lint/format violations.
- Tests:
  - Unit tests for planner/domain rules and idempotency behavior.
  - Integration tests for end-to-end ingestion -> partial -> complete lifecycle.
  - Regression checks for chunking determinism and force-cut metrics.

## 13) Async and Performance Checklist

- Is the path fully async end-to-end where expected?
- Any blocking call inside `async def`?
- Any repeated model validation/serialization in loops?
- Any per-item DB/network calls that can be batched?
- Are retry/timeouts bounded and configured centrally?
- Is backpressure strategy explicit (queue and API side)?
- If `to_thread` exists, is it explicitly justified and scoped to unavoidable sync or CPU-bound work only?
- Are async-native alternatives checked first (SDK/client/filesystem/path libs) before adding thread offload?
- Are independent I/O calls fanned out with `asyncio.gather(...)` where ordering is not required?
- Can append-style accumulation loops be replaced with clear comprehensions?

## 14) PR Review Checklist (Agent Gate)

- Is this the simplest solution that satisfies requirements?
- Are module boundaries respected?
- Is config centralized and typed?
- Are constants explicit (no magic values)?
- Are async handlers idempotent and retry-safe?
- Are DB writes transactional where required?
- Is code readable, pythonic, and performance-conscious?
- Are anti-patterns from section 11 avoided?
- Are logs/metrics/trace fields present for operations?
- Are docs/contracts/schemas still aligned?

## 15) Decision Defaults When Uncertain

- Choose simpler implementation over flexible abstraction.
- Keep behavior deterministic and observable.
- Prefer explicit code over clever code.
- Add extension only at proven variation points.
- If complexity is increasing, stop and redesign for clarity.
- If performance and clarity conflict, measure first, then optimize the smallest hotspot.
