# Billing Decoupling Plan v1 (Task 5 / Req 9)

> **Status: historical.** Written during the billing overhaul; the listed bugs/plans have been implemented and regression-tested (see `tests/billing/regressions/`). Kept for provenance — not current-state guidance.


Wave-0 boundary audit for the Production Readiness & Billing Overhaul spec.

**Scope:** READ-ONLY audit. No code changed. Enumerates every external dependency the
`sootak.modules.billing` package reaches into that would prevent copy-paste reuse in another
project, maps each to a target injected port, proposes the module public API surface, and defines
the migration-namespace isolation approach.

**Method:** static import/usage sweep of `src/sootak/modules/billing/**/*.py` (grep + AST review of
imports, `get_settings()`/`new_id()`/`datetime.now`/`get_async_session`/`Base`/cross-module/queue
references). Intra-package imports (`sootak.modules.billing.*`) are NOT coupling — they stay.

---

## 0. Headline Result

- **8 distinct external coupling points** (dependency types) that break reuse.
- Spread across **19 forbidden import sites** + **~23 direct-clock call sites** (7 files) +
  **3 taskiq-bound workers**.
- **1 hard Req-9.1 violation:** billing imports another feature module
  (`sootak.modules.clients.bale`).
- Target port set: **7 injected ports** (`SettingsPort`, `ClockPort`, `IdGeneratorPort`,
  `UnitOfWork/SessionPort`, `EventPublisherPort`, `NotifierPort`, `IdentityPort`) plus the
  **already-present** `PaymentGatewayPort`.

Distinct coupling points (the number to report): **8**.

| # | Coupling point | Kind | Target port |
|---|----------------|------|-------------|
| 1 | `sootak.common.config.get_settings` | shared config | `SettingsPort` |
| 2 | `sootak.common.ids.new_id` | shared id gen | `IdGeneratorPort` |
| 3 | `sootak.platform.db.session.get_async_session` | shared session factory | `UnitOfWork/SessionPort` |
| 4 | `sootak.platform.db.base.Base` | shared ORM metadata | `UnitOfWork/SessionPort` + migration namespace |
| 5 | `sootak.modules.clients.bale.service.BaleAdapterService` | **cross feature module** | `NotifierPort` |
| 6 | `aiogram.Bot` / `aiogram.types` (transport in infra) | third-party transport | `NotifierPort` |
| 7 | `datetime.now(UTC)` / `datetime.utcnow()` | wall-clock | `ClockPort` |
| 8 | `taskiq` DI + discarded domain events (`# TODO: publish`) | broker/eventing | `EventPublisherPort` (+ latent `IdentityPort`) |

---

## 1. Every Offending Import / Usage (file:line)

Paths are relative to `src/sootak/modules/billing/`.

### 1.1 `get_settings` — shared config (→ SettingsPort)  [8 import sites]

| File:line (import) | Usage sites |
|---|---|
| `application/services.py:9` | `services.py:30` (`self._settings = get_settings()`) |
| `application/payment_service.py:9` | `payment_service.py:55` |
| `application/entitlement_service.py:8` | `entitlement_service.py:66` |
| `infrastructure/payment_adapters.py:9` | `payment_adapters.py:27, 257` |
| `workers/scheduled_jobs.py:10` | `scheduled_jobs.py:36, 85, 165, 242` |
| `workers/usage_worker.py:9` | `usage_worker.py:38` |
| `workers/payment_worker.py:9` | `payment_worker.py:33` |
| `workers/notification_worker.py:10` | `notification_worker.py:57, 138` |

Concrete settings fields billing reads (these become the `SettingsPort` contract):
`billing_enabled`, `billing_transcription_cost_per_minute`, `billing_low_balance_threshold`,
`billing_welcome_credits`, `billing_welcome_credits_expire_days`, `billing_topup_credits_expire_days`,
`billing_ai_summary_cost`, `billing_ai_translation_cost`, `billing_ai_tasks_cost`,
`billing_subscription_grace_period_days`, `zarinpal_merchant_id`, `zarinpal_sandbox`,
`zarinpal_callback_url`, `bale_payment_provider_token`.
(Refs: `services.py:42,254,258,275,279,303,304,320,327-329`;
`entitlement_service.py:85,145-147,157`; `scheduled_jobs.py:38,87,105,167,244`;
`payment_adapters.py:29,30,258`; `payment_service.py:120,198,537`.)

### 1.2 `new_id` — shared id generator (→ IdGeneratorPort)  [3 import sites]

