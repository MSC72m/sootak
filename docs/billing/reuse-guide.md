# Billing module — reuse guide

How to drop `sootak.modules.billing` into another project as a self-contained,
credit-based billing/payments module. The module depends on **no** other feature
module and reaches every external dependency through injected ports (spec Req 9).

This guide covers the three things a host must provide: the **ports**, the
**migrations/schema**, and the **config**.

---

## 1. Copy the package

Copy `src/sootak/modules/billing/` into your project. Its only runtime
third-party dependencies are `sqlalchemy` (persistence), `httpx` (Zarinpal
transport, infra only) and `aiogram` (Bale invoice transport, infra only). The
pure core (`domain` + `application`) needs only `sqlalchemy` + stdlib.

Verify the boundary is intact after copying:

```bash
uv run pytest -m billing tests/billing/test_module_boundary.py
# and, optionally, the CI-grade contract:
PYTHONPATH=src uv run lint-imports
```

The module must not import any sibling feature module, and its core must not
import host internals. If your project renames the top-level package, update the
`root_package` / module paths in the `[tool.importlinter]` block and in
`tests/billing/test_module_boundary.py`.

---

## 2. Implement the ports

All ports live in `sootak.modules.billing.domain.ports` and are re-exported from
the package root. Each has a backward-compatible default, so you can adopt them
incrementally. Concrete adapters belong in **your** composition root, never in
`billing`.

| Port | You must provide | Default (if omitted) |
|------|------------------|----------------------|
| `SettingsPort` / `BillingConfig` | a `BillingConfig` with your costs/thresholds/expiry/gateway settings | `default_billing_config()` — bridges this app's `Settings`; **replace it** in a new project |
| `ClockPort` | `now() -> datetime` (tz-aware UTC) | `SystemClock` (real UTC clock) |
| `IdGeneratorPort` | `new_id(prefix) -> str` | `UuidIdGenerator` (`f"{prefix}_{uuid4().hex[:26]}"`) |
| `IdentityPort` | `resolve_delivery_target(user_id) -> str` (map user → chat/notification address) | `UserIdIdentity` (`chat_id == user_id`) |
| `EventPublisherPort` | `async publish(event)` — forward billing events to your bus | no publisher (events dropped) |
| `NotifierPort` | `async send_message(chat_id, text)` — your messaging transport | injected by host |
| `PaymentGatewayPort` | `initiate_payment` / `verify_payment` / `handle_callback` / `get_gateway_name` / `supports_pre_checkout` | this app's Zarinpal/Bale adapters |
| `UnitOfWork` | pass a SQLAlchemy `AsyncSession` per call; you own commit/rollback | the session you pass in |

Minimal wiring example:

```python
from sootak.modules.billing import (
    BillingService, PaymentService, BillingConfig,
)

config = BillingConfig(
    billing_enabled=True,
    billing_transcription_cost_per_minute=10,
    billing_low_balance_threshold=50,
    billing_welcome_credits=100,
    billing_welcome_credits_expire_days=30,
    billing_topup_credits_expire_days=365,
    billing_top_up_options={100: 12000, 500: 55000},
    zarinpal_merchant_id="...",
    zarinpal_sandbox=True,
    zarinpal_callback_url="https://yourapp/callback",
)

async with your_session_factory() as session:
    billing = BillingService(
        session,
        event_publisher=your_publisher,   # implements EventPublisherPort
        config=config,
        clock=your_clock,                 # implements ClockPort
        id_generator=your_id_gen,         # implements IdGeneratorPort
    )
    await billing.add_credits(user_id="u1", amount=100,
                              source=CreditSource.TOP_UP, idempotency_key="k1")

    payments = PaymentService(
        session,
        payment_gateways={"zarinpal": your_gateway},  # implements PaymentGatewayPort
        config=config, clock=your_clock, id_generator=your_id_gen,
        event_publisher=your_publisher,
    )
```

A working, dependency-free example (public API + fakes only) is in
`tests/billing/test_standalone_reuse.py`.

---

## 3. Create the schema (migrations)

Billing owns a dedicated declarative metadata `BillingBase`
(`infrastructure/base.py`) and ships its own Alembic namespace at
`sootak/modules/billing/migrations` (branch label `billing`). Billing tables use
`user_id` / `transcription_id` as **opaque external identifiers** — there is no
cross-module foreign key — so the schema is fully self-contained.

Pick one of:

**a) Apply the module's Alembic namespace** (recommended — versioned history):

```python
from alembic.config import Config
from alembic import command

cfg = Config()
cfg.set_main_option("script_location", "sootak/modules/billing/migrations")
cfg.set_main_option("sqlalchemy.url", "postgresql+asyncpg://user:pass@host/db")
command.upgrade(cfg, "heads")   # or "billing@head"
```

`env.py` also reads the URL from the `BILLING_DATABASE_URL` environment variable.

**b) `create_all` from the metadata** (quick start / tests):

```python
from sootak.modules.billing import BillingBase
async with engine.begin() as conn:
    await conn.run_sync(BillingBase.metadata.create_all)
```

**c) Merge into your app's Alembic** — if you run a single Alembic environment,
add `BillingBase.metadata` to your `target_metadata` list (see this repo's
`alembic/env.py` for the multi-metadata pattern) and let autogenerate manage it.

### Referential integrity (optional)

If you want DB-level foreign keys from billing's `user_id` to your `users` table
(or `transcription_id` to your transcriptions), add them in **your** migration
layer after both schemas exist. The module deliberately omits them so it can be
applied to an empty database. Tables owned by the module: `plans`,
`subscriptions`, `credit_balances`, `credit_ledger`, `credit_expirations`,
`credit_reservations`, `transactions` (plus the co-located legacy `auth_tokens` /
`usage_events`, which you can drop if your host owns auth/usage elsewhere).

---

## 4. Currency note

Prices/credits are stored in **Toman**; the Zarinpal/Bale gateways are billed in
**Rial** (`Toman × 10`). Conversion happens at the gateway adapter boundary — keep
it there, never in the core balance logic.

---

## 5. Checklist

- [ ] Package copied; `test_module_boundary.py` green; `lint-imports` green.
- [ ] `BillingConfig` populated (replace `default_billing_config`'s app bridge).
- [ ] `ClockPort` / `IdGeneratorPort` provided (or defaults accepted).
- [ ] `EventPublisherPort` / `NotifierPort` / `IdentityPort` wired to your bus/transport.
- [ ] `PaymentGatewayPort` adapter(s) implemented for your provider(s).
- [ ] Billing schema created via the module migration namespace or `create_all`.
- [ ] (Optional) host-side FKs added; (optional) module Alembic merged into your env.
