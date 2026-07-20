# App-Wide Release-Readiness Audit v1 (Non-Billing)

Task 4 · Wave 0 · Requirement 11 — Production Readiness & Billing Overhaul.

Scope: NON-billing gaps that block a production release. Billing-core defects
(FIFO expiration, reservation lifecycle, concurrency, Zarinpal correctness,
double-grant, dead events, hardcoded prices) are catalogued separately in Task 3
(`docs/billing/bug-inventory-v1.md`) and are intentionally out of scope here except
where a non-billing surface is directly affected.

This is READ-ONLY analysis. No code was changed.

## Method

- Read module `MODULE.md` files (transcription, auth, clients/bale, clients/base, miniapp).
- Read `common/config.py`, `app/api/main.py`, all routers, `app/api/dependencies.py`,
  `error_handlers.py`, entitlement middleware, auth service.
- Read platform queue (`broker.py`, `publisher.py`, `worker.py`), db session/bootstrap,
  Bale ingress, intelligence services, scheduled jobs.
- Grepped for `TODO/FIXME/placeholder/NotImplemented`, retry/DLQ wiring, scheduler
  registration, migration usage, and identity/authorization dependencies.

## Priority legend

- **P0** — Hard release blocker. Correctness/security/money/data-loss or a broken launch surface.
- **P1** — Must-fix before selling; degraded/unsafe but not immediately catastrophic.
- **P2** — Should-fix; polish, hardening, or quality debt.

Phase tags reference the spec's waves/tasks. Items with no natural home are tagged
**Wave 4 (new)** and flagged as spec-coverage gaps for the orchestrator.

---

## Top 10 Release Blockers (summary)

| # | Area | Blocker | Priority |
|---|------|---------|----------|
| 1 | Auth / Transcription API | Raw transcription endpoints (`POST/GET /v1/transcriptions`, `/partial`, `/result`, `/cancel`) have **no authentication and no ownership check** — full IDOR: any caller can read/cancel any job by id | P0 |
| 2 | Auth / Uploads API | Upload endpoints are **unauthenticated** and take `user_id` from the request body — identity is client-supplied and spoofable across the whole raw pipeline | P0 |
| 3 | Payments / Routing | Zarinpal callback router is **double-prefixed** → real path is `/v1/v1/bale/payment/callback`; the configured callback URL 404s and no payment can ever verify | P0 |
| 4 | Config / Secrets | **No startup validation** (Req 11.1). Insecure defaults ship silently: `jwt_secret="change-me-in-production"`, empty `zarinpal_merchant_id`, empty `bale_bot_token`, `minioadmin`, `admin:admin`, `postgres:postgres` | P0 |
| 5 | Platform Queue / DLQ | **No DLQ and no retry** anywhere (Req 11.2). Queues declared without dead-letter args; `task_retry_prepare_max`/`task_retry_chunk_max` are defined in config but **never referenced** — poison messages are lost or infinitely redelivered | P0 |
| 6 | Observability / Health | `/health` returns a static `{"status":"ok"}` — **no readiness probe** for Postgres, RabbitMQ, Redis, or S3; orchestrators cannot detect a broken deploy (Req 11) | P0 |
| 7 | Scheduling | Credit-expiration, subscription-expiration, expiration-warning, and token-cleanup jobs have entry points but **no scheduler is registered** — they never run in production | P0 |
| 8 | Internal Auth | `/v1/internal/auth/bale-token` authenticates with the **bot token reused as a shared secret**, compared with non-constant-time `!=`, defaulting to empty string → if `BALE_BOT_TOKEN` is unset, an empty header authenticates | P0 |
| 9 | Money-path errors | Zarinpal callback **swallows all exceptions** and redirects generically; no structured error contract and no metrics on the money path (Req 11.3) | P1 |
| 10 | Mini-app / Bale wallet | Purchase-initiate uses `chat_id = 0  # Placeholder` for Bale-wallet payments and several endpoints ship placeholder totals/usage — a launch surface is functionally broken/misreporting | P1 |

---

## Detailed findings

### A. Authentication & Authorization

