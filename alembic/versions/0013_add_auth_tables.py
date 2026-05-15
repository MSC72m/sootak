"""add auth tables

Revision ID: 0013_add_auth_tables
Revises: 0012_add_billing_tables
Create Date: 2024-05-02
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0013_add_auth_tables"
down_revision: str | None = "0012_add_billing_tables"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # Create auth_tokens table
    op.create_table(
        'auth_tokens',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('token_hash', sa.Text(), nullable=False),
        sa.Column('expires_at', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE')
    )

    # Create indexes for token lookup and cleanup
    op.create_index('idx_auth_tokens_hash', 'auth_tokens', ['token_hash'], unique=True)
    op.create_index('idx_auth_tokens_user', 'auth_tokens', ['user_id', 'expires_at'])
    op.create_index('idx_auth_tokens_expires', 'auth_tokens', ['expires_at'])


def downgrade() -> None:
    op.drop_table('auth_tokens')
