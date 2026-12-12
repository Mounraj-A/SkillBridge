"""Create qualification_matches and worker_qualification_choices tables.

Revision ID: 0007_qualification_matching
Revises: 0006_qualification_tables
Create Date: 2026-12-04

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_qualification_matching"
down_revision: str | Sequence[str] | None = "0006_qualification_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "qualification_matches",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("qualification_version_id", sa.BigInteger(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("band", sa.String(length=16), nullable=False),
        sa.Column("matched_nos", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("unmatched_nos", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("input_skill_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("engine_version", sa.String(length=128), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "band IN ('STRONG', 'PARTIAL', 'WEAK')",
            name=op.f("ck_qualification_matches_qual_match_band"),
        ),
        sa.ForeignKeyConstraint(
            ["qualification_version_id"],
            ["qualification_versions.id"],
            name=op.f("fk_qualification_matches_qualification_version_id_qualification_versions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"],
            ["worker_profiles.id"],
            name=op.f("fk_qualification_matches_worker_id_worker_profiles"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_qualification_matches")),
    )
    op.create_index(
        op.f("ix_qualification_matches_qualification_version_id"),
        "qualification_matches",
        ["qualification_version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_qualification_matches_run_id"),
        "qualification_matches",
        ["run_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_qualification_matches_worker_id"),
        "qualification_matches",
        ["worker_id"],
        unique=False,
    )

    op.create_table(
        "worker_qualification_choices",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("qualification_version_id", sa.BigInteger(), nullable=False),
        sa.Column("match_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ("
            "'CHOSEN', 'REVIEW_REQUESTED', 'CONFIRMED_BY_ASSESSOR', 'REJECTED_BY_ASSESSOR'"
            ")",
            name=op.f("ck_worker_qualification_choices_worker_qual_choice_status"),
        ),
        sa.ForeignKeyConstraint(
            ["match_id"],
            ["qualification_matches.id"],
            name=op.f("fk_worker_qualification_choices_match_id_qualification_matches"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["qualification_version_id"],
            ["qualification_versions.id"],
            name=op.f(
                "fk_worker_qualification_choices_qualification_version_id_qualification_versions"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"],
            ["worker_profiles.id"],
            name=op.f("fk_worker_qualification_choices_worker_id_worker_profiles"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_worker_qualification_choices")),
        sa.UniqueConstraint(
            "worker_id",
            name=op.f("uq_worker_qualification_choices_worker_id"),
        ),
    )
    op.create_index(
        op.f("ix_worker_qualification_choices_match_id"),
        "worker_qualification_choices",
        ["match_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_worker_qualification_choices_qualification_version_id"),
        "worker_qualification_choices",
        ["qualification_version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_worker_qualification_choices_worker_id"),
        "worker_qualification_choices",
        ["worker_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_worker_qualification_choices_worker_id"),
        table_name="worker_qualification_choices",
    )
    op.drop_index(
        op.f("ix_worker_qualification_choices_qualification_version_id"),
        table_name="worker_qualification_choices",
    )
    op.drop_index(
        op.f("ix_worker_qualification_choices_match_id"),
        table_name="worker_qualification_choices",
    )
    op.drop_table("worker_qualification_choices")
    op.drop_index(
        op.f("ix_qualification_matches_worker_id"), table_name="qualification_matches"
    )
    op.drop_index(
        op.f("ix_qualification_matches_run_id"), table_name="qualification_matches"
    )
    op.drop_index(
        op.f("ix_qualification_matches_qualification_version_id"),
        table_name="qualification_matches",
    )
    op.drop_table("qualification_matches")