| File:line (import) | Usage sites |
|---|---|
| `application/services.py:10` | `services.py:86, 100, 156, 283` (`new_id('add'|'evt')`) |
| `application/payment_service.py:10` | `payment_service.py:105, 186, 371, 603` (`new_id('txn'|'sub')`) |
| `infrastructure/repositories.py:10` | `repositories.py:110, 111, 127, 182` (`new_id('cld'|'idem'|'exp')`) |

### 1.3 `get_async_session` — shared session factory (→ UnitOfWork/SessionPort)  [4 import sites]

| File:line (import) | Usage (taskiq DI) |
|---|---|
| `workers/scheduled_jobs.py:20` | injected via `TaskiqDepends(get_async_session)` |
| `workers/usage_worker.py:11` | `usage_worker.py:19` |
| `workers/notification_worker.py:12` | `notification_worker.py:42, 123` |
| `workers/payment_worker.py:11` | `payment_worker.py:19` |

### 1.4 `Base` — shared ORM declarative metadata (→ UnitOfWork/SessionPort + migration namespace)  [1 import site]

| File:line | Note |
|---|---|
| `infrastructure/models.py:20` | `from sootak.platform.db.base import Base` — all billing tables register on the **shared** `Base.metadata`, entangling billing schema with the app-wide Alembic namespace (see §4). |

### 1.5 Cross-feature-module import — **Req 9.1 violation** (→ NotifierPort)  [1 import site]

| File:line | Usage |
|---|---|
| `workers/notification_worker.py:11` | `from sootak.modules.clients.bale.service import BaleAdapterService`; instantiated `notification_worker.py:85, 171`; `adapter.delivery.send_message(...)` at `94, 199`. Billing directly drives another feature module's transport. |

### 1.6 Third-party transport in infra (→ NotifierPort)  [2 import sites]

| File:line | Usage |
|---|---|
| `infrastructure/payment_adapters.py:6` | `from aiogram import Bot` — Bale-wallet adapter holds a `Bot`; `send_invoice` at `292, 427`. |
| `infrastructure/payment_adapters.py:423` | inline `from aiogram.types import LabeledPrice`. |

### 1.7 Direct wall-clock (→ ClockPort)  [~23 call sites, 7 files]

| File | Lines |
|---|---|
| `domain/entities.py` | `46, 47, 78, 79, 89` (`datetime.now(UTC)`) |
| `domain/events.py` | `15` (default timestamp) |
| `application/services.py` | `83` |
| `application/payment_service.py` | `572, 593, 595, 606, 613` |
| `infrastructure/repositories.py` | `104, 176, 321, 386, 393` |
| `workers/scheduled_jobs.py` | `50, 99, 108, 121, 177` (`datetime.utcnow()`) |
| `workers/notification_worker.py` | `31, 37` (`datetime.utcnow()`) |

Note: Req 3.5 explicitly requires expiration time to come from an injected clock; the two
`datetime.utcnow()` sites in `scheduled_jobs.py:50,99,121,177` are the expiry-critical ones. Mixed
`now(UTC)` / naive `utcnow()` usage is also a latent bug.

### 1.8 Broker / eventing coupling (→ EventPublisherPort) + latent IdentityPort  [3 workers + 4 TODOs]

| File:line | Issue |
|---|---|
| `workers/notification_worker.py:8`, `usage_worker.py:7`, `payment_worker.py:7` | `from taskiq import TaskiqDepends` — billing workers are bound to the app's taskiq DI + broker registration. |
| `application/services.py:293` | `# TODO: Publish event to notification queue` — `CreditAdded/CreditDeducted/LowBalanceDetected` events are constructed then discarded (no publisher port). |
| `workers/usage_worker.py:96` | `# TODO: Publish to notification queue` |
| `workers/scheduled_jobs.py:190, 211` | `# TODO: Publish to notification queue` |
| `workers/notification_worker.py:82` | `chat_id = user_id` — hardcoded assumption that a billing `user_id` equals a Bale chat id. This is the **IdentityPort** gap: billing must resolve `user_id → delivery address` through an injected identity/notifier port, not assume equality. |

**Not coupling (leave as-is):** `sqlalchemy` (persistence contract, allowed in infra), `httpx`
(Zarinpal adapter transport, allowed in infra), stdlib, and all `sootak.modules.billing.*`
intra-package imports.

---

## 2. Dependency → Port Mapping (target injected port set)

Concrete adapters live in the **app composition root** (`sootak.platform.container` or app startup),
never inside `billing`. `PaymentGatewayPort` already exists at `domain/ports.py` and stays.

