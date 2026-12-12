"""Add assessment instructions, qualification choice review fields, and document access logs.

Revision ID: 0009_p11_assessor_review_docs
Revises: 0008_assessors_and_assessments
Create Date: 2026-12-05

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_p11_assessor_review_docs"
down_revision: str | Sequence[str] | None = "0008_assessors_and_assessments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "assessment_assignments",
        sa.Column("instructions", sa.Text(), nullable=True),
    )

    op.add_column(
        "worker_qualification_choices",
        sa.Column("assessor_review_note", sa.Text(), nullable=True),
    )
    op.add_column(
        "worker_qualification_choices",
        sa.Column("reviewed_by", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "worker_qualification_choices",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "worker_qualification_choices",
        sa.Column("info_requested_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_worker_qual_choice_reviewed_by_users",
        "worker_qualification_choices",
        "users",
        ["reviewed_by"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.create_table(
        "document_access_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("accessor_user_id", sa.BigInteger(), nullable=False),
        sa.Column("expires_in_seconds", sa.Integer(), nullable=False),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("device", sa.String(length=256), nullable=True),
        sa.Column("accessed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["accessor_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["document_id"], ["worker_documents.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["worker_id"], ["worker_profiles.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_document_access_logs_accessor_user_id"),
        "document_access_logs",
        ["accessor_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_document_access_logs_assignment_id"),
        "document_access_logs",
        ["assignment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_document_access_logs_document_id"),
        "document_access_logs",
        ["document_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_document_access_logs_worker_id"),
        "document_access_logs",
        ["worker_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_document_access_logs_worker_id"), table_name="document_access_logs")
    op.drop_index(op.f("ix_document_access_logs_document_id"), table_name="document_access_logs")
    op.drop_index(op.f("ix_document_access_logs_assignment_id"), table_name="document_access_logs")
    op.drop_index(
        op.f("ix_document_access_logs_accessor_user_id"), table_name="document_access_logs"
    )
    op.drop_table("document_access_logs")

    op.drop_constraint(
        "fk_worker_qual_choice_reviewed_by_users",
        "worker_qualification_choices",
        type_="foreignkey",
    )
    op.drop_column("worker_qualification_choices", "info_requested_at")
    op.drop_column("worker_qualification_choices", "reviewed_at")
    op.drop_column("worker_qualification_choices", "reviewed_by")
    op.drop_column("worker_qualification_choices", "assessor_review_note")

    op.drop_column("assessment_assignments", "instructions")
