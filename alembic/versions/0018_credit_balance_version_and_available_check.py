"""credit balance optimistic-concurrency version + available-credits invariant

Adds a ``version`` column to ``credit_balances`` (optimistic-concurrency guard,
defense-in-depth alongside ``SELECT ... FOR UPDATE`` row locking) and a CHECK
constraint enforcing that available credits (``total_credits - reserved_credits``)
can never go negative.

Task 6 (Req 1) — atomic, concurrency-safe credit ledger + balance engine.
Fixes BUG-02 / BUG-22 (see docs/billing/bug-inventory-v1.md).

Revision ID: 0018_credit_balance_version
Revises: 0017_add_intelligence_tables
Create Date: 2026-07-19
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0018_credit_balance_version"
down_revision: str | None = "0017_add_intelligence_tables"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "credit_balances",
        sa.Column("version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        "credit_balances_available_check",
        "credit_balances",
        "total_credits - reserved_credits >= 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        "credit_balances_available_check", "credit_balances", type_="check"
    )
    op.drop_column("credit_balances", "version")
