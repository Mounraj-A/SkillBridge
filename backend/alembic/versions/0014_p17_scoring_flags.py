"""Add P17 scoring_flags table for AI-assisted scoring support.

Revision ID: 0014_p17_scoring_flags
Revises: 0013_p16_evidence_verify
Create Date: 2026-12-07

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014_p17_scoring_flags"
down_revision: str | Sequence[str] | None = "0013_p16_evidence_verify"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "scoring_flags",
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
            nullable=True,
        ),
        sa.Column("flag_type", sa.String(length=40), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column(
            "evidence_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("input_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("engine_version", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="OPEN"),
        sa.Column("resolution_reason", sa.Text(), nullable=True),
        sa.Column(
            "acted_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("acted_at", sa.DateTime(timezone=True), nullable=True),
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
            "assignment_id",
            "criterion_id",
            "flag_type",
            name="uq_scoring_flags_key",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint(
            "flag_type IN ("
            "'UNSCORED_CRITERION', 'MISSING_EVIDENCE', 'UNVERIFIED_EVIDENCE', "
            "'LOW_SCORE', 'BORDERLINE', 'NOTE_SCORE_MISMATCH', 'UNUSUAL_PATTERN'"
            ")",
            name="scoring_flag_type_enum",
        ),
        sa.CheckConstraint(
            "severity IN ('HIGH', 'MEDIUM', 'LOW')",
            name="scoring_flag_severity_enum",
        ),
        sa.CheckConstraint(
            "status IN ('OPEN', 'ACKNOWLEDGED', 'DISMISSED', 'RESOLVED')",
            name="scoring_flag_status_enum",
        ),
    )
    op.create_index("ix_scoring_flags_assignment_id", "scoring_flags", ["assignment_id"])
    op.create_index("ix_scoring_flags_criterion_id", "scoring_flags", ["criterion_id"])
    op.create_index("ix_scoring_flags_severity", "scoring_flags", ["severity"])
    op.create_index("ix_scoring_flags_status", "scoring_flags", ["status"])


def downgrade() -> None:
    op.drop_index("ix_scoring_flags_status", table_name="scoring_flags")
    op.drop_index("ix_scoring_flags_severity", table_name="scoring_flags")
    op.drop_index("ix_scoring_flags_criterion_id", table_name="scoring_flags")
    op.drop_index("ix_scoring_flags_assignment_id", table_name="scoring_flags")
    op.drop_table("scoring_flags")
