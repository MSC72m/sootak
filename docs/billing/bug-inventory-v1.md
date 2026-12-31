# Billing Bug & Gap Inventory v1 (Task 3 / Req 10.3)

> **Status: historical.** Written during the billing overhaul; the listed bugs/plans have been implemented and regression-tested (see `tests/billing/regressions/`). Kept for provenance — not current-state guidance.


Exhaustive, test-backed audit of the billing module and its call sites. This document is the
input to Wave 1–3 remediation. **No code was fixed in this task** — each confirmed defect has a
matching *red* regression test under `tests/billing/regressions/`.

## Scope audited

Source (all read in full):

- `src/sootak/modules/billing/domain/` (`entities.py`, `events.py`, `value_objects.py`, `ports.py`, `enums.py`)
- `src/sootak/modules/billing/application/` (`services.py`, `payment_service.py`, `entitlement_service.py`)
- `src/sootak/modules/billing/infrastructure/` (`repositories.py`, `models.py`, `payment_adapters.py`, `payment_gateway.py`)
- `src/sootak/modules/billing/workers/` (`usage_worker.py`, `payment_worker.py`, `scheduled_jobs.py`, `notification_worker.py`)

Call sites:

- `src/sootak/app/api/middleware/entitlement.py`
- `src/sootak/app/api/routers/miniapp_billing.py`
- `src/sootak/modules/clients/bale/worker_services.py` (welcome-credit grant), `commands/balance.py`
- `src/sootak/modules/transcription/application/worker_services.py` (usage-event emission)
- `src/sootak/modules/intelligence/application/worker_services.py` (AI-feature billing)
- `src/sootak/common/config.py` (billing/zarinpal settings)

## Severity legend

- **Critical** — money loss, double-charge, negative/incorrect balance, or broken payment credit.
- **High** — incorrect billing behavior, broken worker path, or missing safety control.
- **Medium** — correctness/observability gap that degrades trust but is not immediate money loss.

## Summary

**22 issues** found: **7 Critical**, **10 High**, **5 Medium**. All 8 "known" bugs from the spec
are confirmed (IDs annotated `[known: a–h]`).

| ID | Title | Severity | Target task | Regression test |
|----|-------|----------|-------------|-----------------|
| BUG-01 | FIFO expiration `not <Column>` always-false filter `[known: a]` | Critical | Task 8 | `test_fifo_expiration_filter.py` |
| BUG-02 | No row-lock/versioning + mid-op commits on balance RMW `[known: b]` | Critical | Task 6 | `test_balance_concurrency_locking.py` |
| BUG-03 | Non-atomic idempotency check-then-insert | High | Task 6 | `test_balance_concurrency_locking.py` |
| BUG-04 | `reserve()/release()` never wired; `reserved_credits` never persisted `[known: c]` | Critical | Task 7 | `test_reservation_lifecycle.py` |
| BUG-05 | Post-paid "accept billing loss" path in usage worker `[known: c]` | High | Task 14 | `test_reservation_lifecycle.py` |
| BUG-06 | AI-feature billing is post-paid deduct (no reserve/settle/release) | High | Task 15 | `test_reservation_lifecycle.py` |
| BUG-07 | Welcome-credit idempotency key random fallback → double grant `[known: d]` | Critical | Task 10 | `test_welcome_credit_idempotency.py` |
| BUG-08 | Welcome grant check-then-set race in Bale worker | High | Task 10 | `test_welcome_credit_idempotency.py` |
| BUG-09 | Domain events constructed then discarded (never published) `[known: e]` | High | Task 9 | `test_domain_events_published.py` |
| BUG-10 | Low-balance notification never delivered (TODO only) | Medium | Task 9 | `test_domain_events_published.py` |
| BUG-11 | Zarinpal sends Toman as `amount` (no ×10 Rial) `[known: f]` | Critical | Task 11 | `test_zarinpal_correctness.py` |
| BUG-12 | Zarinpal code 101 treated as failure `[known: f]` | Critical | Task 11 | `test_zarinpal_correctness.py` |
| BUG-13 | Zarinpal no amount verification vs gateway-reported amount `[known: f]` | High | Task 11 | `test_zarinpal_correctness.py` |
| BUG-14 | Zarinpal `ref_id` not persisted to a dedicated column `[known: f]` | Medium | Task 11 | `test_zarinpal_correctness.py` |
| BUG-15 | No concurrent-callback row lock; mid-op commits → double credit `[known: f]` | Critical | Task 12 | `test_payment_completion_concurrency.py` |
| BUG-16 | Hardcoded top-up prices `[known: g]` | High | Task 10 | `test_central_pricing.py` |
| BUG-17 | Rate-limit entitlement stub always allows `[known: h]` | High | Task 15 | `test_rate_limit_enforcement.py` |
| BUG-18 | `payment_worker` uses `credits_added.value` (int has no `.value`) → crash | High | Task 12 | `test_payment_completion_concurrency.py` |
| BUG-19 | `expire_credits_job` marks buckets expired but never reconciles balance/ledger | High | Task 8 | `test_fifo_expiration_filter.py` |
| BUG-20 | Transcription usage duration fabricated (`chunk_total * 25.0`) | Medium | Task 14 | `test_transcription_settlement_duration.py` |
| BUG-21 | Bale invoice currency/amount inconsistent with Zarinpal conversion | Medium | Task 13 | `test_bale_invoice_amount.py` |
| BUG-22 | FIFO desync: deduct reduces `total_credits` but never buckets (consequence of BUG-01) | High | Task 8 | `test_fifo_expiration_filter.py` |

