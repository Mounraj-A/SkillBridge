"""Create qualification hierarchy, versioning, and pgvector criteria tables.

Revision ID: 0006_qualification_tables
Revises: 0005_auth_and_rbac_tables
Create Date: 2026-12-04

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0006_qualification_tables"
down_revision: str | Sequence[str] | None = "0005_auth_and_rbac_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "qualifications",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("nsqf_level", sa.Integer(), nullable=True),
        sa.Column("sector", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("is_illustrative", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'RETIRED')",
            name=op.f("ck_qualifications_qualification_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_qualifications")),
        sa.UniqueConstraint("code", name=op.f("uq_qualifications_code")),
    )
    op.create_index(op.f("ix_qualifications_code"), "qualifications", ["code"], unique=True)

    op.create_table(
        "qualification_versions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("qualification_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("embedding_status", sa.String(length=32), nullable=False),
        sa.Column("embedding_model", sa.String(length=128), nullable=True),
        sa.Column("embedding_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'ACTIVE', 'RETIRED')",
            name=op.f("ck_qualification_versions_qual_version_status"),
        ),
        sa.CheckConstraint(
            "(NOT is_active) OR status = 'ACTIVE'",
            name=op.f("ck_qualification_versions_qual_version_active_status_sync"),
        ),
        sa.CheckConstraint(
            "embedding_status IN ('PENDING', 'DONE', 'FAILED')",
            name=op.f("ck_qualification_versions_qual_version_embedding_status"),
        ),
        sa.ForeignKeyConstraint(
            ["qualification_id"],
            ["qualifications.id"],
            name=op.f("fk_qualification_versions_qualification_id_qualifications"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_qualification_versions")),
        sa.UniqueConstraint(
            "qualification_id",
            "version",
            name=op.f("uq_qualification_versions_qual_version_unique"),
        ),
    )
    op.create_index(
        op.f("ix_qualification_versions_qualification_id"),
        "qualification_versions",
        ["qualification_id"],
        unique=False,
    )
    op.create_index(
        "uq_qualification_versions_one_active",
        "qualification_versions",
        ["qualification_id"],
        unique=True,
        postgresql_where=sa.text("is_active IS TRUE"),
    )

    op.create_table(
        "qualification_packs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("qp_code", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["qualification_versions.id"],
            name=op.f("fk_qualification_packs_version_id_qualification_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_qualification_packs")),
        sa.UniqueConstraint(
            "version_id",
            "qp_code",
            name=op.f("uq_qualification_packs_qual_pack_version_code"),
        ),
    )
    op.create_index(
        op.f("ix_qualification_packs_version_id"),
        "qualification_packs",
        ["version_id"],
        unique=False,
    )

    op.create_table(
        "qualification_nos",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("qp_id", sa.BigInteger(), nullable=True),
        sa.Column("nos_code", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["qp_id"],
            ["qualification_packs.id"],
            name=op.f("fk_qualification_nos_qp_id_qualification_packs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["qualification_versions.id"],
            name=op.f("fk_qualification_nos_version_id_qualification_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_qualification_nos")),
        sa.UniqueConstraint(
            "version_id",
            "nos_code",
            name=op.f("uq_qualification_nos_qual_nos_version_code"),
        ),
    )
    op.create_index(
        op.f("ix_qualification_nos_qp_id"), "qualification_nos", ["qp_id"], unique=False
    )
    op.create_index(
        op.f("ix_qualification_nos_version_id"),
        "qualification_nos",
        ["version_id"],
        unique=False,
    )

    op.create_table(
        "performance_criteria",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("nos_id", sa.BigInteger(), nullable=False),
        sa.Column("criterion_code", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("max_score", sa.Float(), nullable=True),
        sa.Column("required_level", sa.Float(), nullable=True),
        sa.Column("mandatory", sa.Boolean(), nullable=False),
        sa.Column("safety_critical", sa.Boolean(), nullable=False),
        sa.Column("scoring_type", sa.String(length=32), nullable=False),
        sa.Column("allowed_outcomes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("embedding", Vector(384), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "scoring_type IN ('NUMERIC', 'CATEGORICAL', 'PASS_FAIL')",
            name=op.f("ck_performance_criteria_perf_criterion_scoring_type"),
        ),
        sa.ForeignKeyConstraint(
            ["nos_id"],
            ["qualification_nos.id"],
            name=op.f("fk_performance_criteria_nos_id_qualification_nos"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_performance_criteria")),
        sa.UniqueConstraint(
            "nos_id",
            "criterion_code",
            name=op.f("uq_performance_criteria_perf_criterion_nos_code"),
        ),
    )
    op.create_index(
        op.f("ix_performance_criteria_nos_id"),
        "performance_criteria",
        ["nos_id"],
        unique=False,
    )
    op.create_index(
        "ix_performance_criteria_embedding_hnsw",
        "performance_criteria",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )

    op.create_table(
        "rubrics",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("criterion_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["criterion_id"],
            ["performance_criteria.id"],
            name=op.f("fk_rubrics_criterion_id_performance_criteria"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rubrics")),
        sa.UniqueConstraint("criterion_id", name=op.f("uq_rubrics_criterion_id")),
    )

    op.create_table(
        "rubric_levels",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("rubric_id", sa.BigInteger(), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("score_value", sa.Float(), nullable=True),
        sa.Column("outcome_value", sa.String(length=128), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["rubric_id"],
            ["rubrics.id"],
            name=op.f("fk_rubric_levels_rubric_id_rubrics"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rubric_levels")),
    )
    op.create_index(
        op.f("ix_rubric_levels_rubric_id"), "rubric_levels", ["rubric_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_rubric_levels_rubric_id"), table_name="rubric_levels")
    op.drop_table("rubric_levels")
    op.drop_table("rubrics")
    op.drop_index("ix_performance_criteria_embedding_hnsw", table_name="performance_criteria")
    op.drop_index(op.f("ix_performance_criteria_nos_id"), table_name="performance_criteria")
    op.drop_table("performance_criteria")
    op.drop_index(op.f("ix_qualification_nos_version_id"), table_name="qualification_nos")
    op.drop_index(op.f("ix_qualification_nos_qp_id"), table_name="qualification_nos")
    op.drop_table("qualification_nos")
    op.drop_index(
        op.f("ix_qualification_packs_version_id"), table_name="qualification_packs"
    )
    op.drop_table("qualification_packs")
    op.drop_index("uq_qualification_versions_one_active", table_name="qualification_versions")
    op.drop_index(
        op.f("ix_qualification_versions_qualification_id"),
        table_name="qualification_versions",
    )
    op.drop_table("qualification_versions")
    op.drop_index(op.f("ix_qualifications_code"), table_name="qualifications")
    op.drop_table("qualifications")
