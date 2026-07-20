"""credit reservations table (pre-paid reserve -> settle -> release lifecycle)

Adds the ``credit_reservations`` table backing the pre-paid billing model: a
reservation holds credits against the available balance while a job is in
flight, then is either settled (actual cost deducted, remainder released) or
released (fully returned). The unique ``idempotency_key`` makes every
reserve/settle/release transition idempotent by reservation id.

Task 7 (Req 2) — reservation lifecycle. Fixes BUG-04 (reserve()/release()
never wired; reserved_credits never persisted). See
docs/billing/bug-inventory-v1.md.

Revision ID: 0019_credit_reservations
Revises: 0018_credit_balance_version
Create Date: 2026-07-19
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0019_credit_reservations"
down_revision: str | None = "0018_credit_balance_version"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "credit_reservations",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("amount_reserved", sa.Integer(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False, server_default="held"),
        sa.Column("reference_id", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("amount_reserved > 0", name="credit_reservations_amount_check"),
        sa.CheckConstraint(
            "state IN ('held', 'settled', 'released')",
            name="credit_reservations_state_check",
        ),
    )
    op.create_index(
        "idx_credit_reservations_idempotency",
        "credit_reservations",
        ["idempotency_key"],
        unique=True,
    )
    op.create_index(
        "idx_credit_reservations_user",
        "credit_reservations",
        ["user_id", "created_at"],
    )
    op.create_index(
        "idx_credit_reservations_reference",
        "credit_reservations",
        ["reference_id"],
    )


def downgrade() -> None:
    op.drop_index("idx_credit_reservations_reference", table_name="credit_reservations")
    op.drop_index("idx_credit_reservations_user", table_name="credit_reservations")
    op.drop_index("idx_credit_reservations_idempotency", table_name="credit_reservations")
    op.drop_table("credit_reservations")
