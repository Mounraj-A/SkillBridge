"""P24 notifications, per-channel verification, preferences, deliveries, and worker appeals.

Revision ID: 0021_p24_notifications_appeals
Revises: 0020_p23_reports_and_decisions
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0021_p24_notifications_appeals"
down_revision = "0020_p23_reports_and_decisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("mobile_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "notifications",
        sa.Column("deep_link", sa.String(length=255), nullable=True),
    )

    op.create_table(
        "contact_verifications",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("contact_type", sa.String(length=16), nullable=False),
        sa.Column("contact_value", sa.String(length=255), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "contact_type IN ('EMAIL', 'MOBILE')",
            name="contact_verification_type_enum",
        ),
        sa.CheckConstraint("attempts >= 0", name="contact_verification_attempts_non_neg"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_contact_verifications_user_id",
        "contact_verifications",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "notification_templates",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False, server_default="en"),
        sa.Column("subject", sa.String(length=255), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "needs_native_review",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "channel IN ('IN_APP', 'EMAIL', 'SMS', 'WHATSAPP', 'PUSH')",
            name="notification_template_channel_enum",
        ),
        sa.CheckConstraint("language IN ('en', 'ta')", name="notification_template_lang_enum"),
        sa.CheckConstraint("version >= 1", name="notification_template_version_pos"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "event_type",
            "channel",
            "language",
            "version",
            name="uq_notification_templates_version",
        ),
    )
    op.create_index(
        "ix_notification_templates_event_type",
        "notification_templates",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        "uq_notification_templates_active",
        "notification_templates",
        ["event_type", "channel", "language"],
        unique=True,
        postgresql_where=sa.text("active IS TRUE"),
    )

    op.create_table(
        "channel_preferences",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("opted_in", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("opted_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "channel IN ('EMAIL', 'SMS', 'WHATSAPP', 'PUSH')",
            name="channel_preference_channel_enum",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "channel", name="uq_channel_preferences_user_channel"),
    )
    op.create_index(
        "ix_channel_preferences_user_id",
        "channel_preferences",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "notification_settings",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("quiet_start", sa.Time(), nullable=False, server_default="21:00:00"),
        sa.Column("quiet_end", sa.Time(), nullable=False, server_default="07:00:00"),
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default="Asia/Kolkata"),
        sa.Column(
            "muted_event_types",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )

    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("notification_id", sa.BigInteger(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("provider_message_ref", sa.String(length=255), nullable=True),
        sa.Column("suppressed_reason", sa.String(length=32), nullable=True),
        sa.Column("requested_language", sa.String(length=16), nullable=True),
        sa.Column("rendered_language", sa.String(length=16), nullable=True),
        sa.Column("fallback_used", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "channel IN ('IN_APP', 'EMAIL', 'SMS', 'WHATSAPP', 'PUSH')",
            name="notification_delivery_channel_enum",
        ),
        sa.CheckConstraint(
            "status IN ('QUEUED', 'SENDING', 'SENT', 'FAILED', 'SUPPRESSED')",
            name="notification_delivery_status_enum",
        ),
        sa.CheckConstraint(
            "suppressed_reason IS NULL OR suppressed_reason IN "
            "('NO_OPT_IN', 'MUTED', 'QUIET_HOURS_DEFERRED', 'NO_CONTACT', 'ADMIN_DISABLED')",
            name="notification_delivery_suppressed_enum",
        ),
        sa.ForeignKeyConstraint(["notification_id"], ["notifications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "notification_id", "channel", name="uq_notification_delivery_notif_channel"
        ),
    )
    op.create_index(
        "ix_notification_deliveries_notification_id",
        "notification_deliveries",
        ["notification_id"],
        unique=False,
    )
    op.create_index(
        "ix_notification_deliveries_channel",
        "notification_deliveries",
        ["channel"],
        unique=False,
    )
    op.create_index(
        "ix_notification_deliveries_status",
        "notification_deliveries",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_notification_deliveries_next_attempt_at",
        "notification_deliveries",
        ["next_attempt_at"],
        unique=False,
    )

    op.create_table(
        "worker_appeals",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("subject_type", sa.String(length=32), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=True),
        sa.Column("subject_ref", sa.String(length=64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="OPEN"),
        sa.Column("assigned_to", sa.BigInteger(), nullable=True),
        sa.Column("response_text", sa.Text(), nullable=True),
        sa.Column("internal_note", sa.Text(), nullable=True),
        sa.Column("responded_by", sa.BigInteger(), nullable=True),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "subject_type IN ('REPORT_DECISION', 'GAP_RESULT', 'TRAINING_PLAN', 'OTHER')",
            name="worker_appeals_subject_type_enum",
        ),
        sa.CheckConstraint(
            "category IS NULL OR category IN ('access', 'scheduling', 'data', 'other')",
            name="worker_appeals_category_enum",
        ),
        sa.CheckConstraint(
            "subject_type != 'OTHER' OR category IS NOT NULL",
            name="worker_appeals_other_requires_category",
        ),
        sa.CheckConstraint(
            "status IN ('OPEN', 'UNDER_REVIEW', 'RESPONDED', 'CLOSED', 'WITHDRAWN')",
            name="worker_appeals_status_enum",
        ),
        sa.ForeignKeyConstraint(["worker_id"], ["worker_profiles.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["assigned_to"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["responded_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_worker_appeals_worker_id", "worker_appeals", ["worker_id"], unique=False)
    op.create_index(
        "ix_worker_appeals_assignment_id", "worker_appeals", ["assignment_id"], unique=False
    )
    op.create_index("ix_worker_appeals_status", "worker_appeals", ["status"], unique=False)
    op.create_index(
        "uq_worker_appeals_one_active_subject",
        "worker_appeals",
        ["worker_id", "assignment_id", "subject_type", sa.text("COALESCE(subject_ref, '')")],
        unique=True,
        postgresql_where=sa.text("status IN ('OPEN', 'UNDER_REVIEW')"),
    )

    op.create_table(
        "worker_appeal_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("appeal_id", sa.BigInteger(), nullable=False),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["appeal_id"], ["worker_appeals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_worker_appeal_events_appeal_id",
        "worker_appeal_events",
        ["appeal_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_worker_appeal_events_appeal_id", table_name="worker_appeal_events")
    op.drop_table("worker_appeal_events")

    op.drop_index("uq_worker_appeals_one_active_subject", table_name="worker_appeals")
    op.drop_index("ix_worker_appeals_status", table_name="worker_appeals")
    op.drop_index("ix_worker_appeals_assignment_id", table_name="worker_appeals")
    op.drop_index("ix_worker_appeals_worker_id", table_name="worker_appeals")
    op.drop_table("worker_appeals")

    op.drop_index(
        "ix_notification_deliveries_next_attempt_at", table_name="notification_deliveries"
    )
    op.drop_index("ix_notification_deliveries_status", table_name="notification_deliveries")
    op.drop_index("ix_notification_deliveries_channel", table_name="notification_deliveries")
    op.drop_index(
        "ix_notification_deliveries_notification_id", table_name="notification_deliveries"
    )
    op.drop_table("notification_deliveries")

    op.drop_table("notification_settings")

    op.drop_index("ix_channel_preferences_user_id", table_name="channel_preferences")
    op.drop_table("channel_preferences")

    op.drop_index("uq_notification_templates_active", table_name="notification_templates")
    op.drop_index("ix_notification_templates_event_type", table_name="notification_templates")
    op.drop_table("notification_templates")

    op.drop_index("ix_contact_verifications_user_id", table_name="contact_verifications")
    op.drop_table("contact_verifications")

    op.drop_column("notifications", "deep_link")
    op.drop_column("users", "mobile_verified_at")
    op.drop_column("users", "email_verified_at")
