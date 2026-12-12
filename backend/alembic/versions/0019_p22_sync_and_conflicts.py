"""Add P22 sync batches, sync operations, sync conflicts, and observation client_id.

Revision ID: 0019_p22_sync_and_conflicts
Revises: 0018_p20_assessor_consistency
Create Date: 2026-12-08

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019_p22_sync_and_conflicts"
down_revision: str | Sequence[str] | None = "0018_p20_assessor_consistency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "assessor_observations",
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "assessor_observations",
        sa.Column("device_id", sa.String(length=128), nullable=True),
    )
    op.create_index(
        "uq_assessor_observation_assignment_client",
        "assessor_observations",
        ["assignment_id", "client_id"],
        unique=True,
        postgresql_where=sa.text("client_id IS NOT NULL"),
    )

    op.create_table(
        "sync_batches",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assessor_user_id", sa.BigInteger(), nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("client_batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("device_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("counts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["assessor_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assessor_user_id",
            "client_batch_id",
            name="uq_sync_batch_assessor_client",
        ),
        sa.CheckConstraint(
            "status IN ('RECEIVED', 'APPLIED', 'PARTIAL', 'REJECTED')",
            name="sync_batch_status",
        ),
    )
    op.create_index("ix_sync_batches_assessor_user_id", "sync_batches", ["assessor_user_id"])
    op.create_index("ix_sync_batches_assignment_id", "sync_batches", ["assignment_id"])

    op.create_table(
        "sync_operations",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("op_type", sa.String(length=32), nullable=False),
        sa.Column("entity_key", sa.String(length=128), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=True),
        sa.Column("op_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("server_version_after", sa.Integer(), nullable=True),
        sa.Column("conflict_id", sa.BigInteger(), nullable=True),
        sa.Column("client_timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["batch_id"], ["sync_batches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assignment_id",
            "client_id",
            name="uq_sync_operation_assignment_client",
        ),
        sa.CheckConstraint(
            "op_type IN ('RESULT_UPSERT', 'OBSERVATION_APPEND', 'FLAGS_SET')",
            name="sync_operation_op_type",
        ),
        sa.CheckConstraint(
            "outcome IN ('APPLIED', 'DUPLICATE', 'CONFLICT', 'REJECTED')",
            name="sync_operation_outcome",
        ),
    )
    op.create_index("ix_sync_operations_batch_id", "sync_operations", ["batch_id"])
    op.create_index("ix_sync_operations_assignment_id", "sync_operations", ["assignment_id"])

    op.create_table(
        "sync_conflicts",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("criterion_id", sa.BigInteger(), nullable=True),
        sa.Column("task_id", sa.BigInteger(), nullable=True),
        sa.Column("op_type", sa.String(length=32), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=False),
        sa.Column("server_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("client_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("resolution", sa.String(length=32), nullable=True),
        sa.Column("resolved_by", sa.BigInteger(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["criterion_id"], ["performance_criteria.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["task_id"], ["assessment_tasks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resolved_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "op_type IN ('RESULT_UPSERT', 'OBSERVATION_APPEND', 'FLAGS_SET')",
            name="sync_conflict_op_type",
        ),
        sa.CheckConstraint(
            "reason_code IN ("
            "'VERSION_MISMATCH', 'ASSIGNMENT_NOT_IN_PROGRESS', "
            "'ASSIGNMENT_SUBMITTED', 'CRITERION_NOT_IN_VERSION', 'INVALID_VALUE'"
            ")",
            name="sync_conflict_reason_code",
        ),
        sa.CheckConstraint(
            "status IN ('OPEN', 'RESOLVED')",
            name="sync_conflict_status",
        ),
        sa.CheckConstraint(
            "resolution IS NULL OR resolution IN ("
            "'KEEP_SERVER', 'APPLY_LOCAL_AS_NEW', 'CORRECTION_REQUESTED', 'DISCARDED'"
            ")",
            name="sync_conflict_resolution",
        ),
    )
    op.create_index("ix_sync_conflicts_assignment_id", "sync_conflicts", ["assignment_id"])
    op.create_index("ix_sync_conflicts_criterion_id", "sync_conflicts", ["criterion_id"])
    op.create_index(
        "ix_sync_conflicts_assignment_status",
        "sync_conflicts",
        ["assignment_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_sync_conflicts_assignment_status", table_name="sync_conflicts")
    op.drop_index("ix_sync_conflicts_criterion_id", table_name="sync_conflicts")
    op.drop_index("ix_sync_conflicts_assignment_id", table_name="sync_conflicts")
    op.drop_table("sync_conflicts")

    op.drop_index("ix_sync_operations_assignment_id", table_name="sync_operations")
    op.drop_index("ix_sync_operations_batch_id", table_name="sync_operations")
    op.drop_table("sync_operations")

    op.drop_index("ix_sync_batches_assignment_id", table_name="sync_batches")
    op.drop_index("ix_sync_batches_assessor_user_id", table_name="sync_batches")
    op.drop_table("sync_batches")

    op.drop_index(
        "uq_assessor_observation_assignment_client", table_name="assessor_observations"
    )
    op.drop_column("assessor_observations", "device_id")
    op.drop_column("assessor_observations", "client_id")
