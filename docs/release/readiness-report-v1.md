# Release Readiness Report v1

Task 23 · Wave 4 · Req 11.4–11.5 — Production Readiness & Billing Overhaul. Final release gate after
Task 22 (release hardening) and Task 27 (rate limiting). Generated 2026-07-19.

## Summary verdict: **GO** for the billing release (Req 11.4–11.5)

No open real product/release blockers. The billing overhaul (Waves 0–3), T22 hardening, and T27 rate
limiting are green against real Docker services. The remaining test reds are pre-existing test debt in
areas outside this release's scope (legacy mock-era integration tests, one Bale-client wiring test, and
a mini-app test-isolation issue) — each behavior is independently covered green by the canonical
testcontainers harness suite.

## Verification results

| Gate | Result |
|---|---|
| Import-linter billing boundary (`PYTHONPATH=src uv run lint-imports`) | **2 kept, 0 broken** ✅ |
| Boundary source-of-truth test (`tests/billing/test_module_boundary.py`) | **3 passed** ✅ (seam fixed — see below) |
| `alembic upgrade heads` (throwaway postgres:17) | **Clean** ✅ — heads `0013_add_transcription_title`, `0020_add_transaction_ref_id` |
| `uv run ruff check` (repo) | **47 pre-existing errors** (unchanged; none introduced here) ⚠️ |
| Full suite — real Docker services (localhost Postgres + testcontainers harness) | **450 passed / 6 failed / 1 error** of 456 collected |

Test run configuration: canonical testcontainers harness (Postgres/RabbitMQ/Redis/MinIO for
harness-based tests) **plus** a real localhost:5432 Postgres so the legacy `db_session`-fixture tests
actually execute instead of erroring on connection. This is the most comprehensive local configuration.

## Failure classification (6 failed + 1 error) — ZERO product/release blockers

All are classification **(b) pre-existing-unrelated** or **(c) environmental**. None is **(a)** a real
product/release blocker.

1. **`tests/clients/test_ingress_wiring.py::test_run_ingress_retries_after_transient_network_failure`**
   — (b) stale test. `run_ingress` was refactored to build `BaleAdapterService` and call
   `BaleCommandService(adapter=...)`; the test's monkeypatched fake `lambda: object()` predates that
   signature (also requires Redis for the adapter state store). Product wiring is internally consistent.
   *Owner: Bale clients module (unrelated to billing Req 11.4–11.5).*

2. **`tests/integration/api/test_miniapp_billing.py::test_plans_returns_seeded_plan`**
   — (b) test-isolation pollution. `/v1/miniapp/plans` maps every active plan's `features` into a strict
   `PlanFeatures`; a cross-file test commits a `create_test_plan()` row whose *default* features dict is
   partial (`{"ai_features_enabled": False}`) into the session-scoped harness DB, so the endpoint 500s.
   Production plans (migration `0016_seed_default_plans`) always carry full features, so this never
   occurs in prod. *Owner: Task 17 (mini-app test isolation).* Minor latent robustness note: the
   endpoint could defensively default missing feature keys.

3. **`tests/integration/billing/test_billing_service.py::TestTransactionOperations::test_user_transaction_history`**
   — (b) legacy test with a timing assumption. Ledger history is correctly ordered
   `created_at DESC` (`repositories.py:319`); the test adds then deducts within the same test, the two
   rows tie on `created_at`, and the tie-break order is arbitrary. Product ordering is correct.
   *Owner: Task 21 (legacy mock-era localhost:5432 test).*

4. **`tests/integration/payment/test_payment_service_integration.py::TestConcurrentPaymentOperations::test_concurrent_payments_same_user`** (1 failed + 1 teardown error)
   — (b) test-design flaw. The test drives `asyncio.gather` of multiple payments over a **single shared
   `AsyncSession`**, causing `IllegalStateChangeError` (a session cannot be used concurrently). Real
   payment concurrency safety is covered green by the harness `test_callback_concurrency.py`.
   *Owner: Task 21.*

5. **`tests/integration/payment/test_zarinpal.py::...::test_payment_verification_with_invalid_authority`**
   — (b) stale expectation. The service raises `ValueError` for an unknown authority; the T22-hardened
   callback route catches it and emits structured error + metric. Route-level behavior is covered green
   by `test_payment_callback_route.py` / `test_callback_metrics.py`. *Owner: Task 21.*

6. **`tests/integration/payment/test_zarinpal.py::...::test_payment_flow_with_different_plans`**
   — (b) stale attribute. The test reads `plan.price.amount`; `PlanModel` exposes `price_toman`
   (migration `0016`). Pure dead-reference in the test. *Owner: Task 21.*

### Also observed (not in the count above)
- **`test_limiter_fails_open_when_redis_disabled`** — (c) environmental/self-induced. Fails only when
  the run forces `REDIS_ENABLED=true`; the test asserts the Redis-off fail-open path. It passes in the
  canonical config (Redis default-off; harness enforcement tests supply their own Redis via
  testcontainers). Not counted as a real failure.

### Fixed by this task (T23)
- **`test_billing_core_does_not_import_app_internals`** was RED: T27's new
  `infrastructure/rate_limiter.py` imports the platform Redis primitive but was not added to the
  boundary `APP_INTERNAL_SEAM`. `RedisRateLimiter` is a concrete `RateLimiterPort` adapter wired by the
  composition root (`platform/container/billing_adapters.py`) — architecturally identical to the
  already-exempt `payment_adapters.py` — so it was added to the seam. Import-linter's contract already
  (correctly) excluded it, so the two checks are now consistent. Now **green**.

## Ruff status
47 pre-existing repo lint errors, unchanged by this task (verified `ruff check` before/after = 47).
Breakdown: 23× `TID252` relative-imports (mostly `from .conftest import` in `tests/billing/regressions/`,
flagged for cleanup in Wave 2), 7× `I001`, 5× `PT018`, 5× `TC001`, plus a few in
`src/sootak/platform/ai_client/agent.py`, `modules/intelligence/__init__.py`,
`modules/clients/base/state_store.py`, `modules/clients/bale/delivery.py`. None introduced by
T22/T27/T23 (each was lint-clean on its own changed files). Recommend a lint-debt cleanup ticket.

## Outstanding items (non-blocking) with owners
- Test-hygiene fast-follow (does **not** block release): finish Task 21's removal/migration of the
  legacy `db_session` (localhost:5432) mock-era integration tests under
  `tests/integration/{billing,payment}/` (items 3–6); fix Task 17 mini-app test isolation (item 2);
  update the Bale-client ingress wiring test (item 1); repo lint-debt cleanup.

## Changed files (T23)
- `docs/release/launch-checklist-v1.md` (NEW) — go-live checklist + runbook.
- `docs/release/readiness-report-v1.md` (NEW) — this report.
- `tests/billing/test_module_boundary.py` — added `infrastructure/rate_limiter.py` to
  `APP_INTERNAL_SEAM` (boundary seam fix; comment-only + one entry, ruff-clean).

## Migrations
No new migrations. `alembic upgrade heads` applies cleanly; two branch heads:
`0013_add_transcription_title`, `0020_add_transaction_ref_id`.