---

## Detailed findings

### BUG-01 — FIFO expiration `not <Column>` always-false filter `[known: a]` — Critical

- **Location:** `src/sootak/modules/billing/infrastructure/repositories.py:207` (`_deduct_from_expirations`)
  and `:255` (`get_credit_expirations`).
- **Root cause:** The filter uses Python's `not CreditExpirationModel.is_expired`. `not` on a
  SQLAlchemy `InstrumentedAttribute` evaluates the column's truthiness in Python and yields the
  literal `False` (verified empirically: `not CreditExpirationModel.is_expired is False`, type
  `bool`). The `and_(...)` therefore becomes `... AND false AND ...`, which matches no rows. Correct
  form is `CreditExpirationModel.is_expired.is_(False)`.
- **Impact:** `get_credit_expirations` always returns `[]`; `_deduct_from_expirations` never draws
  down any bucket. FIFO expiration is completely non-functional — expired credits are never excluded
  and never consumed. (Req 3 fully broken.)

### BUG-22 — FIFO ledger/balance desync (consequence of BUG-01) — High

- **Location:** `repositories.py:138` (`deduct_credits`) + `:194` (`_deduct_from_expirations`).
- **Root cause:** `deduct_credits` decrements `total_credits` via `balance.deduct(amount)` but the
  paired `_deduct_from_expirations` never reduces any bucket (BUG-01). The expiration buckets and
  the balance diverge immediately after the first deduction.
- **Impact:** `sum(live expiration buckets) != total_credits` invariant is violated; expiry job
  will later "expire" credits that were already spent, double-counting the loss. (Req 1.5, Req 3.)

### BUG-02 — No row-lock/versioning + mid-operation commits on balance RMW `[known: b]` — Critical

- **Location:** `repositories.py:74` (`add_credits`), `:138` (`deduct_credits`). Balance is read via
  `get_credit_balance` → `session.get(...)` (no `with_for_update`), mutated in Python, then written
  with a plain `UPDATE ... SET total_credits=<computed>`. Each method calls `await
  self._session.commit()` mid-flow (`:135`, `:190`).
- **Root cause:** Classic read-modify-write with no `SELECT ... FOR UPDATE`, no optimistic `version`
  column, and no atomic conditional `UPDATE ... WHERE`. `CreditBalanceModel` has no `version` column.
- **Impact:** Concurrent deduct/add on the same balance lose updates; available balance can be driven
  negative despite the DB `CHECK` (because the computed value is written directly, and interleaved
  reads see stale totals). (Req 1.1–1.3.)

### BUG-03 — Non-atomic idempotency check-then-insert — High

