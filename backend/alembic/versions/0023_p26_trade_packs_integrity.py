"""P26 trade packs, skill taxonomies, and extended evidence integrity flags.

Revision ID: 0023_p26_trade_packs_integrity
Revises: 0022_p25_analytics_governance
Create Date: 2026-12-10
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0023_p26_trade_packs_integrity"
down_revision = "0022_p25_analytics_governance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "skill_taxonomies",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("trade", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("is_illustrative", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "skills_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("imported_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["imported_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("trade", "version", name="uq_skill_taxonomies_trade_version"),
    )
    op.create_index("ix_skill_taxonomies_trade", "skill_taxonomies", ["trade"], unique=False)
    op.create_index(
        "ix_skill_taxonomies_trade_active",
        "skill_taxonomies",
        ["trade", "is_active"],
        unique=False,
    )

    op.create_table(
        "trade_packs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("trade", sa.String(length=64), nullable=False),
        sa.Column("sector", sa.String(length=128), nullable=False),
        sa.Column("nsqf_level", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="IMPORTED"),
        sa.Column("qualification_version_id", sa.BigInteger(), nullable=True),
        sa.Column("taxonomy_id", sa.BigInteger(), nullable=True),
        sa.Column("taxonomy_version", sa.String(length=64), nullable=True),
        sa.Column("is_illustrative", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("source_filename", sa.String(length=255), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "summary_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("imported_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["imported_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["qualification_version_id"], ["qualification_versions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["taxonomy_id"], ["skill_taxonomies.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code", "version", name="uq_trade_packs_code_version"),
        sa.CheckConstraint("status IN ('IMPORTED')", name="trade_packs_status_enum"),
    )
    op.create_index("ix_trade_packs_trade", "trade_packs", ["trade"], unique=False)
    op.create_index(
        "ix_trade_packs_qualification_version_id",
        "trade_packs",
        ["qualification_version_id"],
        unique=False,
    )

    op.create_table(
        "evidence_integrity_flags",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("evidence_id", sa.BigInteger(), nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("flag_type", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="ADVISORY"),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column(
            "thresholds_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "details_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("evidence_id", "flag_type", name="uq_evidence_integrity_flag_type"),
        sa.CheckConstraint(
            "flag_type IN ("
            "'DUPLICATE_HASH', "
            "'OUTSIDE_ASSESSMENT_WINDOW', "
            "'SHARED_DEVICE_ACROSS_WORKERS', "
            "'METADATA_ODDITY', "
            "'REPEATED_REJECTED_EVIDENCE'"
            ")",
            name="evidence_integrity_flag_type_enum",
        ),
        sa.CheckConstraint(
            "severity IN ('ADVISORY')", name="evidence_integrity_flag_severity_enum"
        ),
    )
    op.create_index(
        "ix_evidence_integrity_flags_evidence_id",
        "evidence_integrity_flags",
        ["evidence_id"],
        unique=False,
    )
    op.create_index(
        "ix_evidence_integrity_flags_assignment_id",
        "evidence_integrity_flags",
        ["assignment_id"],
        unique=False,
    )
    op.create_index(
        "ix_evidence_integrity_flags_assignment_type",
        "evidence_integrity_flags",
        ["assignment_id", "flag_type"],
        unique=False,
    )
    op.create_index(
        "ix_evidence_device_created",
        "evidence",
        ["device_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_evidence_device_created", table_name="evidence")
    op.drop_index(
        "ix_evidence_integrity_flags_assignment_type", table_name="evidence_integrity_flags"
    )
    op.drop_index(
        "ix_evidence_integrity_flags_assignment_id", table_name="evidence_integrity_flags"
    )
    op.drop_index(
        "ix_evidence_integrity_flags_evidence_id", table_name="evidence_integrity_flags"
    )
    op.drop_table("evidence_integrity_flags")

    op.drop_index("ix_trade_packs_qualification_version_id", table_name="trade_packs")
    op.drop_index("ix_trade_packs_trade", table_name="trade_packs")
    op.drop_table("trade_packs")

    op.drop_index("ix_skill_taxonomies_trade_active", table_name="skill_taxonomies")
    op.drop_index("ix_skill_taxonomies_trade", table_name="skill_taxonomies")
    op.drop_table("skill_taxonomies")