**A1 (P0) — Raw transcription endpoints have no auth and no ownership check.**
`app/api/routers/transcriptions.py`: `create_transcription`, `get_transcription_status`,
`get_transcription_partial`, `get_transcription_partial_delta`, `get_transcription_result`,
and `cancel_transcription` depend only on `TranscriptionService` — no `get_current_user_id`,
no ownership guard. `CreateTranscriptionRequest` (schemas.py) carries only `upload_id`.
Any client can read the transcript/result of, or cancel, any job just by knowing/guessing its id.
- Impact: Classic IDOR — transcript content disclosure and denial (cancel) across users. Direct trust-boundary breach on the primary product data.
- Owner: **Wave 4 (new auth-hardening task)**; must precede/accompany Task 14 (transcription on reservation) and Task 21 (cross-surface tests).

**A2 (P0) — Upload endpoints are unauthenticated with client-supplied identity.**
`app/api/routers/uploads.py` `initiate_upload` reads `body.user_id`; no bearer dependency.
The entire upload→transcription chain inherits a spoofable identity.
- Impact: Any user can create uploads/jobs as any other user; storage-cost abuse; poisons billing attribution once billing is wired.
- Owner: **Wave 4 (new auth-hardening task)**; blocks Task 14.

**A3 (P0) — Internal Bale token endpoint uses a weak, defaultable shared secret.**
`routers/internal_auth.py` compares `X-Internal-Bale-Token` to `settings.bale_bot_token`
with `!=` (timing-unsafe) and a default of `""`. If the bot token is unset, an empty
header is accepted and anyone can mint a session token for any `bale_user_id`.
- Impact: Full account takeover / token forgery when misconfigured.
- Owner: **Wave 4 Task 22** (config validation) + auth-hardening; use a dedicated internal secret + constant-time compare.

**A4 (P1) — `jwt_secret` default is insecure and unvalidated.**
`common/config.py`: `jwt_secret = "change-me-in-production"`. Nothing prevents booting prod
with the default; all sessions become forgeable.
- Impact: Session forgery in production.
- Owner: **Wave 4 Task 22** (fail-fast startup validation).

**A5 (P2) — Token model can accumulate; cleanup job never scheduled.**
`validate_token` only checks `token_exists`; expired-token pruning lives in
`cleanup_expired_tokens_job`, which (a) is never scheduled (see G1) and (b) is incorrectly
gated behind `billing_enabled` (auth hygiene tied to billing flag).
- Impact: Unbounded `auth_tokens` growth; hygiene coupled to the wrong flag.
- Owner: **Wave 4 (scheduler wiring)**.

### B. Transcription pipeline