- **Location:** `repositories.py:79-84` and `:145-151` (`event_already_processed` gate) plus
  `event_already_processed` at `:290`.
- **Root cause:** Idempotency is enforced by a `SELECT` on `idempotency_key` followed by a later
  `INSERT`. Two concurrent workers with the same key both pass the `SELECT` before either commits.
  The unique index (`idx_credit_ledger_idempotency`) will reject the second insert, but the code does
  not handle the resulting `IntegrityError`, so the second operation raises instead of returning the
  prior result idempotently.
- **Impact:** Duplicate usage/payment events under concurrency either double-apply (if the window is
  hit before the unique index bites) or crash the worker with an unhandled `IntegrityError`. (Req 1.4.)

### BUG-04 — `reserve()/release()` never wired; `reserved_credits` never persisted `[known: c]` — Critical

- **Location:** Domain methods `CreditBalance.reserve()` / `.release()` exist at
  `domain/entities.py:170` / `:186` but are **never called** anywhere (verified by repo-wide search:
  only `async_runtime.py` semaphore uses `.release`). `reserved_credits` is only ever written as `0`
  at creation (`repositories.py:59`) and read back (`:512`, `miniapp_billing.py:212`). There is no
  repository method and no `credit_reservations` table.
- **Root cause:** The reservation lifecycle described in the design (reserve→settle→release) was
  modeled in the domain but never implemented in the application/infrastructure layers.
- **Impact:** The live billing model is **post-paid** — service is consumed first, then deducted,
  and there is no way to reserve credits against an in-flight job. (Req 2 entirely unmet.)

### BUG-05 — Post-paid "accept billing loss" path in usage worker `[known: c]` — High

- **Location:** `workers/usage_worker.py:108-124` (`process_usage_event` exception handler).
- **Root cause:** On `InsufficientCreditsError` after a transcription has completed, the worker logs
  `"Transcription already completed — billing loss accepted."` and returns success without charging.
- **Impact:** Users can consume transcription they cannot pay for; the platform silently eats the
  cost. (Req 8.5 requires removing this path.)

### BUG-06 — AI-feature billing is post-paid deduct (no reserve/settle/release) — High

- **Location:** `src/sootak/modules/intelligence/application/worker_services.py:145`
  (`_bill_completed_run`).
- **Root cause:** AI features run first, then `deduct_credits` is called after completion. No
  reservation, no in-worker entitlement re-check, and on `InsufficientCreditsError` the run is marked
  failed *after* the LLM cost was already incurred.
- **Impact:** Same post-paid loss exposure as BUG-05 for summary/translation/tasks. (Req 8.4.)

### BUG-07 — Welcome-credit idempotency key random fallback → double grant `[known: d]` — Critical

- **Location:** `application/services.py:86` — `idempotency_key =
  f"credit_add:{user_id}:{source.value}:{transaction_id or new_id('add')}"`. For welcome credits
  `transaction_id` is `None` (`grant_welcome_credits` at `:295` passes `transaction_id=None`), so the
  key falls back to a fresh random id every call. Additional fallback at `repositories.py:111`
  (`idempotency_key or transaction_id or new_id("idem")`).
- **Root cause:** No stable per-user idempotency key for welcome grants.
- **Impact:** Two `grant_welcome_credits` calls for the same user produce two distinct ledger keys →
  credits granted twice. (Req 4.1.)

### BUG-08 — Welcome grant check-then-set race in Bale worker — High

- **Location:** `src/sootak/modules/clients/bale/worker_services.py:652`
  (`_grant_welcome_credits_if_needed`).
- **Root cause:** Reads `user.welcome_credits_granted`, grants, then sets the flag — with no row lock
  or unique constraint. Two concurrent `/start` updates both read `False`. Combined with BUG-07 (no
  stable idempotency key), both grants succeed.
- **Impact:** Double welcome grant on concurrent first interactions. (Req 4.1.)

### BUG-09 — Domain events constructed then discarded (never published) `[known: e]` — High

- **Location:** `application/services.py:99` (`CreditAdded`), `:155` (`CreditDeducted`), `:282`
  (`LowBalanceDetected`). Each event object is instantiated and immediately dropped; there is no
  `EventPublisherPort` and no publish call.
