"""allow uploading transcription status

Revision ID: 0002_add_uploading_status
Revises: 0001_initial_schema
Create Date: 2026-04-16 16:58:00.000000

"""

from collections.abc import Sequence

from alembic import op


revision: str = "0002_add_uploading_status"
down_revision: str | None = "0001_initial_schema"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_transcriptions_status", "transcriptions", type_="check")
    op.create_check_constraint(
        "ck_transcriptions_status",
        "transcriptions",
        "status in ('uploading','queued','processing','partial_available','completed','failed','canceled')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_transcriptions_status", "transcriptions", type_="check")
    op.create_check_constraint(
        "ck_transcriptions_status",
        "transcriptions",
        "status in ('queued','processing','partial_available','completed','failed','canceled')",
    )
