# Module: Billing

## Responsibility

Owns user plans, subscriptions, credits, transactions, payment initiation, and usage metering.

It also provides entitlement checks that can gate transcription and future AI features.

The module is **self-contained and reusable** (spec Req 9): it reaches every external dependency
through injected ports, carries its own migration namespace, and enforces its boundary with an
automated check. See `docs/billing/reuse-guide.md` for dropping it into another project.

## Non-responsibilities

- raw transcription processing
- transcript post-processing logic itself
- Bale chat UX beyond exposing data needed by chat commands
- mini app rendering logic

## Public API (import only from the package root)

Consume the module **only** through `sootak.modules.billing` (the curated `__all__`). Do not deep-import
`sootak.modules.billing.application.*` / `domain.*` / `infrastructure.*` — that internal layout is not a
contract. `workers/*` are composition/wiring registered by the host and are intentionally **not**
exported.

```python
from sootak.modules.billing import (
    # Services (primary entrypoints)
    BillingService, PaymentService, EntitlementService,
    # Entities / value objects
    CreditBalance, Plan, Subscription, Transaction, CreditLedgerEntry,
    CreditExpiration, CreditReservation, Price, CreditAmount, ExpirationPolicy,
    # Enums
    AIFeatureType, CreditSource, DeductionReason, PaymentMethod, PlanTier,
    ReservationState, SubscriptionStatus, TransactionStatus, TransactionType,
    # Events
    CreditAdded, CreditDeducted, LowBalanceDetected, SubscriptionCreated,
    SubscriptionExpired, TransactionCompleted, CreditsExpiring,
    UsageEventProcessed, PaymentInitiated, PaymentFailed, WelcomeCreditsGranted,
    DomainEvent,
    # Ports (the injection contract) + config DTO + payment DTOs
    SettingsPort, ClockPort, IdGeneratorPort, IdentityPort, UnitOfWork,
    EventPublisherPort, NotifierPort, PaymentGatewayPort, BillingConfig,
    PaymentInitiationRequest, PaymentInitiationResult,
    PaymentVerificationRequest, PaymentVerificationResult,
    PaymentCallbackRequest, PaymentCallbackResult,
    # Backward-compatible default port adapters
    SystemClock, UuidIdGenerator, UserIdIdentity, default_billing_config,
    # Errors
    InsufficientCreditsError, EntitlementError, FeatureNotAvailableError,
    RateLimitExceededError, PaymentGatewayError,
    # Migration namespace / schema
    BillingBase, BILLING_METADATA,
)
```

## Ports and how to wire them

All external dependencies are injected as ports (`domain/ports.py`). Concrete adapters live in the
**host composition root** (for this app: `sootak.platform.container.billing_adapters`), never inside
billing. Every port has a backward-compatible default so existing call sites that pass only a
`session` keep working.

| Port | Purpose | Default adapter |
|------|---------|-----------------|
| `SettingsPort` (`BillingConfig`) | typed billing config (costs, thresholds, expiry, zarinpal_*) | `default_billing_config()` (bridges the app `Settings`) |
| `ClockPort` | tz-aware UTC "now" (deterministic under test) | `SystemClock` |
| `IdGeneratorPort` | prefixed id generation | `UuidIdGenerator` |
| `IdentityPort` | resolve `user_id` → delivery/chat address | `UserIdIdentity` (`chat_id == user_id`) |
| `EventPublisherPort` | publish `CreditAdded`/`CreditDeducted`/… | injected (no-op if omitted) |
| `NotifierPort` | deliver a message to a chat address | injected by host |
| `PaymentGatewayPort` | Zarinpal / Bale wallet transport | concrete adapters injected by host |
| `UnitOfWork` | commit/rollback contract; billing already receives its `AsyncSession` per call | the injected session |

```python
# Construct with only a session (defaults apply — backward compatible):
service = BillingService(session)

# Or inject explicit adapters (reuse / tests):
service = BillingService(
    session,
    event_publisher=my_publisher,
    config=BillingConfig(billing_transcription_cost_per_minute=10, ...),
    clock=my_clock,
    id_generator=my_id_gen,
)
```

## Migration namespace

Billing owns its own declarative metadata `BillingBase` (`infrastructure/base.py`) and ships a
self-contained Alembic namespace at `sootak/modules/billing/migrations` (branch label `billing`).
Billing tables reference `user_id` / `transcription_id` as **opaque external ids** (no cross-module
foreign keys), so `BillingBase.metadata` / the module migration can be applied to an empty database.
The host app's `alembic/` history is unchanged and still owns the production billing tables, so
`alembic upgrade heads` is unaffected. See `migrations/README.md`.

## Boundary check

`billing` must not import a sibling feature module (`auth`/`clients`/`transcription`/`intelligence`),
and its core (`domain` + `application` + pure `infrastructure`) must not import app internals
(`sootak.common`/`sootak.platform`). Enforced by:

- `tests/billing/test_module_boundary.py` — runs under `uv run pytest -m billing` (source of truth);
- an `import-linter` contract in `pyproject.toml` — `PYTHONPATH=src uv run lint-imports`.

## Domain Concepts

`Plan`, `Subscription`, `CreditBalance`, `Transaction`, `CreditLedgerEntry`, `CreditExpiration`,
`CreditReservation`, AI feature costs and usage event types.

## Invariants

- credits cannot be deducted or reserved beyond available balance
- ledger/transaction history must remain auditable
- transaction status changes must be explicit
- payment completion must not double-credit a user
- entitlement logic should remain separate from payment transport details

## Side Effects

- updates credit balances and subscriptions
- creates transactions and ledger entries
- records usage history for transcription and future AI features
- initiates external payment provider flows (through `PaymentGatewayPort`)

## Failure Modes

- insufficient credits (`InsufficientCreditsError`)
- provider initiation or callback failure (`PaymentGatewayError`)
- duplicate transaction completion (idempotent — no double credit)
- plan lookup missing or inactive
- feature not entitled / rate limited (`FeatureNotAvailableError`, `RateLimitExceededError`)

## Testing Strategy

- unit/behavior tests for credit add/deduct/reserve/release on the real Docker-backed Postgres
- integration tests for transaction lifecycle and subscription activation
- callback/payment adapter tests for idempotent completion
- `test_injected_ports_isolation.py` — services run on injected fakes with app globals forbidden
- `test_standalone_reuse.py` — public API + fakes exercised against the module's own migration schema
- `test_module_boundary.py` — the automated boundary contract

## Common Pitfalls

- mixing payment transport details into core balance logic
- allowing duplicate callback completion to double-apply credits
- deep-importing internal layers instead of the package root public API
- adding a `sootak.common` / `sootak.platform` / sibling-module import into the core (boundary break)
