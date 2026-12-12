"""P23 assessment reports, awarding decisions, verification tokens, and AWARDING_REVIEWER role.

Revision ID: 0020_p23_reports_and_decisions
Revises: 0019_p22_sync_and_conflicts
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0020_p23_reports_and_decisions"
down_revision = "0019_p22_sync_and_conflicts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO roles (name, description, created_at)
        VALUES ('AWARDING_REVIEWER', 'Independent awarding body final decision reviewer', NOW())
        ON CONFLICT (name) DO NOTHING
        """
    )

    op.create_table(
        "awarding_reviewer_assignments",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("reviewer_user_id", sa.BigInteger(), nullable=False),
        sa.Column("assigned_by", sa.BigInteger(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deactivated_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["reviewer_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["assigned_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["deactivated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assignment_id",
            "reviewer_user_id",
            name="uq_awarding_reviewer_assignments_assn_user",
        ),
    )
    op.create_index(
        "ix_awarding_reviewer_assignments_assignment_id",
        "awarding_reviewer_assignments",
        ["assignment_id"],
        unique=False,
    )
    op.create_index(
        "ix_awarding_reviewer_assignments_reviewer_user_id",
        "awarding_reviewer_assignments",
        ["reviewer_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_awarding_reviewer_assignments_active",
        "awarding_reviewer_assignments",
        ["active"],
        unique=False,
    )

    op.create_table(
        "assessment_reports",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="DRAFT"),
        sa.Column("source_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "reviewer_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "worker_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("template_version", sa.String(length=64), nullable=False),
        sa.Column("engine_version", sa.String(length=64), nullable=False),
        sa.Column("generated_by", sa.BigInteger(), nullable=False),
        sa.Column(
            "generated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("submitted_by", sa.BigInteger(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "submission_acknowledged",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("pdf_storage_key", sa.String(length=512), nullable=True),
        sa.Column("pdf_sha256", sa.String(length=64), nullable=True),
        sa.Column("worker_pdf_storage_key", sa.String(length=512), nullable=True),
        sa.Column("worker_pdf_sha256", sa.String(length=64), nullable=True),
        sa.Column(
            "pdf_status", sa.String(length=24), nullable=False, server_default="PENDING"
        ),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'SUBMITTED', 'SUPERSEDED', 'FINAL')",
            name="assessment_report_status_enum",
        ),
        sa.CheckConstraint(
            "pdf_status IN ('PENDING', 'READY', 'FAILED')",
            name="assessment_report_pdf_status_enum",
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["generated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["submitted_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assignment_id", "version", name="uq_assessment_reports_assn_version"
        ),
    )
    op.create_index(
        "ix_assessment_reports_assignment_id",
        "assessment_reports",
        ["assignment_id"],
        unique=False,
    )
    op.create_index(
        "ix_assessment_reports_status",
        "assessment_reports",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_assessment_reports_content_hash",
        "assessment_reports",
        ["content_hash"],
        unique=False,
    )
    op.create_index(
        "ix_assessment_reports_pdf_status",
        "assessment_reports",
        ["pdf_status"],
        unique=False,
    )
    op.create_index(
        "uq_assessment_reports_one_active",
        "assessment_reports",
        ["assignment_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('SUBMITTED', 'FINAL')"),
    )

    op.create_table(
        "report_decisions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("report_id", sa.BigInteger(), nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("comment_for_worker", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.BigInteger(), nullable=False),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("decider_role", sa.String(length=32), nullable=False),
        sa.CheckConstraint(
            "decision IN ('APPROVED', 'REJECTED', 'REASSESSMENT_REQUIRED')",
            name="report_decision_enum",
        ),
        sa.ForeignKeyConstraint(["report_id"], ["assessment_reports.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("report_id", name="uq_report_decisions_report_id"),
        sa.UniqueConstraint("assignment_id", name="uq_report_decisions_assignment_id"),
    )
    op.create_index(
        "ix_report_decisions_report_id",
        "report_decisions",
        ["report_id"],
        unique=False,
    )
    op.create_index(
        "ix_report_decisions_assignment_id",
        "report_decisions",
        ["assignment_id"],
        unique=False,
    )

    op.create_table(
        "verification_tokens",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("report_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.BigInteger(), nullable=True),
        sa.Column("use_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["report_id"], ["assessment_reports.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(
        "ix_verification_tokens_report_id",
        "verification_tokens",
        ["report_id"],
        unique=False,
    )
    op.create_index(
        "ix_verification_tokens_token_hash",
        "verification_tokens",
        ["token_hash"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_verification_tokens_token_hash", table_name="verification_tokens")
    op.drop_index("ix_verification_tokens_report_id", table_name="verification_tokens")
    op.drop_table("verification_tokens")

    op.drop_index("ix_report_decisions_assignment_id", table_name="report_decisions")
    op.drop_index("ix_report_decisions_report_id", table_name="report_decisions")
    op.drop_table("report_decisions")

    op.drop_index("uq_assessment_reports_one_active", table_name="assessment_reports")
    op.drop_index("ix_assessment_reports_pdf_status", table_name="assessment_reports")
    op.drop_index("ix_assessment_reports_content_hash", table_name="assessment_reports")
    op.drop_index("ix_assessment_reports_status", table_name="assessment_reports")
    op.drop_index("ix_assessment_reports_assignment_id", table_name="assessment_reports")
    op.drop_table("assessment_reports")

    op.drop_index(
        "ix_awarding_reviewer_assignments_active",
        table_name="awarding_reviewer_assignments",
    )
    op.drop_index(
        "ix_awarding_reviewer_assignments_reviewer_user_id",
        table_name="awarding_reviewer_assignments",
    )
    op.drop_index(
        "ix_awarding_reviewer_assignments_assignment_id",
        table_name="awarding_reviewer_assignments",
    )
    op.drop_table("awarding_reviewer_assignments")
