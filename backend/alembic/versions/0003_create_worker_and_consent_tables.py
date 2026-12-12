"""Create worker and consent tables.

Revision ID: 0003_create_worker_and_consent_tables
Revises: 0002_create_audit_logs
Create Date: 2026-12-03

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_worker_and_consents"
down_revision: str | Sequence[str] | None = "0002_create_audit_logs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("mobile", sa.String(length=32), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("password_hash", sa.String(length=255), nullable=True),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
        sa.UniqueConstraint("mobile", name=op.f("uq_users_mobile")),
    )
    op.create_index(op.f("ix_users_role"), "users", ["role"], unique=False)

    op.create_table(
        "consents",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("consent_type", sa.String(length=32), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("granted", sa.Boolean(), nullable=False),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("device", sa.String(length=256), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "consent_type IN ('DATA', 'MEDIA', 'GPS', 'AI', 'RESEARCH')",
            name=op.f("ck_consents_consent_type_enum"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_consents_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_consents")),
    )
    op.create_index(
        op.f("ix_consents_consent_type"), "consents", ["consent_type"], unique=False
    )
    op.create_index(op.f("ix_consents_user_id"), "consents", ["user_id"], unique=False)

    op.create_table(
        "worker_profiles",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("trade", sa.String(length=128), nullable=True),
        sa.Column("years_experience", sa.Float(), nullable=True),
        sa.Column("location", sa.String(length=255), nullable=True),
        sa.Column("dob", sa.Date(), nullable=True),
        sa.Column("gender", sa.String(length=32), nullable=True),
        sa.Column("preferred_language", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_worker_profiles_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_worker_profiles")),
        sa.UniqueConstraint("user_id", name=op.f("uq_worker_profiles_user_id")),
    )
    op.create_index(
        op.f("ix_worker_profiles_user_id"), "worker_profiles", ["user_id"], unique=False
    )

    op.create_table(
        "data_deletion_requests",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'COMPLETED', 'REJECTED')",
            name=op.f("ck_data_deletion_requests_deletion_req_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_data_deletion_requests_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"],
            ["worker_profiles.id"],
            name=op.f("fk_data_deletion_requests_worker_id_worker_profiles"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_data_deletion_requests")),
    )
    op.create_index(
        op.f("ix_data_deletion_requests_user_id"),
        "data_deletion_requests",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_data_deletion_requests_worker_id"),
        "data_deletion_requests",
        ["worker_id"],
        unique=False,
    )

    op.create_table(
        "work_experiences",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("trade", sa.String(length=128), nullable=True),
        sa.Column("role_title", sa.String(length=255), nullable=True),
        sa.Column("employer_name", sa.String(length=255), nullable=True),
        sa.Column("years_experience", sa.Float(), nullable=True),
        sa.Column("daily_activities", sa.Text(), nullable=True),
        sa.Column("original_description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'SUBMITTED')",
            name=op.f("ck_work_experiences_work_exp_status"),
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"],
            ["worker_profiles.id"],
            name=op.f("fk_work_experiences_worker_id_worker_profiles"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_work_experiences")),
    )
    op.create_index(
        op.f("ix_work_experiences_worker_id"),
        "work_experiences",
        ["worker_id"],
        unique=False,
    )

    op.create_table(
        "worker_documents",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("doc_type", sa.String(length=64), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["worker_id"],
            ["worker_profiles.id"],
            name=op.f("fk_worker_documents_worker_id_worker_profiles"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_worker_documents")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_worker_documents_storage_key")),
    )
    op.create_index(
        op.f("ix_worker_documents_worker_id"),
        "worker_documents",
        ["worker_id"],
        unique=False,
    )

    op.create_table(
        "worker_skills",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("skill_name", sa.String(length=255), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "source IN ('AI', 'MANUAL')",
            name=op.f("ck_worker_skills_worker_skill_source"),
        ),
        sa.CheckConstraint(
            "status IN ('DECLARED', 'CONFIRMED', 'REMOVED')",
            name=op.f("ck_worker_skills_worker_skill_status"),
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"],
            ["worker_profiles.id"],
            name=op.f("fk_worker_skills_worker_id_worker_profiles"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_worker_skills")),
    )
    op.create_index(
        op.f("ix_worker_skills_worker_id"), "worker_skills", ["worker_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_worker_skills_worker_id"), table_name="worker_skills")
    op.drop_table("worker_skills")
    op.drop_index(op.f("ix_worker_documents_worker_id"), table_name="worker_documents")
    op.drop_table("worker_documents")
    op.drop_index(op.f("ix_work_experiences_worker_id"), table_name="work_experiences")
    op.drop_table("work_experiences")
    op.drop_index(
        op.f("ix_data_deletion_requests_worker_id"),
        table_name="data_deletion_requests",
    )
    op.drop_index(
        op.f("ix_data_deletion_requests_user_id"),
        table_name="data_deletion_requests",
    )
    op.drop_table("data_deletion_requests")
    op.drop_index(op.f("ix_worker_profiles_user_id"), table_name="worker_profiles")
    op.drop_table("worker_profiles")
    op.drop_index(op.f("ix_consents_user_id"), table_name="consents")
    op.drop_index(op.f("ix_consents_consent_type"), table_name="consents")
    op.drop_table("consents")
    op.drop_index(op.f("ix_users_role"), table_name="users")
    op.drop_table("users")
