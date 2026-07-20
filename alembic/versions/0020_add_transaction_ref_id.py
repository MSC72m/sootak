"""add transactions.ref_id column (Zarinpal gateway reference id)

Persists the gateway-issued receipt/reference id (e.g. Zarinpal verify
``ref_id``) as a first-class column on ``transactions`` so receipts and
reconciliation can surface it, instead of it surviving only inside the
``payment_gateway_response`` JSON blob.

Task 11 (Req 6.5) — fixes BUG-14 (Zarinpal ref_id not persisted to a dedicated
column). See docs/billing/bug-inventory-v1.md.

Revision ID: 0020_add_transaction_ref_id
Revises: 0019_credit_reservations
Create Date: 2026-07-19
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0020_add_transaction_ref_id"
down_revision: str | None = "0019_credit_reservations"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transactions",
        sa.Column("ref_id", sa.Text(), nullable=True),
    )
    op.create_index("idx_transactions_ref_id", "transactions", ["ref_id"])


def downgrade() -> None:
    op.drop_index("idx_transactions_ref_id", table_name="transactions")
    op.drop_column("transactions", "ref_id")
