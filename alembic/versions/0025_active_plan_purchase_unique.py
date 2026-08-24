"""Prevent duplicate live subscription checkouts per (user, plan).

Revision ID: 0025_active_plan_purchase_unique
Revises: 0024_usage_cost
Create Date: 2026-08-24

Two concurrent purchase initiations could previously create two payable
invoices for the same plan; paying both double-charged the user (the
application-level "pending purchase" check is TOCTOU-racy). This migration adds
a partial unique index enforcing at most one INITIATED/PENDING subscription
transaction per (user_id, plan_id). Completed/failed/refunded rows and top-ups
are unaffected.
"""

from collections.abc import Sequence

from alembic import op


revision: str = "0025_active_plan_purchase_unique"
down_revision: str | None = "0024_usage_cost"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "uq_transactions_active_plan_purchase",
        "transactions",
        ["user_id", "plan_id"],
        unique=True,
        postgresql_where="type = 'subscription' AND status IN ('initiated', 'pending')",
    )


def downgrade() -> None:
    op.drop_index("uq_transactions_active_plan_purchase", table_name="transactions")