**B1 (P0) — see A1/A2** (authorization is the pipeline's dominant release blocker).

**B2 (P1) — No per-message retry or DLQ on prepare/chunk tasks.**
`platform/queue/worker.py` tasks (`transcription_prepare_task`, `transcribe_chunk_task`) run
once with no retry policy; `task_retry_prepare_max`/`task_retry_chunk_max` config values are
dead (grep: referenced nowhere). A transient failure permanently fails a paid job.
- Impact: Silent job loss on transient ASR/storage/broker hiccups; user paid (post-reservation) with no output.
- Owner: **Wave 4 Task 22** (DLQ + retry) — see E1.

**B3 (P2) — No upload size ceiling at Bale ingest.**
`clients/bale/ingress.py on_media` forwards any `file_size` (`max(1, file_size)`); no max-bytes/duration guard before enqueue.
- Impact: Cost/abuse vector (huge files → ASR + storage spend).
- Owner: **Wave 4 (hardening)**.

### C. Intelligence / AI features

**C1 (P1) — Mini-app `chapters` feature bypasses entitlement and billing.**
`routers/miniapp_transcriptions.py trigger_chapters` calls `create_or_get_run(..., credits_estimated=0)`
with **no `check_ai_feature_entitlement`** call (unlike summary/tasks/translation which go through
the service). Chapters is a free, ungated AI spend.
- Impact: Uncontrolled LLM cost; plan bypass.
- Owner: **Wave 2 Task 15** (AI features with entitlement + reservation).

**C2 (P1) — AI features are post-paid (check-then-run), not reserve/settle/release.**
`intelligence/application/services.py` uses `check_ai_feature_entitlement` (a point-in-time
check) then enqueues; there is no reservation and no release on failure. This is the known
post-paid loss path the spec removes.
- Impact: Billing loss / race between check and settle; failures still consume credits.
- Owner: **Wave 2 Task 15**.

**C3 (P2) — Broad `except Exception` in Bale AI callbacks obscures error taxonomy.**
`ingress.py` AI handlers (`summary`, `tasks`, `translation`, `ai_confirm`, `check_ai`) catch bare
`Exception` and show a generic Persian error; no error classification/metrics.
- Impact: Users get identical messaging for entitlement, timeout, and provider errors; hard to operate.
- Owner: **Wave 3 Task 16** (Bale UX) + **Task 22** (structured errors/metrics).

### D. Bale bot & mini-app surfaces

**D1 (P1) — Bale-wallet purchase uses a placeholder chat_id.**
`routers/miniapp_billing.py initiate_purchase`: `chat_id = 0  # Placeholder` before calling
`initiate_bale_wallet_payment`. The invoice cannot be delivered to the real chat.
- Impact: Bale-wallet purchase path is non-functional from the mini-app.
- Owner: **Wave 2 Task 13** (Bale wallet) / **Wave 3 Task 17** (mini-app views).

**D2 (P1) — Mini-app reports placeholder/incorrect totals and usage.**
`miniapp_billing.py`: `usage_summary = None  # TODO`; `total=len(usage_entries)` and
`total=len(transaction_infos)` return the page size, not the real count;
`BillingService.get_usage_history` is a documented placeholder; receipt PDF is a TODO.
- Impact: History pagination is wrong; usage/summary views mislead users (Req 8/10 "totals reconcile with ledger").
- Owner: **Wave 3 Task 17**.

**D3 (P2) — `revoke` endpoint returns 200 with `success:false` on failure.**
`routers/miniapp_auth.py revoke_token` catches all exceptions and returns a 200 body.
- Impact: Clients can't distinguish success from failure by status code.
- Owner: **Wave 4 Task 22** (error contracts).

**D4 (P2) — CSP allows `'unsafe-inline' 'unsafe-eval'`.**
`app/api/main.py BaleCSPMiddleware` — required broad CSP for the Bale WebView but weakens XSS posture.
- Impact: Reduced defense-in-depth for the mini-app.
- Owner: **Wave 4 (hardening)** — document as accepted risk if Bale requires it.

### E. Platform queue, DLQ & retry

**E1 (P0) — No DLQ and no retry policy exist.**
`platform/queue/broker.py` declares queues via `with_queue(Queue(name=..., routing_key=...))`
with no dead-letter exchange/args; `worker.py` tasks have no `retry_on_error`/max-retry
middleware; the `task_retry_*` and `billing_worker_retry_*` config knobs are unreferenced.
- Impact: Poison messages are either dropped or infinitely redelivered; billing/payment queues
  have zero DLQ observability (direct Req 11.2 failure).
- Owner: **Wave 4 Task 22**.

**E2 (P2) — Queue lag is the only queue metric.**
`worker.py` records `queue_lag_ms` only. No processed/failed/retried/dead-lettered counters.
- Impact: No signal for stuck/failing consumers.
- Owner: **Wave 4 Task 22**.

### F. Config & secrets

**F1 (P0) — No fail-fast config/secret validation (Req 11.1).**
`Settings` provides working defaults for every field, so the app boots green with placeholder
secrets and empty payment/bot credentials, failing only later at runtime deep in a flow.
Insecure defaults: `jwt_secret`, `s3_*` = `minioadmin`, `rabbitmq_url` = `admin:admin`,
`postgres_dsn` = `postgres:postgres`, empty `zarinpal_merchant_id`, empty `bale_bot_token`,
empty `asr_api_key`/`ai_api_key`.
- Impact: Misconfigured production deploys look healthy; secret-leak risk from defaults.
- Owner: **Wave 4 Task 22** — env-aware required-secret validation that hard-fails when `app_env=prod`.

**F2 (P2) — `zarinpal_callback_url` empty by default and not cross-checked with router path.**
Combined with C3/finding #3 (double prefix), there is no startup assertion that the callback
URL matches a mounted route.
- Owner: **Wave 4 Task 22**.

### G. Observability, metrics & health

**G1 (P0) — Scheduled jobs are never registered with a scheduler.**
`billing/workers/scheduled_jobs.py` exposes `run_expire_credits_job`, `run_expire_subscriptions_job`,
`run_send_expiration_warnings_job`, `run_cleanup_expired_tokens_job`, but grep finds no
`TaskiqScheduler`/cron registration anywhere. FIFO expiration (already broken per Task 3) and
subscription grace transitions therefore never execute.
- Impact: Credits never expire, subscriptions never transition, tokens never pruned — core lifecycle stalls in prod.
- Owner: **Wave 4 (scheduler wiring)** + Task 8 (expiry job).

**G2 (P0) — `/health` is not a readiness probe.**
`routers/health.py` returns a constant. No dependency checks; no `/ready` vs `/live` split.
- Impact: Deploys/rollouts can't gate on real health; broken DB/broker deploys serve 200.
- Owner: **Wave 4 Task 22** (health for money paths + dependencies).

**G3 (P1) — Expiration warnings and low-balance notifications log-only.**
`scheduled_jobs.py` (`# TODO: Publish to notification queue`), `billing/application/services.py`
(`# TODO: Publish event to notification queue`), `usage_worker.py` (`# TODO`). Req 5.2 requires an
observable Bale-delivered notification, not a log line.
- Impact: Users never receive low-balance/expiration notices.
- Owner: **Wave 1 Task 9** (events + notifications).

**G4 (P2) — Entitlement rate limiting is a stub.**
`billing/application/entitlement_service.py` (`# TODO: Implement actual rate limit checking with Redis`).
`RateLimitExceededError` is mapped in middleware but never raised → `requests_per_hour` is not enforced.
- Impact: Plan rate limits are advisory only; abuse/cost exposure.
- Owner: **Wave 2 Task 15** or **Wave 4 (hardening)**.

### H. Test coverage gaps (Req 10)

**H1 (P1) — No behavior tests for the authorization gaps above.**
`tests/security/test_api_security.py` exists but the raw transcription/upload IDOR (A1/A2) is not
covered; there is no test asserting a foreign user is rejected from `GET /v1/transcriptions/{id}`.
- Owner: **Wave 3 Task 21** + regression tests per fixed bug (Req 10.3).

**H2 (P1) — No DLQ/retry, health-readiness, or config-validation tests.**
Nothing exercises poison-message → DLQ, dependency-down health, or fail-fast startup.
- Owner: **Wave 4 Task 22/23**.

**H3 (P2) — Mock-heavy suites to be replaced with real-service journeys.**
`tests/e2e/test_user_journey.py` and several payment tests predate the Docker-backed harness (Task 2);
per spec policy, obsolete mock tests are deleted as replaced.
- Owner: **Wave 3 Task 21**.

---

## Suggested sequencing for non-billing items

1. **Immediately (Wave 4 Task 22 + a new auth-hardening task):** A1, A2, A3, F1, E1, G1, G2, and the
   #3 double-prefix routing bug. These are the true "cannot ship" set.
2. **Wave 1–2 (already planned):** C1/C2 (Task 15), D1 (Task 13), G3 (Task 9).
3. **Wave 3:** D2 (Task 17), C3 (Task 16), H1/H3 (Task 21).
4. **Wave 4 Task 23:** launch checklist/runbook must encode the sandbox→live switch, plan seeding,
   welcome credits, rollback, and the config-validation gate (F1/F2).

## Spec-coverage gaps flagged to orchestrator

- The transcription/upload **authorization** holes (A1–A3) are not owned by any existing task.
  Recommend a dedicated **Wave 4 auth-hardening task** (bind identity server-side, ownership guards,
  internal-secret separation, constant-time compare).
- **Scheduler wiring** (G1) is assumed by Task 8 but has no explicit task; recommend adding it to Task 22.
- The **`/v1/v1` callback double-prefix** (#3) is a concrete routing bug that Task 12 (idempotent
  callback endpoint) should absorb and add a route-existence test for.
