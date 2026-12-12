"""Add P19 training catalogue, mappings, plans, recommendations, and programme hours.

Revision ID: 0016_p19_training_catalogue
Revises: 0015_p18_skill_gap_engine
Create Date: 2026-12-07

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016_p19_training_catalogue"
down_revision: str | Sequence[str] | None = "0015_p18_skill_gap_engine"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "qualifications",
        sa.Column("full_programme_hours", sa.Numeric(precision=10, scale=2), nullable=True),
    )

    op.create_table(
        "training_providers",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("contact_email", sa.String(length=255), nullable=True),
        sa.Column("location", sa.String(length=255), nullable=False),
        sa.Column("region", sa.String(length=128), nullable=False),
        sa.Column("website", sa.String(length=512), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "is_illustrative",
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
    )
    op.create_index("ix_training_providers_active", "training_providers", ["active"])

    op.create_table(
        "training_modules",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_latest", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("duration_hours", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("mode", sa.String(length=24), nullable=False),
        sa.Column(
            "languages",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "provider_id",
            sa.BigInteger(),
            sa.ForeignKey("training_providers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("location", sa.String(length=255), nullable=False),
        sa.Column("prerequisites_text", sa.Text(), nullable=True),
        sa.Column(
            "prerequisite_module_codes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("seats_available", sa.Integer(), nullable=True),
        sa.Column("next_start_date", sa.Date(), nullable=True),
        sa.Column("availability_note", sa.Text(), nullable=True),
        sa.Column("resource_url", sa.String(length=512), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "is_illustrative",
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
        sa.UniqueConstraint("code", "revision", name="uq_training_modules_code_revision"),
        sa.CheckConstraint("revision >= 1", name="training_module_revision_pos"),
        sa.CheckConstraint("duration_hours > 0", name="training_module_duration_pos"),
        sa.CheckConstraint(
            "mode IN ('CLASSROOM', 'ONLINE', 'BLENDED', 'ON_THE_JOB')",
            name="training_module_mode_enum",
        ),
        sa.CheckConstraint(
            "seats_available IS NULL OR seats_available >= 0",
            name="training_module_seats_nonneg",
        ),
    )
    op.create_index("ix_training_modules_code", "training_modules", ["code"])
    op.create_index("ix_training_modules_is_latest", "training_modules", ["is_latest"])
    op.create_index("ix_training_modules_provider_id", "training_modules", ["provider_id"])
    op.create_index("ix_training_modules_active", "training_modules", ["active"])
    op.create_index(
        "uq_training_modules_latest_code",
        "training_modules",
        ["code"],
        unique=True,
        postgresql_where=sa.text("is_latest IS TRUE"),
    )

    op.create_table(
        "competency_training_map",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("module_code", sa.String(length=64), nullable=False),
        sa.Column("qualification_code", sa.String(length=64), nullable=False),
        sa.Column("nos_code", sa.String(length=64), nullable=False),
        sa.Column("criterion_code", sa.String(length=64), nullable=True),
        sa.Column("relevance_weight", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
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
            "module_code",
            "qualification_code",
            "nos_code",
            "criterion_code",
            name="uq_comp_training_map_key",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint(
            "relevance_weight BETWEEN 1 AND 5",
            name="comp_training_map_weight_range",
        ),
    )
    op.create_index(
        "ix_competency_training_map_module_code", "competency_training_map", ["module_code"]
    )
    op.create_index(
        "ix_competency_training_map_qualification_code",
        "competency_training_map",
        ["qualification_code"],
    )
    op.create_index(
        "ix_competency_training_map_nos_code", "competency_training_map", ["nos_code"]
    )
    op.create_index(
        "ix_competency_training_map_criterion_code",
        "competency_training_map",
        ["criterion_code"],
    )
    op.create_index(
        "ix_competency_training_map_active", "competency_training_map", ["active"]
    )

    op.create_table(
        "training_plans",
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
            "skill_gap_run_id",
            sa.BigInteger(),
            sa.ForeignKey("skill_gap_runs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("plan_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="DRAFT"),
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
        sa.Column("generated_on_ist", sa.Date(), nullable=False),
        sa.Column(
            "reviewed_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approval_comment", sa.Text(), nullable=True),
        sa.Column("engine_version", sa.String(length=64), nullable=False),
        sa.Column("input_fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "summary",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assignment_id",
            "plan_number",
            name="uq_training_plans_assignment_num",
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'APPROVED', 'SUPERSEDED')",
            name="training_plan_status_enum",
        ),
    )
    op.create_index("ix_training_plans_assignment_id", "training_plans", ["assignment_id"])
    op.create_index("ix_training_plans_worker_id", "training_plans", ["worker_id"])
    op.create_index(
        "ix_training_plans_skill_gap_run_id", "training_plans", ["skill_gap_run_id"]
    )
    op.create_index("ix_training_plans_status", "training_plans", ["status"])
    op.create_index(
        "ix_training_plans_input_fingerprint", "training_plans", ["input_fingerprint"]
    )
    op.create_index(
        "uq_training_plans_one_approved",
        "training_plans",
        ["assignment_id"],
        unique=True,
        postgresql_where=sa.text("status = 'APPROVED'"),
    )

    op.create_table(
        "training_recommendations",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "plan_id",
            sa.BigInteger(),
            sa.ForeignKey("training_plans.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "module_id",
            sa.BigInteger(),
            sa.ForeignKey("training_modules.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("module_revision", sa.Integer(), nullable=False),
        sa.Column(
            "covers",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column(
            "reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("decision", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column(
            "decided_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "alternative_of",
            sa.BigInteger(),
            sa.ForeignKey("training_recommendations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "is_alternative",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "is_assessor_suggested",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "is_unmapped_suggestion",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "prerequisite_of_module_codes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "decision IN ('PENDING', 'APPROVED', 'REJECTED')",
            name="training_rec_decision_enum",
        ),
    )
    op.create_index(
        "ix_training_recommendations_plan_id", "training_recommendations", ["plan_id"]
    )
    op.create_index(
        "ix_training_recommendations_module_id", "training_recommendations", ["module_id"]
    )
    op.create_index(
        "ix_training_recommendations_decision", "training_recommendations", ["decision"]
    )


def downgrade() -> None:
    op.drop_index("ix_training_recommendations_decision", table_name="training_recommendations")
    op.drop_index("ix_training_recommendations_module_id", table_name="training_recommendations")
    op.drop_index("ix_training_recommendations_plan_id", table_name="training_recommendations")
    op.drop_table("training_recommendations")

    op.drop_index("uq_training_plans_one_approved", table_name="training_plans")
    op.drop_index("ix_training_plans_input_fingerprint", table_name="training_plans")
    op.drop_index("ix_training_plans_status", table_name="training_plans")
    op.drop_index("ix_training_plans_skill_gap_run_id", table_name="training_plans")
    op.drop_index("ix_training_plans_worker_id", table_name="training_plans")
    op.drop_index("ix_training_plans_assignment_id", table_name="training_plans")
    op.drop_table("training_plans")

    op.drop_index("ix_competency_training_map_active", table_name="competency_training_map")
    op.drop_index(
        "ix_competency_training_map_criterion_code", table_name="competency_training_map"
    )
    op.drop_index("ix_competency_training_map_nos_code", table_name="competency_training_map")
    op.drop_index(
        "ix_competency_training_map_qualification_code", table_name="competency_training_map"
    )
    op.drop_index(
        "ix_competency_training_map_module_code", table_name="competency_training_map"
    )
    op.drop_table("competency_training_map")

    op.drop_index("uq_training_modules_latest_code", table_name="training_modules")
    op.drop_index("ix_training_modules_active", table_name="training_modules")
    op.drop_index("ix_training_modules_provider_id", table_name="training_modules")
    op.drop_index("ix_training_modules_is_latest", table_name="training_modules")
    op.drop_index("ix_training_modules_code", table_name="training_modules")
    op.drop_table("training_modules")

    op.drop_index("ix_training_providers_active", table_name="training_providers")
    op.drop_table("training_providers")

    op.drop_column("qualifications", "full_programme_hours")
