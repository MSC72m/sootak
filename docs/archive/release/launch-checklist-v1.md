# Launch Checklist & Go-Live Runbook v1

Task 23 · Wave 4 (Release Readiness) · Requirement 11.4–11.5 — Production Readiness & Billing Overhaul.

This is the operational gate for shipping Sootak billing to production. It encodes the
sandbox→live switch, plan seeding, welcome-credits configuration, DLQ/scheduler verification,
the rollback procedure, and the go/no-go criteria. Every step references the concrete config
key, migration, or command that implements it.

> Companion documents: `docs/release/readiness-audit-v1.md` (blocker catalog),
> `docs/billing/bug-inventory-v1.md` (billing defects), `docs/payments/zarinpal-contract-v1.md`
> (gateway contract), `docs/billing/reuse-guide.md` (module boundary).

---

## 0. Pre-flight — build & artifact

- [ ] CI green on the release commit (ruff + mypy + unit + integration; see `.github/workflows/ci.yml`).
- [ ] Docker image built and tagged: `DOCKER_BUILDKIT=1 docker build -t sootak:<tag> .`
- [ ] Image digest recorded for rollback (`docker inspect --format='{{index .RepoDigests 0}}' sootak:<tag>`).
- [ ] `alembic upgrade heads` rehearsed against a copy of the prod schema (see §4).
- [ ] Import-linter billing boundary passes: `PYTHONPATH=src uv run lint-imports` → *2 kept, 0 broken*.

---

## 1. Configuration & secrets (Req 11.1 — fail-fast)

Startup calls `validate_critical_config(settings)` first in the FastAPI lifespan
(`src/sootak/app/api/main.py`). When `APP_ENV=prod`, the app **refuses to boot** if any critical
secret is still an insecure default. Set every value below before deploy.

