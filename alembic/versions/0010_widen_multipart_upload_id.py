"""widen multipart upload id for hosted s3 providers

Revision ID: 0010_widen_multipart_upload_id
Revises: 0009_partial_revisions
Create Date: 2026-04-26 10:40:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0010_widen_multipart_upload_id"
down_revision: str | None = "0009_partial_revisions"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "upload_sessions",
        "multipart_upload_id",
        existing_type=sa.String(length=256),
        type_=sa.String(length=1024),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "upload_sessions",
        "multipart_upload_id",
        existing_type=sa.String(length=1024),
        type_=sa.String(length=256),
        existing_nullable=False,
    )
