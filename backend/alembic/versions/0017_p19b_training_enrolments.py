"""Add P19b training enrolments, completion proofs, events, proof access logs,
and notification dedup_key.

Revision ID: 0017_p19b_training_enrolments
Revises: 0016_p19_training_catalogue
Create Date: 2026-12-07

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_p19b_training_enrolments"
down_revision: str | Sequence[str] | None = "0016_p19_training_catalogue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "notifications",
        sa.Column("dedup_key", sa.String(length=128), nullable=True),
    )
    op.create_index(
        "uq_notifications_dedup_key",
        "notifications",
        ["dedup_key"],
        unique=True,
        postgresql_where=sa.text("dedup_key IS NOT NULL"),
    )

    op.create_table(
        "training_enrolments",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "worker_id",
            sa.BigInteger(),
            sa.ForeignKey("worker_profiles.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "plan_recommendation_id",
            sa.BigInteger(),
            sa.ForeignKey("training_recommendations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "module_id",
            sa.BigInteger(),
            sa.ForeignKey("training_modules.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("module_code", sa.String(length=64), nullable=False),
        sa.Column("module_revision", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default="REQUESTED",
        ),
        sa.Column("reported_progress_percent", sa.Integer(), nullable=True),
        sa.Column("enrolled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completion_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "confirmed_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "confirmed_without_proof",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("provider_reference_text", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column(
            "prerequisite_overridden",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("prerequisite_override_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('REQUESTED', 'ENROLLED', 'IN_PROGRESS', "
            "'COMPLETION_CLAIMED', 'COMPLETED', 'WITHDRAWN', 'DECLINED')",
            name="training_enrolment_status_enum",
        ),
        sa.CheckConstraint(
            "reported_progress_percent IS NULL OR "
            "(reported_progress_percent >= 0 AND reported_progress_percent <= 100)",
            name="training_enrolment_progress_range",
        ),
        sa.CheckConstraint("version >= 1", name="training_enrolment_version_pos"),
    )
    op.create_index("ix_training_enrolments_worker_id", "training_enrolments", ["worker_id"])
    op.create_index(
        "ix_training_enrolments_plan_recommendation_id",
        "training_enrolments",
        ["plan_recommendation_id"],
    )
    op.create_index("ix_training_enrolments_module_id", "training_enrolments", ["module_id"])
    op.create_index("ix_training_enrolments_module_code", "training_enrolments", ["module_code"])
    op.create_index("ix_training_enrolments_status", "training_enrolments", ["status"])
    op.create_index(
        "uq_training_enrolments_one_active",
        "training_enrolments",
        ["worker_id", "module_code"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('REQUESTED', 'ENROLLED', 'IN_PROGRESS', 'COMPLETION_CLAIMED')"
        ),
    )

    op.create_table(
        "training_completion_proofs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "enrolment_id",
            sa.BigInteger(),
            sa.ForeignKey("training_enrolments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("mime", sa.String(length=128), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("scan_status", sa.String(length=24), nullable=False),
        sa.Column(
            "uploaded_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "review_status",
            sa.String(length=24),
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column(
            "reviewed_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_comment", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("size_bytes > 0", name="training_proof_size_pos"),
        sa.CheckConstraint(
            "scan_status IN ('CLEAN', 'INFECTED', 'SKIPPED_DEV', 'SCAN_FAILED')",
            name="training_proof_scan_status_enum",
        ),
        sa.CheckConstraint(
            "review_status IN ('PENDING', 'ACCEPTED', 'REJECTED')",
            name="training_proof_review_status_enum",
        ),
    )
    op.create_index(
        "ix_training_completion_proofs_enrolment_id",
        "training_completion_proofs",
        ["enrolment_id"],
    )
    op.create_index(
        "ix_training_completion_proofs_sha256",
        "training_completion_proofs",
        ["sha256"],
    )
    op.create_index(
        "ix_training_completion_proofs_review_status",
        "training_completion_proofs",
        ["review_status"],
    )

    op.create_table(
        "training_enrolment_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "enrolment_id",
            sa.BigInteger(),
            sa.ForeignKey("training_enrolments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_status", sa.String(length=24), nullable=True),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column(
            "actor_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "confirmed_without_proof",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_training_enrolment_events_enrolment_id",
        "training_enrolment_events",
        ["enrolment_id"],
    )

    op.create_table(
        "training_proof_access_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "proof_id",
            sa.BigInteger(),
            sa.ForeignKey("training_completion_proofs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "enrolment_id",
            sa.BigInteger(),
            sa.ForeignKey("training_enrolments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "accessor_user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("expires_in_seconds", sa.Integer(), nullable=False),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("device", sa.String(length=256), nullable=True),
        sa.Column(
            "accessed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_training_proof_access_logs_proof_id",
        "training_proof_access_logs",
        ["proof_id"],
    )
    op.create_index(
        "ix_training_proof_access_logs_enrolment_id",
        "training_proof_access_logs",
        ["enrolment_id"],
    )
    op.create_index(
        "ix_training_proof_access_logs_accessor_user_id",
        "training_proof_access_logs",
        ["accessor_user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_training_proof_access_logs_accessor_user_id",
        table_name="training_proof_access_logs",
    )
    op.drop_index(
        "ix_training_proof_access_logs_enrolment_id",
        table_name="training_proof_access_logs",
    )
    op.drop_index(
        "ix_training_proof_access_logs_proof_id",
        table_name="training_proof_access_logs",
    )
    op.drop_table("training_proof_access_logs")

    op.drop_index(
        "ix_training_enrolment_events_enrolment_id",
        table_name="training_enrolment_events",
    )
    op.drop_table("training_enrolment_events")

    op.drop_index(
        "ix_training_completion_proofs_review_status",
        table_name="training_completion_proofs",
    )
    op.drop_index(
        "ix_training_completion_proofs_sha256",
        table_name="training_completion_proofs",
    )
    op.drop_index(
        "ix_training_completion_proofs_enrolment_id",
        table_name="training_completion_proofs",
    )
    op.drop_table("training_completion_proofs")

    op.drop_index(
        "uq_training_enrolments_one_active",
        table_name="training_enrolments",
    )
    op.drop_index("ix_training_enrolments_status", table_name="training_enrolments")
    op.drop_index("ix_training_enrolments_module_code", table_name="training_enrolments")
    op.drop_index("ix_training_enrolments_module_id", table_name="training_enrolments")
    op.drop_index(
        "ix_training_enrolments_plan_recommendation_id",
        table_name="training_enrolments",
    )
    op.drop_index("ix_training_enrolments_worker_id", table_name="training_enrolments")
    op.drop_table("training_enrolments")

    op.drop_index("uq_notifications_dedup_key", table_name="notifications")
    op.drop_column("notifications", "dedup_key")