| Env var | Prod requirement | Default (rejected in prod) |
|---|---|---|
| `APP_ENV` | `prod` | `dev` |
| `JWT_SECRET` | strong random secret | `change-me-in-production` (rejected) |
| `POSTGRES_DSN` | real creds, not `postgres:postgres` | `postgres:postgres@localhost` (rejected) |
| `RABBITMQ_URL` | real creds, not `admin:admin` | `admin:admin@localhost` (rejected) |
| `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | real creds, not `minioadmin` | `minioadmin` (rejected) |
| `BALE_BOT_TOKEN` | real bot token (non-empty) | `""` (rejected) |
| `ZARINPAL_MERCHANT_ID` | real merchant UUID (required when NOT sandbox) | `""` (rejected when `ZARINPAL_SANDBOX=false`) |

- [ ] All rows above set to production values.
- [ ] Confirm fail-fast locally with a bad value: booting under `APP_ENV=prod` with a default
      raises `ConfigValidationError` listing every problem (verified by
      `tests/security/test_config_validation.py`).

Additional production config to review:
- [ ] `ASR_API_KEY`, `AI_API_KEY` set (empty = features silently degrade).
- [ ] `BALE_MINIAPP_URL`, `BALE_BACKEND_API_BASE_URL` point at the real deploy.
- [ ] `REDIS_ENABLED=true` and `REDIS_HOST/PORT` set — required for entitlement rate limiting
      (Task 27 `RedisRateLimiter`); it **fails open** (allows) if Redis is unreachable.
- [ ] `BALE_MAX_UPLOAD_BYTES` reviewed (audit B3; default 100 MiB). The Bale ingress rejects media
      larger than this with a Persian message *before* enqueue, so oversized/abusive uploads never
      spend ASR or storage (`_process_media` in `modules/clients/bale/ingress.py`).

**Accepted security risk — Bale WebView CSP (audit D4).** The mini-app is served with a
Content-Security-Policy (`BaleCSPMiddleware` in `src/sootak/app/api/main.py`) whose `script-src`
includes `'unsafe-inline'` and `'unsafe-eval'` and whose `style-src` includes `'unsafe-inline'`.
This is a **known, accepted risk**: the Bale WebView injects inline bootstrap scripts and the
mini-app runtime relies on inline styles / `eval`, so removing these directives currently breaks the
mini-app inside Bale. Blast radius is constrained — script/connect sources are pinned to `'self'`
plus the Bale origins (`web.bale.ai` / `tapi.bale.ai`) and framing is limited to `*.bale.ai`.
- [ ] Re-evaluate the CSP each release: drop `'unsafe-inline'`/`'unsafe-eval'` once Bale supports
      nonce/hash-based CSP or the front-end ships an inline-script/eval-free build.

---

## 2. Zarinpal sandbox → live switch

The gateway mode is controlled entirely by config; no code change is needed.

**Sandbox (staging / pre-launch verification):**
```
ZARINPAL_SANDBOX=true
ZARINPAL_MERCHANT_ID=<any-valid-uuid>        # sandbox accepts a random UUID
ZARINPAL_CALLBACK_URL=https://<staging-host>/v1/bale/payment/callback
```

**Live (production cut-over):**
```
ZARINPAL_SANDBOX=false
ZARINPAL_MERCHANT_ID=<real-merchant-uuid>    # REQUIRED — startup fails if empty (see §1)
ZARINPAL_CALLBACK_URL=https://<prod-host>/v1/bale/payment/callback
PAYMENT_TIMEOUT_SEC=900
```

Correctness notes locked in by Wave 2 (T11/T12):
- Amounts are sent to Zarinpal in **Rial** (Toman × 10); verification asserts the returned amount matches.
- Verify code `100` = success, `101` = already-verified → treated **idempotently** (credits once).
- The callback path is `/v1/bale/payment/callback` (the historical `/v1/v1/...` double-prefix bug is fixed;
  route-existence covered by `tests/integration/payment/test_payment_callback_route.py`).
- `ref_id` is persisted on the transaction (migration `0020_add_transaction_ref_id`).

Cut-over checklist:
- [ ] `ZARINPAL_CALLBACK_URL` **exactly** matches a mounted route and the value registered in the
      Zarinpal merchant panel.
- [ ] End-to-end sandbox purchase completed on staging (real `ref_id` returned, credits applied once
      even when the callback is delivered twice).
- [ ] Flip `ZARINPAL_SANDBOX=false` + real merchant id; redeploy; smoke a small live purchase.

---

## 3. Seed plans & welcome credits

**Plans** are seeded by migration `0016_seed_default_plans` (idempotent within a fresh DB; applied by
`alembic upgrade heads`). Seeded rows:

| id | tier | credits | price (Toman) | validity (days) | AI features | req/hr |
|---|---|---|---|---|---|---|
| `pln_basic` | basic | 500 | 50 000 | 30 | no | 50 |
| `pln_pro` | pro | 2 000 | 150 000 | 30 | yes | 100 |
| `pln_enterprise` | enterprise | 10 000 | 600 000 | 30 | yes | 500 |

- [ ] After migration, verify: `SELECT id, tier, credits, price_toman, is_active FROM plans;`
      returns the three active plans above.
- [ ] Per-plan `requests_per_hour` feeds the Redis rate limiter (Task 27); confirm the values match product intent.

**Welcome credits** (Req 4 — exactly-once grant) are config-driven, not hardcoded:
```
BILLING_WELCOME_CREDITS=100                 # credits granted once per user
BILLING_WELCOME_CREDITS_EXPIRE_DAYS=30      # FIFO expiry bucket for the grant
```
- [ ] Confirm the welcome-credit amount/expiry for launch.
- [ ] Grant is idempotent per user (duplicate/concurrent attempts credit once — Task 10).

**Top-up pricing** — single source of truth (Req 4, BUG-16), read by both the payment service and the mini-app:
```
BILLING_TOP_UP_OPTIONS='{"100": 12000, "500": 55000, "1000": 100000}'   # credits -> Toman
```
- [ ] Verify no hardcoded price table exists anywhere else (grep clean).

---

## 4. Database migrations

- [ ] Back up the production database **before** migrating.
- [ ] Apply: `POSTGRES_DSN=<prod-dsn> APP_ENV=prod uv run alembic -c alembic.ini upgrade heads`
- [ ] Confirm heads after upgrade:
      ```
      uv run alembic heads
      # expect:
      #   0013_add_transcription_title (head)
      #   0020_add_transaction_ref_id (head)
      ```
      The schema legitimately has **two branch heads**; `upgrade heads` (plural) applies both.
      Billing owns migrations up to `0020` (version/reservations/ref_id: `0018`, `0019`, `0020`).

---

## 5. Queue reliability — DLQ, retry & scheduler (Req 11.2)

**DLQ + retry** are wired in `platform/queue/broker.py` (`SimpleRetryMiddleware` +
`QueueObservabilityMiddleware`). Retry ceilings come from config:
```
TASK_RETRY_PREPARE_MAX=5
TASK_RETRY_CHUNK_MAX=7
BILLING_WORKER_RETRY_MAX=3
```
Behavior: a message that exhausts its retries is **republished to the broker dead-letter queue** and a
`dead_lettered` metric is emitted (never silently dropped or infinitely redelivered).

- [ ] Broker/queues declared with dead-letter args (verified by
      `tests/queue/test_dlq_retry_observability.py` — poison payment message lands in the real RabbitMQ DLQ).
- [ ] Queue metrics visible: `processed / failed / retried / dead_lettered` (`QUEUE_METRICS` registry).

**Scheduler** — cron jobs only run if the `scheduler` service is deployed. `docker-compose.yml` now
includes a dedicated `scheduler` service (`taskiq scheduler ...`) — audit blocker G1 is closed.

Registered cron jobs (`platform/queue/worker.py`) and their config:
```
BILLING_EXPIRE_CREDITS_CRON="*/15 * * * *"        # FIFO credit expiration (Task 8)
BILLING_EXPIRE_SUBSCRIPTIONS_CRON="*/30 * * * *"  # subscription expiry/grace transitions
BILLING_EXPIRATION_WARNINGS_CRON="0 9 * * *"      # low-balance / expiry warnings
AUTH_TOKEN_CLEANUP_CRON="0 3 * * *"               # expired auth-token pruning
```
- [ ] Exactly one `scheduler` replica is running (avoid duplicate cron fan-out).
- [ ] Confirm the four cron tasks are registered (`tests/queue/test_scheduler_registration.py`).
- [ ] After deploy, confirm the scheduler container is healthy and emitting job runs in logs.

---

## 6. Health, readiness & observability (Req 11.3)

Endpoints (`app/api/routers/health.py`, probe in `app/api/readiness.py`):
- `GET /health/live` — static liveness (process up).
- `GET /health` and `GET /health/ready` — readiness probe; returns **503** when a critical dependency
  (Postgres / RabbitMQ / Redis / S3) is down, `200` when all healthy.

- [ ] Kubernetes/orchestrator liveness → `/health/live`; readiness → `/health/ready`.
- [ ] Verify 503-on-dependency-down (covered by `tests/app/test_health_readiness.py`).
- [ ] Money-path metric `payment_callback{gateway,outcome}` is emitted for
      completed/already_completed/failed/error (no silent swallow) —
      `tests/integration/payment/test_callback_metrics.py`.

---

## 7. Rollback procedure

Trigger rollback if: readiness stays 503, payment success rate drops, DLQ depth climbs, or error
rate spikes after cut-over.

1. **Application (fast):** redeploy the previous image digest recorded in §0.
   ```
   docker pull <previous-image-digest>
   docker compose up -d app worker scheduler bale-ingress
   ```
2. **Database:** prefer roll-*forward* (fix + new migration). Only downgrade if the new revision is
   structurally incompatible and the backup is stale:
   ```
   POSTGRES_DSN=<prod-dsn> uv run alembic -c alembic.ini downgrade -1
   ```
   Restore from the §4 backup if a downgrade path is unsafe.
3. **Zarinpal:** to halt live charges without redeploy, set `ZARINPAL_SANDBOX=true` (or disable the
   purchase surface) and restart; in-flight verifies remain idempotent.
4. **Scheduler:** scale the `scheduler` service to 0 to pause cron side-effects during investigation.
5. Post-rollback: confirm `/health/ready` is 200, DLQ drained/inspected, and reconcile any
   transactions stuck in `pending`.

---

## 8. Go / No-Go criteria

**GO requires ALL of:**
- [ ] Config fail-fast validated; no insecure defaults in the prod environment (§1).
- [ ] `alembic upgrade heads` applied cleanly; heads = `0013_add_transcription_title`,
      `0020_add_transaction_ref_id` (§4).
- [ ] Import-linter billing boundary: **2 kept, 0 broken**.
- [ ] Plans seeded and verified; welcome-credits + top-up config confirmed (§3).
- [ ] Zarinpal live cut-over rehearsed in sandbox; callback URL matches a mounted route (§2).
- [ ] DLQ/retry active and `scheduler` service deployed with the four cron jobs registered (§5).
- [ ] `/health/ready` returns 503 on dependency loss and 200 when healthy (§6).
- [ ] Comprehensive test suite state reviewed and every non-passing item classified as
      pre-existing-unrelated or environmental — **zero open real product/release blockers**
      (see the Release Readiness Report in the Task 23 handoff).
- [ ] Rollback rehearsed and the previous image digest recorded (§0/§7).

**NO-GO if any of:** a real product blocker is open; migrations fail or heads mismatch; the boundary
check breaks; config fail-fast can be bypassed in prod; the scheduler is not deployed (cron
lifecycle stalls); or `/health/ready` does not reflect dependency health.
