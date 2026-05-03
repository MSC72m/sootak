"""extend users for billing

Revision ID: 0015_extend_users_for_billing
Revises: 0014_add_usage_events
Create Date: 2024-05-02
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0015_extend_users_for_billing"
down_revision: str | None = "0014_add_usage_events"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # Add welcome_credits_granted column
    op.add_column(
        'users',
        sa.Column('welcome_credits_granted', sa.Boolean(), server_default='false')
    )
    
    # Add current_plan_id foreign key to plans
    op.add_column(
        'users',
        sa.Column('current_plan_id', sa.Text(), nullable=True)
    )
    op.create_foreign_key(
        'fk_users_current_plan',
        'users',
        'plans',
        ['current_plan_id'],
        ['id']
    )


def downgrade() -> None:
    op.drop_constraint('fk_users_current_plan', 'users', type_='foreignkey')
    op.drop_column('users', 'current_plan_id')
    op.drop_column('users', 'welcome_credits_granted')
