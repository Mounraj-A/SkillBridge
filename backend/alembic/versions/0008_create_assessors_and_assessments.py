"""Create assessor profiles, credentials, availability, assignments, tasks, history, notifications.

Revision ID: 0008_assessors_and_assessments
Revises: 0007_qualification_matching
Create Date: 2026-12-05

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_assessors_and_assessments"
down_revision: str | Sequence[str] | None = "0007_qualification_matching"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ASSIGNMENT_STATUSES = (
    "'APPROVED', 'ASSESSMENT_ASSIGNED', 'AWAITING_FINAL_DECISION', 'CANCELLED', "
    "'DRAFT', 'GAP_ANALYSIS_DONE', 'IN_PROGRESS', 'PROFILE_SUBMITTED', "
    "'QUALIFICATION_UNDER_REVIEW', 'REASSESSMENT_REQUIRED', 'REJECTED', "
    "'SCHEDULED', 'SUBMITTED_BY_ASSESSOR', 'UNDER_REVIEW'"
)


def upgrade() -> None:
    op.create_table(
        "assessor_profiles",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "trade_specialisations",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("region", sa.String(length=128), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_assessor_profiles_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assessor_profiles")),
        sa.UniqueConstraint("user_id", name=op.f("uq_assessor_profiles_user_id")),
    )
    op.create_index(
        op.f("ix_assessor_profiles_user_id"), "assessor_profiles", ["user_id"], unique=True
    )

    op.create_table(
        "assessor_credentials",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assessor_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("credential_type", sa.String(length=128), nullable=False),
        sa.Column("issuer", sa.String(length=255), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("verified_by", sa.BigInteger(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'VERIFIED', 'REJECTED', 'EXPIRED')",
            name=op.f("ck_assessor_credentials_assessor_credential_status"),
        ),
        sa.ForeignKeyConstraint(
            ["assessor_id"],
            ["assessor_profiles.id"],
            name=op.f("fk_assessor_credentials_assessor_id_assessor_profiles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by"],
            ["users.id"],
            name=op.f("fk_assessor_credentials_verified_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assessor_credentials")),
    )
    op.create_index(
        op.f("ix_assessor_credentials_assessor_id"),
        "assessor_credentials",
        ["assessor_id"],
        unique=False,
    )

    op.create_table(
        "assessor_availability",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assessor_id", sa.BigInteger(), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["assessor_id"],
            ["assessor_profiles.id"],
            name=op.f("fk_assessor_availability_assessor_id_assessor_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assessor_availability")),
    )
    op.create_index(
        op.f("ix_assessor_availability_assessor_id"),
        "assessor_availability",
        ["assessor_id"],
        unique=False,
    )

    op.create_table(
        "assessment_assignments",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("assessor_id", sa.BigInteger(), nullable=True),
        sa.Column("qualification_id", sa.BigInteger(), nullable=False),
        sa.Column("qualification_version_id", sa.BigInteger(), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("venue", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"status IN ({_ASSIGNMENT_STATUSES})",
            name=op.f("ck_assessment_assignments_assessment_assignment_status"),
        ),
        sa.CheckConstraint(
            "mode IN ('ONLINE', 'OFFLINE', 'HYBRID')",
            name=op.f("ck_assessment_assignments_assessment_assignment_mode"),
        ),
        sa.CheckConstraint(
            "duration_minutes > 0",
            name=op.f("ck_assessment_assignments_assessment_duration_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["assessor_id"],
            ["assessor_profiles.id"],
            name=op.f("fk_assessment_assignments_assessor_id_assessor_profiles"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_assessment_assignments_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["qualification_id"],
            ["qualifications.id"],
            name=op.f("fk_assessment_assignments_qualification_id_qualifications"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["qualification_version_id"],
            ["qualification_versions.id"],
            name=op.f("fk_assessment_assignments_qualification_version_id_qualification_versions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"],
            ["worker_profiles.id"],
            name=op.f("fk_assessment_assignments_worker_id_worker_profiles"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assessment_assignments")),
    )
    op.create_index(
        op.f("ix_assessment_assignments_assessor_id"),
        "assessment_assignments",
        ["assessor_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_assessment_assignments_qualification_id"),
        "assessment_assignments",
        ["qualification_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_assessment_assignments_qualification_version_id"),
        "assessment_assignments",
        ["qualification_version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_assessment_assignments_worker_id"),
        "assessment_assignments",
        ["worker_id"],
        unique=False,
    )
    op.create_index(
        "uq_open_assignment_worker_qual",
        "assessment_assignments",
        ["worker_id", "qualification_id"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('APPROVED', 'REJECTED', 'CANCELLED')"),
    )

    op.create_table(
        "assessment_tasks",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("nos_id", sa.BigInteger(), nullable=False),
        sa.Column("nos_code", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["assignment_id"],
            ["assessment_assignments.id"],
            name=op.f("fk_assessment_tasks_assignment_id_assessment_assignments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["nos_id"],
            ["qualification_nos.id"],
            name=op.f("fk_assessment_tasks_nos_id_qualification_nos"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assessment_tasks")),
    )
    op.create_index(
        op.f("ix_assessment_tasks_assignment_id"),
        "assessment_tasks",
        ["assignment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_assessment_tasks_nos_id"), "assessment_tasks", ["nos_id"], unique=False
    )

    op.create_table(
        "assessment_status_history",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_assessment_status_history_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id"],
            ["assessment_assignments.id"],
            name=op.f("fk_assessment_status_history_assignment_id_assessment_assignments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assessment_status_history")),
    )
    op.create_index(
        op.f("ix_assessment_status_history_assignment_id"),
        "assessment_status_history",
        ["assignment_id"],
        unique=False,
    )

    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("notification_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_notifications_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index(
        op.f("ix_notifications_user_id"), "notifications", ["user_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_notifications_user_id"), table_name="notifications")
    op.drop_table("notifications")
    op.drop_index(
        op.f("ix_assessment_status_history_assignment_id"),
        table_name="assessment_status_history",
    )
    op.drop_table("assessment_status_history")
    op.drop_index(op.f("ix_assessment_tasks_nos_id"), table_name="assessment_tasks")
    op.drop_index(op.f("ix_assessment_tasks_assignment_id"), table_name="assessment_tasks")
    op.drop_table("assessment_tasks")
    op.drop_index("uq_open_assignment_worker_qual", table_name="assessment_assignments")
    op.drop_index(
        op.f("ix_assessment_assignments_worker_id"), table_name="assessment_assignments"
    )
    op.drop_index(
        op.f("ix_assessment_assignments_qualification_version_id"),
        table_name="assessment_assignments",
    )
    op.drop_index(
        op.f("ix_assessment_assignments_qualification_id"),
        table_name="assessment_assignments",
    )
    op.drop_index(
        op.f("ix_assessment_assignments_assessor_id"), table_name="assessment_assignments"
    )
    op.drop_table("assessment_assignments")
    op.drop_index(
        op.f("ix_assessor_availability_assessor_id"), table_name="assessor_availability"
    )
    op.drop_table("assessor_availability")
    op.drop_index(
        op.f("ix_assessor_credentials_assessor_id"), table_name="assessor_credentials"
    )
    op.drop_table("assessor_credentials")
    op.drop_index(op.f("ix_assessor_profiles_user_id"), table_name="assessor_profiles")
    op.drop_table("assessor_profiles")
