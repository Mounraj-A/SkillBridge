"""Add P14 media processing columns, PROCESSING_FAILED status, and fencing token.

Revision ID: 0012_p14_media_processing
Revises: 0011_p13_evidence_backend
Create Date: 2026-12-05

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_p14_media_processing"
down_revision: str | Sequence[str] | None = "0011_p13_evidence_backend"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_P13_STATUS_CHECK = (
    "status IN ("
    "'UPLOADING', 'UPLOADED', 'UPLOAD_FAILED', 'PROCESSING', "
    "'PENDING_VERIFICATION', 'VERIFIED', 'REJECTED', "
    "'ADDITIONAL_EVIDENCE_REQUIRED', 'SUPERSEDED'"
    ")"
)

_P14_STATUS_CHECK = (
    "status IN ("
    "'UPLOADING', 'UPLOADED', 'UPLOAD_FAILED', 'PROCESSING', 'PROCESSING_FAILED', "
    "'PENDING_VERIFICATION', 'VERIFIED', 'REJECTED', "
    "'ADDITIONAL_EVIDENCE_REQUIRED', 'SUPERSEDED'"
    ")"
)


def upgrade() -> None:
    op.drop_constraint("evidence_status_enum", "evidence", type_="check")
    op.create_check_constraint("evidence_status_enum", "evidence", _P14_STATUS_CHECK)

    op.add_column(
        "evidence",
        sa.Column("probe", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "evidence",
        sa.Column("playback_key", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "evidence",
        sa.Column("thumbnail_keys", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "evidence",
        sa.Column("quality_flags", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "evidence",
        sa.Column("processing_log", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "evidence",
        sa.Column(
            "processing_attempts",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "evidence",
        sa.Column("processing_error", sa.Text(), nullable=True),
    )
    op.add_column(
        "evidence",
        sa.Column("processing_token", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "evidence",
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "evidence",
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "evidence",
        sa.Column("scan_status", sa.String(length=32), nullable=True),
    )


def downgrade() -> None:
    # Coerce any PROCESSING_FAILED rows safely before restoring the narrower P13 constraint.
    op.execute(
        "UPDATE evidence "
        "SET status = 'UPLOAD_FAILED', "
        "    failure_reason = COALESCE(failure_reason, processing_error, "
        "                              'Downgraded from PROCESSING_FAILED') "
        "WHERE status = 'PROCESSING_FAILED'"
    )

    op.drop_constraint("evidence_status_enum", "evidence", type_="check")
    op.create_check_constraint("evidence_status_enum", "evidence", _P13_STATUS_CHECK)

    op.drop_column("evidence", "scan_status")
    op.drop_column("evidence", "processed_at")
    op.drop_column("evidence", "processing_started_at")
    op.drop_column("evidence", "processing_token")
    op.drop_column("evidence", "processing_error")
    op.drop_column("evidence", "processing_attempts")
    op.drop_column("evidence", "processing_log")
    op.drop_column("evidence", "quality_flags")
    op.drop_column("evidence", "thumbnail_keys")
    op.drop_column("evidence", "playback_key")
    op.drop_column("evidence", "probe")