| Port | Replaces | Proposed protocol (sketch) |
|---|---|---|
| `SettingsPort` | `get_settings()` + `settings.*` field reads | `class BillingSettingsPort(Protocol)` exposing the typed fields listed in §1.1 (costs, thresholds, welcome/topup expiry, grace period, zarinpal_*, bale_payment_provider_token). Pass a frozen `BillingConfig` DTO instead of the global `Settings`. |
| `ClockPort` | `datetime.now(UTC)` / `datetime.utcnow()` | `class ClockPort(Protocol): def now(self) -> datetime: ...` (tz-aware UTC). Domain entity defaults take an injected clock or accept `created_at` explicitly. |
| `IdGeneratorPort` | `new_id(prefix)` | `class IdGeneratorPort(Protocol): def new_id(self, prefix: str) -> str: ...` |
| `UnitOfWork` / `SessionPort` | `get_async_session`, `AsyncSession` wiring, `Base` metadata, `TaskiqDepends(get_async_session)` | `class UnitOfWork(Protocol)` yielding a session/repositories and owning commit/rollback (`async with uow: ...`). Billing owns its own `MetaData`/declarative base (see §4). Workers receive the UoW from the composition root instead of `TaskiqDepends`. |
| `EventPublisherPort` | discarded domain events (`# TODO publish`), taskiq broker | `class EventPublisherPort(Protocol): async def publish(self, event: BillingEvent) -> None: ...` — services publish `CreditAdded/CreditDeducted/LowBalanceDetected`; a thin app adapter forwards to taskiq/broker. |
| `NotifierPort` | `BaleAdapterService` (cross-module) + `aiogram.Bot` invoice/send | `class NotifierPort(Protocol): async def notify(self, user_id: str, message: Notification) -> None; async def send_invoice(...) -> None`. Bale/aiogram concrete adapter lives outside billing. |
| `IdentityPort` | `chat_id = user_id` assumption (`notification_worker.py:82`) + "user identity from auth layer" (MODULE.md) | `class IdentityPort(Protocol): async def resolve_delivery_target(self, user_id: str) -> DeliveryTarget: ...` (maps billing user → chat/notification address). |
| `PaymentGatewayPort` *(exists)* | already abstracted in `domain/ports.py` | keep; concrete Zarinpal/Bale adapters injected. |

---

## 3. Proposed Public API Surface (`sootak.modules.billing.__init__`)

Today `__init__.py` exports **nothing** (docstring only). Callers deep-import
`sootak.modules.billing.application.services`, etc. Target: a curated, stable `__all__` so the module
is consumed only through its top-level package.

```python
# sootak/modules/billing/__init__.py  (proposed)

# --- Application services (primary entrypoints) ---
from .application.services import BillingService
from .application.payment_service import PaymentService
from .application.entitlement_service import EntitlementService

# --- Domain DTOs / entities exposed to callers ---
from .domain.entities import (
    CreditBalance, Plan, Subscription, Transaction, CreditLedgerEntry,
)
from .domain.value_objects import Price
from .domain.enums import (
    CreditSource, DeductionReason, SubscriptionStatus, AIFeatureType,
    TransactionStatus,
)
from .domain.events import CreditAdded, CreditDeducted, LowBalanceDetected

# --- Ports (the injection contract callers must satisfy) ---
from .domain.ports import (
    SettingsPort, ClockPort, IdGeneratorPort, UnitOfWork,
    EventPublisherPort, NotifierPort, IdentityPort,
    PaymentGatewayPort,
    # + existing payment DTOs already in ports.py:
    PaymentInitiationRequest, PaymentInitiationResult,
    PaymentVerificationRequest, PaymentVerificationResult,
    PaymentCallbackRequest, PaymentCallbackResult,
)

# --- Errors (structured, catchable by callers) ---
from .domain.entities import InsufficientCreditsError
from .application.entitlement_service import (
    EntitlementError, FeatureNotAvailableError, RateLimitExceededError,
)
from .infrastructure.payment_gateway import PaymentGatewayError

__all__ = [
    "BillingService", "PaymentService", "EntitlementService",
    "CreditBalance", "Plan", "Subscription", "Transaction", "CreditLedgerEntry", "Price",
    "CreditSource", "DeductionReason", "SubscriptionStatus", "AIFeatureType", "TransactionStatus",
    "CreditAdded", "CreditDeducted", "LowBalanceDetected",
    "SettingsPort", "ClockPort", "IdGeneratorPort", "UnitOfWork",
    "EventPublisherPort", "NotifierPort", "IdentityPort", "PaymentGatewayPort",
    "PaymentInitiationRequest", "PaymentInitiationResult",
    "PaymentVerificationRequest", "PaymentVerificationResult",
    "PaymentCallbackRequest", "PaymentCallbackResult",
    "InsufficientCreditsError", "EntitlementError", "FeatureNotAvailableError",
    "RateLimitExceededError", "PaymentGatewayError",
]
```