- **Root cause:** Events are built for their side effect of documentation only. No publisher wired.
- **Impact:** No downstream consumer (notifications, analytics, reconciliation) ever observes credit
  movements. (Req 5.1.)

### BUG-10 — Low-balance notification never delivered (TODO only) — Medium

- **Location:** `application/services.py:293` (`# TODO: Publish event to notification queue`) and
  `workers/usage_worker.py:99` (`# TODO: Publish to notification queue`). `notification_worker.py`
  exists but nothing enqueues to it from the deduction path.
- **Root cause:** Detection logs a warning but never enqueues a notification.
- **Impact:** Users never receive the low-balance Bale message; Req 5.2 (observable side effect) unmet.

### BUG-11 — Zarinpal sends Toman as `amount` (no ×10 Rial conversion) `[known: f]` — Critical

- **Location:** `infrastructure/payment_adapters.py` `request_payment` (`payload = {... "amount":
  amount ...}`) and `verify_payment_legacy` (`payload = {... "amount": amount ...}`). Amount is the
  stored Toman value; Zarinpal v4 expects **Rial** (Toman ×10).
- **Root cause:** No currency conversion at the gateway boundary.
- **Impact:** Charges are 10× too low (or verification amount mismatches), breaking every Zarinpal
  transaction. (Req 6.1.)

### BUG-12 — Zarinpal code 101 treated as failure `[known: f]` — Critical

- **Location:** `payment_adapters.py` `verify_payment_legacy` — only `code == 100` returns
  `verified=True`; every other code (including **101 = already verified**) returns
  `verified=False`.
- **Root cause:** Missing idempotent-success mapping for code 101.
- **Impact:** A second verify (retry / duplicate callback) of an already-paid authority is reported as
  a failure, marking a paid transaction FAILED and denying the user their credits. (Req 6.3.)

### BUG-13 — Zarinpal no amount verification vs gateway-reported amount `[known: f]` — High

- **Location:** `payment_service.py` `verify_zarinpal_callback` / `_complete_transaction`; adapter
  `verify_payment_legacy` ignores any gateway-reported amount.
- **Root cause:** Credits are added based on the stored transaction only; the gateway-reported paid
  amount is never compared to the expected amount before crediting.
- **Impact:** A tampered/mismatched callback can credit a plan the user did not fully pay for. (Req 6.4.)

### BUG-14 — Zarinpal `ref_id` not persisted to a dedicated column `[known: f]` — Medium

- **Location:** `infrastructure/models.py` `TransactionModel` (no `ref_id` column). The verify
  `ref_id` only survives inside the `payment_gateway_response` JSON blob passed to
  `_complete_transaction`.
- **Root cause:** No first-class `ref_id` field for reconciliation/receipts.
- **Impact:** Receipts (`miniapp_billing.get_receipt` uses `payment_gateway_id`, i.e. the authority,
  not the ref_id) and reconciliation cannot reliably surface the gateway receipt id. (Req 6.5.)

### BUG-15 — No concurrent-callback row lock; mid-op commits → double credit `[known: f]` — Critical

- **Location:** `payment_service.py` `verify_zarinpal_callback` and `handle_successful_payment`. Both
  read the transaction (`get_transaction[_by_gateway_id]`, no `FOR UPDATE`), check status in Python,
  then call `_complete_transaction`, which does multiple `update_transaction` calls each committing
  separately.
- **Root cause:** The "already completed?" check and the completion write are not a single locked
  atomic unit. Two concurrent callbacks for one authority both see PENDING and both credit.
- **Impact:** Duplicate callbacks (Zarinpal retries, user double-submits) double-credit the user.
  (Req 6.6, Req 4.3.)

### BUG-16 — Hardcoded top-up prices `[known: g]` — High

- **Location:** `payment_service.py:177` (`top_up_prices = {100: 12000, 500: 55000, 1000: 100000}`)
  and `app/api/routers/miniapp_billing.py` `get_plans` (`top_up_options = [... price_toman=12000
  ...]`). Two independent hardcoded copies.
