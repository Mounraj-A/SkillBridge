"""Add practical scoring, observations, corrections, identity checks, and Numeric precision.

Revision ID: 0010_p12_practical_scoring
Revises: 0009_p11_assessor_review_docs
Create Date: 2026-12-05

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_p12_practical_scoring"
down_revision: str | Sequence[str] | None = "0009_p11_assessor_review_docs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "performance_criteria",
        "max_score",
        existing_type=sa.Float(),
        type_=sa.Numeric(precision=10, scale=2),
        postgresql_using="ROUND(max_score::numeric, 2)",
    )
    op.alter_column(
        "performance_criteria",
        "required_level",
        existing_type=sa.Float(),
        type_=sa.Numeric(precision=10, scale=2),
        postgresql_using="ROUND(required_level::numeric, 2)",
    )
    op.alter_column(
        "rubric_levels",
        "score_value",
        existing_type=sa.Float(),
        type_=sa.Numeric(precision=10, scale=2),
        postgresql_using="ROUND(score_value::numeric, 2)",
    )

    op.add_column(
        "assessment_assignments",
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "assessment_assignments",
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "assessment_results",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("criterion_id", sa.BigInteger(), nullable=False),
        sa.Column("task_id", sa.BigInteger(), nullable=False),
        sa.Column("score", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("outcome", sa.String(length=128), nullable=True),
        sa.Column("observation", sa.Text(), nullable=True),
        sa.Column("is_borderline", sa.Boolean(), nullable=False),
        sa.Column("needs_more_evidence", sa.Boolean(), nullable=False),
        sa.Column("entered_by", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("device_id", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["criterion_id"], ["performance_criteria.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["entered_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["task_id"], ["assessment_tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assignment_id", "criterion_id", name="uq_assessment_result_assignment_criterion"
        ),
        sa.UniqueConstraint(
            "assignment_id", "client_id", name="uq_assessment_result_assignment_client"
        ),
    )
    op.create_index(
        op.f("ix_assessment_results_assignment_id"),
        "assessment_results",
        ["assignment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_assessment_results_criterion_id"),
        "assessment_results",
        ["criterion_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_assessment_results_task_id"),
        "assessment_results",
        ["task_id"],
        unique=False,
    )

    op.create_table(
        "assessor_observations",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("task_id", sa.BigInteger(), nullable=False),
        sa.Column("criterion_id", sa.BigInteger(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["criterion_id"], ["performance_criteria.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["task_id"], ["assessment_tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_assessor_observations_assignment_id"),
        "assessor_observations",
        ["assignment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_assessor_observations_criterion_id"),
        "assessor_observations",
        ["criterion_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_assessor_observations_task_id"),
        "assessor_observations",
        ["task_id"],
        unique=False,
    )

    op.create_table(
        "assessment_corrections",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("result_id", sa.BigInteger(), nullable=False),
        sa.Column("old_value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("new_value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("requested_by", sa.BigInteger(), nullable=False),
        sa.Column("approved_by", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED')",
            name="assessment_correction_status",
        ),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["result_id"], ["assessment_results.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_assessment_corrections_assignment_id"),
        "assessment_corrections",
        ["assignment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_assessment_corrections_result_id"),
        "assessment_corrections",
        ["result_id"],
        unique=False,
    )

    op.create_table(
        "assessment_identity_checks",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("checked_by", sa.BigInteger(), nullable=False),
        sa.Column("method", sa.String(length=32), nullable=False),
        sa.Column("note", sa.String(length=250), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "method IN ('VISUAL', 'ID_DOCUMENT', 'OTHER')",
            name="assessment_identity_check_method",
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["checked_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_assessment_identity_checks_assignment_id"),
        "assessment_identity_checks",
        ["assignment_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_assessment_identity_checks_assignment_id"),
        table_name="assessment_identity_checks",
    )
    op.drop_table("assessment_identity_checks")

    op.drop_index(
        op.f("ix_assessment_corrections_result_id"), table_name="assessment_corrections"
    )
    op.drop_index(
        op.f("ix_assessment_corrections_assignment_id"), table_name="assessment_corrections"
    )
    op.drop_table("assessment_corrections")

    op.drop_index(
        op.f("ix_assessor_observations_task_id"), table_name="assessor_observations"
    )
    op.drop_index(
        op.f("ix_assessor_observations_criterion_id"), table_name="assessor_observations"
    )
    op.drop_index(
        op.f("ix_assessor_observations_assignment_id"), table_name="assessor_observations"
    )
    op.drop_table("assessor_observations")

    op.drop_index(op.f("ix_assessment_results_task_id"), table_name="assessment_results")
    op.drop_index(op.f("ix_assessment_results_criterion_id"), table_name="assessment_results")
    op.drop_index(op.f("ix_assessment_results_assignment_id"), table_name="assessment_results")
    op.drop_table("assessment_results")

    op.drop_column("assessment_assignments", "submitted_at")
    op.drop_column("assessment_assignments", "started_at")

    op.alter_column(
        "rubric_levels",
        "score_value",
        existing_type=sa.Numeric(precision=10, scale=2),
        type_=sa.Float(),
        postgresql_using="score_value::double precision",
    )
    op.alter_column(
        "performance_criteria",
        "required_level",
        existing_type=sa.Numeric(precision=10, scale=2),
        type_=sa.Float(),
        postgresql_using="required_level::double precision",
    )
    op.alter_column(
        "performance_criteria",
        "max_score",
        existing_type=sa.Numeric(precision=10, scale=2),
        type_=sa.Float(),
        postgresql_using="max_score::double precision",
    )
