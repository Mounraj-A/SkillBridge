"""Add evidence tables and resumable upload sessions.

Revision ID: 0011_p13_evidence_backend
Revises: 0010_p12_practical_scoring
Create Date: 2026-12-05

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_p13_evidence_backend"
down_revision: str | Sequence[str] | None = "0010_p12_practical_scoring"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "evidence",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("task_id", sa.BigInteger(), nullable=False),
        sa.Column("criterion_id", sa.BigInteger(), nullable=False),
        sa.Column("type", sa.String(length=16), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=True),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("duration_sec", sa.Integer(), nullable=True),
        sa.Column("mime", sa.String(length=128), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("captured_by", sa.BigInteger(), nullable=False),
        sa.Column("device_id", sa.String(length=128), nullable=False),
        sa.Column("geo", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("supersedes_id", sa.BigInteger(), nullable=True),
        sa.Column("duplicate_of", sa.BigInteger(), nullable=True),
        sa.Column("flags", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "type IN ('VIDEO', 'PHOTO', 'AUDIO', 'DOC')",
            name="evidence_type_enum",
        ),
        sa.CheckConstraint(
            "status IN ("
            "'UPLOADING', 'UPLOADED', 'UPLOAD_FAILED', 'PROCESSING', "
            "'PENDING_VERIFICATION', 'VERIFIED', 'REJECTED', "
            "'ADDITIONAL_EVIDENCE_REQUIRED', 'SUPERSEDED'"
            ")",
            name="evidence_status_enum",
        ),
        sa.CheckConstraint("size_bytes > 0", name="evidence_size_positive"),
        sa.CheckConstraint("version >= 1", name="evidence_version_positive"),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["captured_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["criterion_id"], ["performance_criteria.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["duplicate_of"], ["evidence.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["supersedes_id"], ["evidence.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["task_id"], ["assessment_tasks.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["worker_id"], ["worker_profiles.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_index("ix_evidence_assignment_id", "evidence", ["assignment_id"], unique=False)
    op.create_index("ix_evidence_worker_id", "evidence", ["worker_id"], unique=False)
    op.create_index("ix_evidence_task_id", "evidence", ["task_id"], unique=False)
    op.create_index("ix_evidence_criterion_id", "evidence", ["criterion_id"], unique=False)
    op.create_index("ix_evidence_sha256", "evidence", ["sha256"], unique=False)
    op.create_index("ix_evidence_supersedes_id", "evidence", ["supersedes_id"], unique=False)
    op.create_index("ix_evidence_duplicate_of", "evidence", ["duplicate_of"], unique=False)
    op.create_index(
        "ix_evidence_assignment_criterion",
        "evidence",
        ["assignment_id", "criterion_id"],
        unique=False,
    )

    op.create_table(
        "evidence_segments",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("evidence_id", sa.BigInteger(), nullable=False),
        sa.Column("criterion_id", sa.BigInteger(), nullable=False),
        sa.Column("start_sec", sa.Integer(), nullable=False),
        sa.Column("end_sec", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=255), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("start_sec >= 0", name="evidence_segment_start_non_neg"),
        sa.CheckConstraint("end_sec > start_sec", name="evidence_segment_end_after_start"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["criterion_id"], ["performance_criteria.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_evidence_segments_evidence_id", "evidence_segments", ["evidence_id"], unique=False
    )
    op.create_index(
        "ix_evidence_segments_criterion_id", "evidence_segments", ["criterion_id"], unique=False
    )

    op.create_table(
        "evidence_verifications",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("evidence_id", sa.BigInteger(), nullable=False),
        sa.Column("verifier_id", sa.BigInteger(), nullable=False),
        sa.Column("decision", sa.String(length=36), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision IN ('VERIFIED', 'REJECTED', 'ADDITIONAL_EVIDENCE_REQUIRED')",
            name="evidence_verification_decision",
        ),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["verifier_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_evidence_verifications_evidence_id",
        "evidence_verifications",
        ["evidence_id"],
        unique=False,
    )

    op.create_table(
        "evidence_access_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("evidence_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("device", sa.String(length=256), nullable=True),
        sa.Column("accessed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_evidence_access_logs_evidence_id",
        "evidence_access_logs",
        ["evidence_id"],
        unique=False,
    )
    op.create_index(
        "ix_evidence_access_logs_actor_id",
        "evidence_access_logs",
        ["actor_id"],
        unique=False,
    )

    op.create_table(
        "upload_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("evidence_id", sa.BigInteger(), nullable=False),
        sa.Column("provider_upload_id", sa.String(length=255), nullable=True),
        sa.Column("chunk_size", sa.Integer(), nullable=False),
        sa.Column("total_parts", sa.Integer(), nullable=False),
        sa.Column("received_parts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'COMPLETED', 'FAILED', 'EXPIRED', 'ABORTED')",
            name="upload_session_status_enum",
        ),
        sa.CheckConstraint("chunk_size > 0", name="upload_session_chunk_size_positive"),
        sa.CheckConstraint("total_parts >= 1", name="upload_session_total_parts_positive"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("evidence_id"),
    )
    op.create_index(
        "ix_upload_sessions_expires_at", "upload_sessions", ["expires_at"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_upload_sessions_expires_at", table_name="upload_sessions")
    op.drop_table("upload_sessions")

    op.drop_index("ix_evidence_access_logs_actor_id", table_name="evidence_access_logs")
    op.drop_index("ix_evidence_access_logs_evidence_id", table_name="evidence_access_logs")
    op.drop_table("evidence_access_logs")

    op.drop_index("ix_evidence_verifications_evidence_id", table_name="evidence_verifications")
    op.drop_table("evidence_verifications")

    op.drop_index("ix_evidence_segments_criterion_id", table_name="evidence_segments")
    op.drop_index("ix_evidence_segments_evidence_id", table_name="evidence_segments")
    op.drop_table("evidence_segments")

    op.drop_index("ix_evidence_assignment_criterion", table_name="evidence")
    op.drop_index("ix_evidence_duplicate_of", table_name="evidence")
    op.drop_index("ix_evidence_supersedes_id", table_name="evidence")
    op.drop_index("ix_evidence_sha256", table_name="evidence")
    op.drop_index("ix_evidence_criterion_id", table_name="evidence")
    op.drop_index("ix_evidence_task_id", table_name="evidence")
    op.drop_index("ix_evidence_worker_id", table_name="evidence")
    op.drop_index("ix_evidence_assignment_id", table_name="evidence")
    op.drop_table("evidence")
