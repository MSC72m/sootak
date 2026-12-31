"""billing initial schema (module-local namespace)

Creates the full billing schema from the module-local ``BillingBase.metadata``:
``plans``, ``subscriptions``, ``credit_balances``, ``credit_ledger``,
``credit_expirations``, ``credit_reservations``, ``transactions`` (plus the
co-located ``auth_tokens`` / ``usage_events`` legacy tables).

This is the **root** of the billing module's own migration history. It carries
the ``billing`` branch label so a host project can address it as ``billing@head``
if it merges this namespace into a shared Alembic environment. When run through
the module's own env (``sootak/modules/billing/migrations/env.py``) it is a
standalone history with its own ``alembic_version`` table.

The billing tables reference ``user_id`` / ``transcription_id`` as opaque
external identifiers (no cross-module ``ForeignKey``), so this migration applies
cleanly to an empty database without the host's ``users`` / ``transcriptions``
tables. A host that wants referential integrity adds those FKs in its own layer.

Revision ID: billing_0001
Revises:
Create Date: 2026-07-19

"""

from collections.abc import Sequence

from alembic import op

from sootak.modules.billing.infrastructure import models as _billing_models  # noqa: F401
from sootak.modules.billing.infrastructure.base import BillingBase


# revision identifiers, used by Alembic.
revision: str = "billing_0001"
down_revision: str | None = None
branch_labels: Sequence[str] | None = ("billing",)
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    """Create every billing table from the module-local metadata."""
    bind = op.get_bind()
    BillingBase.metadata.create_all(bind=bind)


def downgrade() -> None:
    """Drop every billing table owned by the module-local metadata."""
    bind = op.get_bind()
    BillingBase.metadata.drop_all(bind=bind)
