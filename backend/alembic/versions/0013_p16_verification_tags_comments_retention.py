"""Add P16 segment soft-delete/range flag, verification flag, comments, and retention settings.

Revision ID: 0013_p16_evidence_verify
Revises: 0012_p14_media_processing
Create Date: 2026-12-07

"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0013_p16_evidence_verify"
down_revision: str | Sequence[str] | None = "0012_p14_media_processing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEFAULT_RETENTION_NOTE = (
    "Default policy baseline; confirm legal and statutory retention requirements "
    "before enabling automated deletion."
)


def upgrade() -> None:
    op.add_column(
        "evidence_segments",
        sa.Column(
            "range_unverified",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "evidence_segments",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "evidence_segments",
        sa.Column(
            "deleted_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_evidence_segments_deleted_at",
        "evidence_segments",
        ["deleted_at"],
        unique=False,
    )

    op.add_column(
        "evidence_verifications",
        sa.Column(
            "decided_after_submission",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )

    op.create_table(
        "evidence_comments",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "evidence_id",
            sa.BigInteger(),
            sa.ForeignKey("evidence.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "author_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("at_sec", sa.Integer(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("at_sec IS NULL OR at_sec >= 0", name="evidence_comment_at_sec_non_neg"),
    )
    op.create_index(
        "ix_evidence_comments_evidence_id",
        "evidence_comments",
        ["evidence_id"],
        unique=False,
    )
    op.create_index(
        "ix_evidence_comments_author_id",
        "evidence_comments",
        ["author_id"],
        unique=False,
    )

    op.create_table(
        "evidence_retention_settings",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("evidence_type", sa.String(length=16), nullable=False),
        sa.Column("retention_days", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "updated_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("evidence_type", name="uq_evidence_retention_settings_evidence_type"),
        sa.CheckConstraint(
            "evidence_type IN ('VIDEO', 'PHOTO', 'AUDIO', 'DOC')",
            name="evidence_retention_type_enum",
        ),
        sa.CheckConstraint(
            "retention_days >= 30 AND retention_days <= 3650",
            name="evidence_retention_days_bounds",
        ),
    )

    retention_table = sa.table(
        "evidence_retention_settings",
        sa.column("evidence_type", sa.String(length=16)),
        sa.column("retention_days", sa.Integer()),
        sa.column("notes", sa.Text()),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(UTC)
    op.bulk_insert(
        retention_table,
        [
            {
                "evidence_type": "VIDEO",
                "retention_days": 1825,
                "notes": _DEFAULT_RETENTION_NOTE,
                "updated_at": now,
            },
            {
                "evidence_type": "PHOTO",
                "retention_days": 1825,
                "notes": _DEFAULT_RETENTION_NOTE,
                "updated_at": now,
            },
            {
                "evidence_type": "AUDIO",
                "retention_days": 1825,
                "notes": _DEFAULT_RETENTION_NOTE,
                "updated_at": now,
            },
            {
                "evidence_type": "DOC",
                "retention_days": 2555,
                "notes": _DEFAULT_RETENTION_NOTE,
                "updated_at": now,
            },
        ],
    )


def downgrade() -> None:
    op.drop_table("evidence_retention_settings")

    op.drop_index("ix_evidence_comments_author_id", table_name="evidence_comments")
    op.drop_index("ix_evidence_comments_evidence_id", table_name="evidence_comments")
    op.drop_table("evidence_comments")

    op.drop_column("evidence_verifications", "decided_after_submission")

    op.drop_index("ix_evidence_segments_deleted_at", table_name="evidence_segments")
    op.drop_column("evidence_segments", "deleted_by")
    op.drop_column("evidence_segments", "deleted_at")
    op.drop_column("evidence_segments", "range_unverified")