Notes / current gaps this API resolves:
- Error classes currently live in three places (`domain/entities.py:18`,
  `entitlement_service.py:21,30,44`, `payment_gateway.py:105`). Re-export them from the package root
  so callers never import internal paths. Consider consolidating into a `billing/errors.py` during
  Task 19.
- The seven new ports (`SettingsPort`…`IdentityPort`) do not exist yet — only `PaymentGatewayPort`
  and its DTOs are present in `domain/ports.py`. Task 18 adds them; this API is the target shape.
- Workers (`workers/*.py`) are **composition/wiring**, not public API — they should be registered by
  the app, receiving services + UoW from the container, and are excluded from `__all__`.

---

## 4. Migration-Namespace Isolation Approach

**Problem:** `infrastructure/models.py:20` binds all billing tables to the app-wide
`sootak.platform.db.base.Base`. The single Alembic env (`alembic/env.py`) uses `Base.metadata` as
`target_metadata` and imports transcription + intelligence models (but not billing) — so billing
schema is implicitly entangled with the shared metadata and a single global migration history. That
blocks copy-paste extraction.

**Target (aligned with design §4.2 / §5, Req 9.3):**

1. **Own declarative base + MetaData.** Introduce `billing/infrastructure/base.py` with a
   billing-local `BillingBase = declarative_base(metadata=MetaData(schema="billing"))` (or a naming
   convention/prefix if a dedicated PG schema is undesirable). All billing models inherit from
   `BillingBase`, not the shared `Base`. This gives billing a self-contained metadata object that can
   be migrated independently.

2. **Dedicated migration namespace.** Give billing its own Alembic version location, e.g.
   `alembic/versions_billing/` registered via `version_locations` / a branch label
   (`billing@head`), OR a standalone `billing/migrations/` directory the module ships with. The
   billing env targets only `BillingBase.metadata`. Because there is no production data to preserve
   (Req: schema may be freely reset), the billing tables (`credit_balances`, `credit_ledger`,
   `credit_expirations`, `transactions`, new `credit_reservations`, `plans`, `subscriptions`) can be
   dropped/recreated cleanly under this namespace.

3. **Schema/prefix separation.** Use a PostgreSQL `billing` schema (preferred) or a `billing_` table
   prefix so a target project can adopt the module without table-name collisions.

4. **Composition-root registration.** The app's `alembic/env.py` imports and includes
   `BillingBase.metadata` alongside the app metadata (multi-metadata `target_metadata` list) only in
   the host project; the module itself does not depend on the app env. Extraction = copy `billing/`
   + its `migrations/` + satisfy the seven ports.

5. **Boundary check (Req 9.4, Task 19).** No import-linter/tach/grimp config exists today
   (verified: no matches in `pyproject.toml`). Add an import-linter "forbidden" contract:
   `sootak.modules.billing` may import stdlib, its own package, declared ports, and approved infra
   libs (`sqlalchemy`, `httpx`) — but **not** `sootak.common.*`, `sootak.platform.*`, or any other
   `sootak.modules.*`. A CI/test asserts the contract fails on violation (would currently fail on the
   19 import sites above).

---

## 5. Summary for Orchestrator

- **Distinct coupling points: 8** (see §0 table) — the number to report.
- Materialized as **19 forbidden import sites**, **~23 direct-clock call sites** across 7 files, and
  **3 taskiq-bound workers**; plus **1 cross-module import** (`sootak.modules.clients.bale`) that is
  a direct Req-9.1 violation and **1 latent identity coupling** (`chat_id = user_id`).
- Target port set defined: `SettingsPort`, `ClockPort`, `IdGeneratorPort`, `UnitOfWork/SessionPort`,
  `EventPublisherPort`, `NotifierPort`, `IdentityPort` (+ existing `PaymentGatewayPort`).
- Public API surface proposed (§3); migration-namespace isolation approach defined (§4).
- **Feeds:** Task 18 (extract ports), Task 19 (public API + migration namespace + import-linter
  boundary check + reuse guide).
- **Blockers:** none. Read-only audit complete; no code changed.
