"""Create AI extraction and task tables.

Revision ID: 0004_create_ai_tables
Revises: 0003_worker_and_consents
Create Date: 2026-12-03

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_create_ai_tables"
down_revision: str | Sequence[str] | None = "0003_worker_and_consents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_extraction_results",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=True),
        sa.Column("input_text", sa.Text(), nullable=False),
        sa.Column("detected_language", sa.String(length=16), nullable=False),
        sa.Column("extracted_skills", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("used_fallback", sa.Boolean(), nullable=False),
        sa.Column("input_reference", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_ai_extraction_results_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"],
            ["worker_profiles.id"],
            name=op.f("fk_ai_extraction_results_worker_id_worker_profiles"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_extraction_results")),
    )
    op.create_index(
        op.f("ix_ai_extraction_results_user_id"),
        "ai_extraction_results",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ai_extraction_results_worker_id"),
        "ai_extraction_results",
        ["worker_id"],
        unique=False,
    )

    op.create_table(
        "ai_tasks",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("task_type", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("language_hint", sa.String(length=16), nullable=True),
        sa.Column("storage_key", sa.String(length=512), nullable=True),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("model_name", sa.String(length=128), nullable=True),
        sa.Column("model_version", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'PROCESSING', 'COMPLETED', 'FAILED')",
            name=op.f("ck_ai_tasks_ai_task_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_ai_tasks_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_tasks")),
        sa.UniqueConstraint("task_id", name=op.f("uq_ai_tasks_task_id")),
    )
    op.create_index(op.f("ix_ai_tasks_task_id"), "ai_tasks", ["task_id"], unique=False)
    op.create_index(op.f("ix_ai_tasks_user_id"), "ai_tasks", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_ai_tasks_user_id"), table_name="ai_tasks")
    op.drop_index(op.f("ix_ai_tasks_task_id"), table_name="ai_tasks")
    op.drop_table("ai_tasks")
    op.drop_index(op.f("ix_ai_extraction_results_worker_id"), table_name="ai_extraction_results")
    op.drop_index(op.f("ix_ai_extraction_results_user_id"), table_name="ai_extraction_results")
    op.drop_table("ai_extraction_results")
