"""add transcription title column

Revision ID: 0013_add_transcription_title
Revises: 0012_add_billing_tables
Create Date: 2024-06-01 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = '0013_add_transcription_title'
down_revision = '0012_add_billing_tables'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('transcriptions', sa.Column('title', sa.String(255), nullable=True))
    op.create_index('ix_transcriptions_title', 'transcriptions', ['title'])


def downgrade():
    op.drop_index('ix_transcriptions_title', table_name='transcriptions')
    op.drop_column('transcriptions', 'title')
