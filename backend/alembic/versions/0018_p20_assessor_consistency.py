"""Add P20 assessor consistency review, agreement results, disputes, and is_synthetic flags.

Revision ID: 0018_p20_assessor_consistency
Revises: 0017_p19b_training_enrolments
Create Date: 2026-12-07

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018_p20_assessor_consistency"
down_revision: str | Sequence[str] | None = "0017_p19b_training_enrolments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "assessment_assignments",
        sa.Column(
            "is_synthetic",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.create_index(
        "ix_assessment_assignments_is_synthetic",
        "assessment_assignments",
        ["is_synthetic"],
    )

    op.add_column(
        "assessment_results",
        sa.Column(
            "is_synthetic",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.create_index(
        "ix_assessment_results_is_synthetic",
        "assessment_results",
        ["is_synthetic"],
    )

    op.create_table(
        "reviewer_assignments",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "assignment_id",
            sa.BigInteger(),
            sa.ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "reviewer_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "original_assessor_user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "assigned_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("study_code", sa.String(length=64), nullable=False),
        sa.Column("condition", sa.String(length=24), nullable=False),
        sa.Column(
            "role",
            sa.String(length=24),
            nullable=False,
            server_default="SECOND",
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default="ASSIGNED",
        ),
        sa.Column("allocation_seed", sa.Integer(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("excluded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("void_reason", sa.Text(), nullable=True),
        sa.Column(
            "is_synthetic",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("study_code", name="uq_reviewer_assignments_study_code"),
        sa.UniqueConstraint(
            "assignment_id",
            "reviewer_id",
            name="uq_reviewer_assignments_assn_rev",
        ),
        sa.CheckConstraint(
            "reviewer_id <> original_assessor_user_id",
            name="reviewer_not_original_assessor",
        ),
        sa.CheckConstraint(
            "condition IN ('BASELINE', 'SKILLBRIDGE')",
            name="reviewer_assignment_condition_enum",
        ),
        sa.CheckConstraint(
            "role IN ('SECOND', 'THIRD_ADJUDICATOR')",
            name="reviewer_assignment_role_enum",
        ),
        sa.CheckConstraint(
            "status IN ('ASSIGNED', 'IN_PROGRESS', 'SUBMITTED', 'VOIDED', 'EXCLUDED')",
            name="reviewer_assignment_status_enum",
        ),
    )
    op.create_index(
        "ix_reviewer_assignments_assignment_id", "reviewer_assignments", ["assignment_id"]
    )
    op.create_index(
        "ix_reviewer_assignments_reviewer_id", "reviewer_assignments", ["reviewer_id"]
    )
    op.create_index("ix_reviewer_assignments_status", "reviewer_assignments", ["status"])
    op.create_index(
        "ix_reviewer_assignments_is_synthetic", "reviewer_assignments", ["is_synthetic"]
    )

    op.create_table(
        "assessor_reviews",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "reviewer_assignment_id",
            sa.BigInteger(),
            sa.ForeignKey("reviewer_assignments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "criterion_id",
            sa.BigInteger(),
            sa.ForeignKey("performance_criteria.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("score", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("outcome", sa.String(length=64), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "submitted",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("client_id", sa.String(length=64), nullable=True),
        sa.Column(
            "is_synthetic",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "reviewer_assignment_id",
            "criterion_id",
            name="uq_assessor_reviews_ra_criterion",
        ),
        sa.CheckConstraint("version >= 1", name="assessor_review_version_pos"),
    )
    op.create_index(
        "ix_assessor_reviews_reviewer_assignment_id",
        "assessor_reviews",
        ["reviewer_assignment_id"],
    )
    op.create_index(
        "ix_assessor_reviews_criterion_id", "assessor_reviews", ["criterion_id"]
    )
    op.create_index("ix_assessor_reviews_submitted", "assessor_reviews", ["submitted"])
    op.create_index("ix_assessor_reviews_is_synthetic", "assessor_reviews", ["is_synthetic"])

    op.create_table(
        "review_agreement_results",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("scope", sa.String(length=24), nullable=False),
        sa.Column(
            "assignment_id",
            sa.BigInteger(),
            sa.ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "criterion_id",
            sa.BigInteger(),
            sa.ForeignKey("performance_criteria.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("scoring_type", sa.String(length=32), nullable=True),
        sa.Column("condition", sa.String(length=24), nullable=True),
        sa.Column("metric", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("ci_low", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("ci_high", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("n_items", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("n_raters", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("method", sa.String(length=128), nullable=False),
        sa.Column(
            "warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("engine_version", sa.String(length=64), nullable=False),
        sa.Column("input_fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "is_synthetic",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "scope IN ('CRITERION', 'ASSESSMENT', 'STUDY')",
            name="review_agreement_scope_enum",
        ),
    )
    op.create_index("ix_review_agreement_results_scope", "review_agreement_results", ["scope"])
    op.create_index(
        "ix_review_agreement_results_assignment_id",
        "review_agreement_results",
        ["assignment_id"],
    )
    op.create_index(
        "ix_review_agreement_results_criterion_id",
        "review_agreement_results",
        ["criterion_id"],
    )
    op.create_index(
        "ix_review_agreement_results_input_fingerprint",
        "review_agreement_results",
        ["input_fingerprint"],
    )
    op.create_index(
        "ix_review_agreement_results_is_synthetic",
        "review_agreement_results",
        ["is_synthetic"],
    )

    op.create_table(
        "disputes",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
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
            "status",
            sa.String(length=24),
            nullable=False,
            server_default="OPEN",
        ),
        sa.Column(
            "opened_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "opened_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column(
            "resolved_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("final_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "adjudicator_review_id",
            sa.BigInteger(),
            sa.ForeignKey("assessor_reviews.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "is_synthetic",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('OPEN', 'RESOLVED', 'WITHDRAWN')",
            name="dispute_status_enum",
        ),
    )
    op.create_index("ix_disputes_assignment_id", "disputes", ["assignment_id"])
    op.create_index("ix_disputes_criterion_id", "disputes", ["criterion_id"])
    op.create_index("ix_disputes_status", "disputes", ["status"])
    op.create_index("ix_disputes_is_synthetic", "disputes", ["is_synthetic"])


def downgrade() -> None:
    op.drop_index("ix_disputes_is_synthetic", table_name="disputes")
    op.drop_index("ix_disputes_status", table_name="disputes")
    op.drop_index("ix_disputes_criterion_id", table_name="disputes")
    op.drop_index("ix_disputes_assignment_id", table_name="disputes")
    op.drop_table("disputes")

    op.drop_index(
        "ix_review_agreement_results_is_synthetic",
        table_name="review_agreement_results",
    )
    op.drop_index(
        "ix_review_agreement_results_input_fingerprint",
        table_name="review_agreement_results",
    )
    op.drop_index(
        "ix_review_agreement_results_criterion_id",
        table_name="review_agreement_results",
    )
    op.drop_index(
        "ix_review_agreement_results_assignment_id",
        table_name="review_agreement_results",
    )
    op.drop_index("ix_review_agreement_results_scope", table_name="review_agreement_results")
    op.drop_table("review_agreement_results")

    op.drop_index("ix_assessor_reviews_is_synthetic", table_name="assessor_reviews")
    op.drop_index("ix_assessor_reviews_submitted", table_name="assessor_reviews")
    op.drop_index("ix_assessor_reviews_criterion_id", table_name="assessor_reviews")
    op.drop_index(
        "ix_assessor_reviews_reviewer_assignment_id",
        table_name="assessor_reviews",
    )
    op.drop_table("assessor_reviews")

    op.drop_index("ix_reviewer_assignments_is_synthetic", table_name="reviewer_assignments")
    op.drop_index("ix_reviewer_assignments_status", table_name="reviewer_assignments")
    op.drop_index("ix_reviewer_assignments_reviewer_id", table_name="reviewer_assignments")
    op.drop_index(
        "ix_reviewer_assignments_assignment_id",
        table_name="reviewer_assignments",
    )
    op.drop_table("reviewer_assignments")

    op.drop_index("ix_assessment_results_is_synthetic", table_name="assessment_results")
    op.drop_column("assessment_results", "is_synthetic")

    op.drop_index(
        "ix_assessment_assignments_is_synthetic",
        table_name="assessment_assignments",
    )
    op.drop_column("assessment_assignments", "is_synthetic")
