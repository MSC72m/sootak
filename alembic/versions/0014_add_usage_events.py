"""add usage events

Revision ID: 0014_add_usage_events
Revises: 0013_add_auth_tables
Create Date: 2024-05-02
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0014_add_usage_events"
down_revision: str | None = "0013_add_auth_tables"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # Create usage_events table
    op.create_table(
        'usage_events',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('event_type', sa.Text(), nullable=False),
        sa.Column('transcription_id', sa.Text(), nullable=True),
        sa.Column('duration_sec', sa.Numeric(), nullable=True),
        sa.Column('feature_type', sa.Text(), nullable=True),
        sa.Column('credits_deducted', sa.Integer(), nullable=False),
        sa.Column('processed', sa.Boolean(), server_default='false'),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()')),
        sa.Column('processed_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['transcription_id'], ['transcriptions.id'], ondelete='SET NULL'),
        sa.CheckConstraint(
            "event_type IN ('transcription', 'ai_feature')",
            name='usage_events_type_check'
        )
    )
    
    # Create indexes for processing queue and user history
    op.create_index('idx_usage_events_processed', 'usage_events', ['processed', 'created_at'])
    op.create_index('idx_usage_events_user', 'usage_events', ['user_id', sa.text('created_at DESC')])
    op.create_index('idx_usage_events_transcription', 'usage_events', ['transcription_id'])


def downgrade() -> None:
    op.drop_table('usage_events')
