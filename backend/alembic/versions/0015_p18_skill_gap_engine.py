"""Add P18 skill_gap_runs and skill_gap_results tables.

Revision ID: 0015_p18_skill_gap_engine
Revises: 0014_p17_scoring_flags
Create Date: 2026-12-07

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015_p18_skill_gap_engine"
down_revision: str | Sequence[str] | None = "0014_p17_scoring_flags"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "skill_gap_runs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "assignment_id",
            sa.BigInteger(),
            sa.ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "worker_id",
            sa.BigInteger(),
            sa.ForeignKey("worker_profiles.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "qualification_id",
            sa.BigInteger(),
            sa.ForeignKey("qualifications.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "qualification_version_id",
            sa.BigInteger(),
            sa.ForeignKey("qualification_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("run_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="DRAFT"),
        sa.Column("engine_version", sa.String(length=64), nullable=False),
        sa.Column("input_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("total_criteria", sa.Integer(), nullable=False),
        sa.Column("demonstrated_count", sa.Integer(), nullable=False),
        sa.Column("partially_demonstrated_count", sa.Integer(), nullable=False),
        sa.Column("gap_identified_count", sa.Integer(), nullable=False),
        sa.Column("pending_verification_count", sa.Integer(), nullable=False),
        sa.Column(
            "data_quality_warning_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "generated_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "generated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "approved_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approval_comment", sa.Text(), nullable=True),
        sa.Column(
            "acknowledge_pending",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "returned_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("returned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("return_comment", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assignment_id",
            "run_number",
            name="uq_skill_gap_runs_assignment_run_num",
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'RETURNED', 'SUPERSEDED', 'APPROVED')",
            name="skill_gap_run_status_enum",
        ),
    )
    op.create_index("ix_skill_gap_runs_assignment_id", "skill_gap_runs", ["assignment_id"])
    op.create_index("ix_skill_gap_runs_worker_id", "skill_gap_runs", ["worker_id"])
    op.create_index("ix_skill_gap_runs_status", "skill_gap_runs", ["status"])
    op.create_index(
        "ix_skill_gap_runs_input_fingerprint",
        "skill_gap_runs",
        ["input_fingerprint"],
    )
    op.create_index(
        "uq_skill_gap_runs_one_approved",
        "skill_gap_runs",
        ["assignment_id"],
        unique=True,
        postgresql_where=sa.text("status = 'APPROVED'"),
    )

    op.create_table(
        "skill_gap_results",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "run_id",
            sa.BigInteger(),
            sa.ForeignKey("skill_gap_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "assignment_id",
            sa.BigInteger(),
            sa.ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "criterion_id",
            sa.BigInteger(),
            sa.ForeignKey("performance_criteria.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "nos_id",
            sa.BigInteger(),
            sa.ForeignKey("qualification_nos.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "is_mandatory",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "is_safety_critical",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "critical",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("critical_reason", sa.Text(), nullable=True),
        sa.Column("data_quality_warning", sa.Text(), nullable=True),
        sa.Column("required_level", sa.Numeric(10, 2), nullable=True),
        sa.Column("assessed_score", sa.Numeric(10, 2), nullable=True),
        sa.Column("assessed_outcome", sa.String(length=128), nullable=True),
        sa.Column("rubric_level_label", sa.String(length=128), nullable=True),
        sa.Column(
            "verified_evidence_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("worker_reason_code", sa.String(length=64), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "run_id",
            "criterion_id",
            name="uq_skill_gap_results_run_criterion",
        ),
        sa.CheckConstraint(
            "status IN ("
            "'DEMONSTRATED', 'PARTIALLY_DEMONSTRATED', "
            "'GAP_IDENTIFIED', 'PENDING_VERIFICATION'"
            ")",
            name="skill_gap_result_status_enum",
        ),
    )
    op.create_index("ix_skill_gap_results_run_id", "skill_gap_results", ["run_id"])
    op.create_index(
        "ix_skill_gap_results_assignment_id", "skill_gap_results", ["assignment_id"]
    )
    op.create_index(
        "ix_skill_gap_results_criterion_id", "skill_gap_results", ["criterion_id"]
    )
    op.create_index("ix_skill_gap_results_nos_id", "skill_gap_results", ["nos_id"])
    op.create_index("ix_skill_gap_results_status", "skill_gap_results", ["status"])


def downgrade() -> None:
    op.drop_index("ix_skill_gap_results_status", table_name="skill_gap_results")
    op.drop_index("ix_skill_gap_results_nos_id", table_name="skill_gap_results")
    op.drop_index("ix_skill_gap_results_criterion_id", table_name="skill_gap_results")
    op.drop_index("ix_skill_gap_results_assignment_id", table_name="skill_gap_results")
    op.drop_index("ix_skill_gap_results_run_id", table_name="skill_gap_results")
    op.drop_table("skill_gap_results")

    op.drop_index("uq_skill_gap_runs_one_approved", table_name="skill_gap_runs")
    op.drop_index("ix_skill_gap_runs_input_fingerprint", table_name="skill_gap_runs")
    op.drop_index("ix_skill_gap_runs_status", table_name="skill_gap_runs")
    op.drop_index("ix_skill_gap_runs_worker_id", table_name="skill_gap_runs")
    op.drop_index("ix_skill_gap_runs_assignment_id", table_name="skill_gap_runs")
    op.drop_table("skill_gap_runs")