- **Root cause:** No single pricing source; prices are literals in code.
- **Impact:** Price changes require code edits in ≥2 places and can silently diverge (display price ≠
  charged price). (Req 4.2.)

### BUG-17 — Rate-limit entitlement stub always allows `[known: h]` — High

- **Location:** `application/entitlement_service.py` `check_rate_limits` — `# TODO: Implement actual
  rate limit checking with Redis` and always returns `{"allowed": True, ...}`.
- **Root cause:** Rate limiting was never implemented; the method is a stub.
- **Impact:** Plan `requests_per_hour` / `concurrent_jobs` limits are unenforced; any user can exceed
  their plan. (Req 8.4 entitlement enforcement.)

### BUG-18 — `payment_worker` uses `credits_added.value` (int has no `.value`) → crash — High

- **Location:** `workers/payment_worker.py:73` and `:80` — `transaction.credits_added.value`.
  `Transaction.credits_added` is typed `int` (`domain/entities.py`), so `.value` raises
  `AttributeError`.
- **Root cause:** Leftover from a value-object refactor; `credits_added` is a plain `int`.
- **Impact:** The async payment-completion worker path raises after crediting, is retried, and can
  re-run `_complete_transaction` (compounding BUG-15). The success branch is effectively dead.
  (Req 6, Req 11.3.)

### BUG-19 — `expire_credits_job` marks buckets expired but never reconciles balance/ledger — High

- **Location:** `workers/scheduled_jobs.py` `expire_credits_job` — issues `UPDATE
  credit_expirations SET is_expired=true WHERE ...` only. It also uses `datetime.utcnow()` (naive)
  and no injected clock.
- **Root cause:** No compensating deduction of `total_credits` and no ledger entry when a bucket
  expires; time is not injected.
- **Impact:** Expired credits remain counted in `total_credits`/available balance; the ledger no
  longer reconciles with the balance; expiry is not deterministically testable. (Req 3.4, Req 3.5,
  Req 1.5.)

### BUG-20 — Transcription usage duration fabricated (`chunk_total * 25.0`) — Medium

- **Location:** `src/sootak/modules/transcription/application/worker_services.py:690`
  (`_emit_usage_event_for_completed_transcription`) — `estimated_duration_sec = chunk_total * 25.0`.
- **Root cause:** Actual chunk/transcription durations are available but a flat 25s/chunk estimate is
  used to compute the billable amount.
- **Impact:** Users are over/under-charged versus real audio duration; settlement (Req 8.2 "settle
  the actual duration-based cost") is inaccurate.

### BUG-21 — Bale invoice currency/amount inconsistent with Zarinpal conversion — Medium

- **Location:** `infrastructure/payment_adapters.py` `BaleWalletAdapter.send_invoice` — comment says
  "Bale uses Toman directly (no conversion needed)" and sends `LabeledPrice(amount=amount)` (Toman)
  with `currency="IRR"` (IRR = Rial). Zarinpal path (BUG-11) needs ×10, Bale path uses ×1, with no
  shared, documented convention.
- **Root cause:** Currency handling is duplicated and inconsistent across gateways; `IRR` label with
  a Toman magnitude is ambiguous.
- **Impact:** Invoice amount/currency correctness is unverified and diverges from the Zarinpal
  convention. (Req 7.3.)

---

## Notes on test harness dependency (Task 2)

At audit time the real Docker-backed Postgres (Task 2 harness) was **not reachable**
(`localhost:5432` refused). Per the task guidance, regression tests are written to be red now and
green after the fix:

- **DB-independent defects** (FIFO filter collapse, Zarinpal amount/×10, code 101, hardcoded prices,
  events-not-published, rate-limit stub, `payment_worker.value`, model column gaps) are asserted with
  fakes / model introspection / targeted source guards and are **reliably red** with no DB.
- **Concurrency / persistence invariants** (BUG-02, BUG-03, BUG-15, FIFO draw-down persistence) are
  written as real-DB behavior tests that **dynamically `xfail`** when the harness is unreachable and
  run as true red regressions once Task 2 is up (`TEST_DATABASE_URL`).
