# Billing module migration namespace

This directory is the billing module's **own** Alembic migration namespace. It is
independent of the host application's `alembic/` history and targets the
module-local metadata `sootak.modules.billing.infrastructure.base.BillingBase`.

It exists so the module can *carry and apply its own schema* when reused in
another project (spec Req 9.3), without touching — or being touched by — the host
app's `alembic upgrade heads`.

## Apply the billing schema to a database

```bash
# Point Alembic at this env + versions and provide a DB URL.
BILLING_DATABASE_URL='postgresql+asyncpg://user:pass@localhost:5432/mydb' \
  alembic \
    -c /dev/null \
    -x '' \
    revision_range \
    upgrade billing@head
```

Because there is no `alembic.ini` shipped here, the recommended way is to drive
it programmatically (this is exactly what the test-suite standalone harness
does):

```python
from alembic.config import Config
from alembic import command

cfg = Config()
cfg.set_main_option("script_location", "sootak/modules/billing/migrations")
cfg.set_main_option("sqlalchemy.url", "postgresql+asyncpg://user:pass@host/db")
command.upgrade(cfg, "heads")   # or "billing@head"
```

## Notes

- `env.py` reads the DB URL from `sqlalchemy.url` (config) or the
  `BILLING_DATABASE_URL` environment variable. It imports **only** billing code.
- `versions/0001_billing_initial.py` builds every billing table from
  `BillingBase.metadata` and carries the `billing` branch label.
- Billing tables use `user_id` / `transcription_id` as **opaque external ids**
  (no cross-module foreign keys), so the schema is self-contained.
- The host app's existing `alembic/versions/*` continue to own the production
  billing tables — this namespace is additive and does not alter that history.
