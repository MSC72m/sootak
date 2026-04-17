"""add upload sessions and transcription progress

Revision ID: 0003_upload_sessions
Revises: 0002_add_uploading_status
Create Date: 2026-04-16 22:00:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0003_upload_sessions"
down_revision: str | None = "0002_add_uploading_status"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transcriptions",
        sa.Column("progress_percentage", sa.Integer(), nullable=False, server_default="0"),
    )

    op.create_table(
        "upload_sessions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("transcription_id", sa.String(length=64), nullable=True),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("source_channel", sa.String(length=32), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("bucket_name", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("expected_size_bytes", sa.Integer(), nullable=False),
        sa.Column("multipart_upload_id", sa.String(length=256), nullable=False),
        sa.Column("total_parts", sa.Integer(), nullable=False),
        sa.Column("uploaded_parts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("uploaded_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("progress_percentage", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="initiated"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status in ('initiated','uploading','uploaded','failed','aborted','expired')",
            name="ck_upload_sessions_status",
        ),
        sa.ForeignKeyConstraint(["transcription_id"], ["transcriptions.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_upload_sessions_status_created", "upload_sessions", ["status", "created_at"], unique=False)
    op.create_index("ix_upload_sessions_transcription_id", "upload_sessions", ["transcription_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_upload_sessions_transcription_id", table_name="upload_sessions")
    op.drop_index("ix_upload_sessions_status_created", table_name="upload_sessions")
    op.drop_table("upload_sessions")
    op.drop_column("transcriptions", "progress_percentage")
