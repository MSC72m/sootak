"""add billing tables

Revision ID: 0012_add_billing_tables
Revises: 0011_add_transcription_failure_metadata
Create Date: 2024-05-02 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '0012_add_billing_tables'
down_revision = '0011_add_transcription_failure_metadata'
branch_labels = None
depends_on = None


def upgrade():
    # Create plans table
    op.create_table(
        'plans',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('name_fa', sa.Text(), nullable=False),
        sa.Column('tier', sa.Text(), nullable=False),
        sa.Column('credits', sa.Integer(), nullable=False),
        sa.Column('price_toman', sa.Integer(), nullable=False),
        sa.Column('validity_period_days', sa.Integer(), nullable=True),
        sa.Column('features', postgresql.JSONB(), nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default='true'),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("tier IN ('basic', 'pro', 'enterprise')", name='plans_tier_check')
    )
    op.create_index('idx_plans_tier', 'plans', ['tier'])
    op.create_index('idx_plans_active', 'plans', ['is_active'])

    # Create subscriptions table
    op.create_table(
        'subscriptions',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('plan_id', sa.Text(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('started_at', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('expires_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('grace_period_until', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('canceled_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['plan_id'], ['plans.id']),
        sa.CheckConstraint(
            "status IN ('active', 'expired', 'grace_period', 'canceled')",
            name='subscriptions_status_check'
        )
    )
    op.create_index('idx_subscriptions_user', 'subscriptions', ['user_id', 'status'])
    op.create_index(
        'idx_subscriptions_expires',
        'subscriptions',
        ['expires_at'],
        postgresql_where=sa.text('expires_at IS NOT NULL')
    )
    op.create_index(
        'idx_subscriptions_grace',
        'subscriptions',
        ['grace_period_until'],
        postgresql_where=sa.text('grace_period_until IS NOT NULL')
    )

    # Create credit_balances table
    op.create_table(
        'credit_balances',
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('total_credits', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('reserved_credits', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('last_deduction_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('last_addition_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.PrimaryKeyConstraint('user_id'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.CheckConstraint('total_credits >= 0', name='credit_balances_total_check'),
        sa.CheckConstraint('reserved_credits >= 0', name='credit_balances_reserved_check')
    )
    op.create_index('idx_credit_balances_updated', 'credit_balances', ['updated_at'])

    # Create credit_ledger table (append-only log)
    op.create_table(
        'credit_ledger',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('transaction_type', sa.Text(), nullable=False),
        sa.Column('amount', sa.Integer(), nullable=False),
        sa.Column('balance_after', sa.Integer(), nullable=False),
        sa.Column('source', sa.Text(), nullable=False),
        sa.Column('reference_id', sa.Text(), nullable=True),
        sa.Column('idempotency_key', sa.Text(), nullable=False),
        sa.Column('metadata', postgresql.JSONB(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.CheckConstraint(
            "transaction_type IN ('addition', 'deduction')",
            name='credit_ledger_type_check'
        ),
        sa.CheckConstraint('amount > 0', name='credit_ledger_amount_check')
    )
    op.create_index(
        'idx_credit_ledger_idempotency',
        'credit_ledger',
        ['idempotency_key'],
        unique=True,
    )
    op.create_index('idx_credit_ledger_user_created', 'credit_ledger', ['user_id', sa.text('created_at DESC')])
    op.create_index('idx_credit_ledger_reference', 'credit_ledger', ['reference_id'])

    # Create credit_expirations table for FIFO tracking
    op.create_table(
        'credit_expirations',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('credits', sa.Integer(), nullable=False),
        sa.Column('expires_at', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('source', sa.Text(), nullable=False),
        sa.Column('source_id', sa.Text(), nullable=True),
        sa.Column('is_expired', sa.Boolean(), server_default='false'),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.CheckConstraint('credits > 0', name='credit_expirations_credits_check')
    )
    op.create_index(
        'idx_credit_expirations_user_expires',
        'credit_expirations',
        ['user_id', 'expires_at'],
        postgresql_where=sa.text('NOT is_expired')
    )
    op.create_index(
        'idx_credit_expirations_expires',
        'credit_expirations',
        ['expires_at'],
        postgresql_where=sa.text('NOT is_expired')
    )

    # Create transactions table
    op.create_table(
        'transactions',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('type', sa.Text(), nullable=False),
        sa.Column('plan_id', sa.Text(), nullable=True),
        sa.Column('amount_toman', sa.Integer(), nullable=False),
        sa.Column('credits_added', sa.Integer(), nullable=False),
        sa.Column('payment_method', sa.Text(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('payment_gateway_id', sa.Text(), nullable=True),
        sa.Column('payment_gateway_response', postgresql.JSONB(), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('completed_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['plan_id'], ['plans.id']),
        sa.CheckConstraint(
            "type IN ('subscription', 'top_up')",
            name='transactions_type_check'
        ),
        sa.CheckConstraint(
            "payment_method IN ('zarinpal', 'bale_wallet')",
            name='transactions_payment_method_check'
        ),
        sa.CheckConstraint(
            "status IN ('initiated', 'pending', 'completed', 'failed', 'refunded')",
            name='transactions_status_check'
        )
    )
    op.create_index('idx_transactions_user_created', 'transactions', ['user_id', sa.text('created_at DESC')])
    op.create_index('idx_transactions_status', 'transactions', ['status', 'created_at'])
    op.create_index('idx_transactions_gateway_id', 'transactions', ['payment_gateway_id'])


def downgrade():
    op.drop_table('transactions')
    op.drop_table('credit_expirations')
    op.drop_table('credit_ledger')
    op.drop_table('credit_balances')
    op.drop_table('subscriptions')
    op.drop_table('plans')
