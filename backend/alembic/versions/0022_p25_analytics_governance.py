"""P25 analytics cache, AI registry & monitoring, maker-checker corrections, retention & settings.

Revision ID: 0022_p25_analytics_governance
Revises: 0021_p24_notifications_appeals
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0022_p25_analytics_governance"
down_revision = "0021_p24_notifications_appeals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_model_registry",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ACTIVE"),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", "kind", "version", name="uq_ai_model_registry_identity"),
        sa.CheckConstraint(
            "kind IN ('RULE_ENGINE', 'EMBEDDING', 'SPEECH', 'VIDEO_QA', 'OTHER')",
            name="ai_model_registry_kind_enum",
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'RETIRED')",
            name="ai_model_registry_status_enum",
        ),
    )

    op.create_table(
        "ai_request_log",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("component", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.BigInteger(), nullable=True),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["model_id"], ["ai_model_registry.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "outcome IN ('OK', 'ERROR', 'TIMEOUT', 'CONSENT_BLOCKED')",
            name="ai_request_log_outcome_enum",
        ),
    )
    op.create_index(
        "ix_ai_request_log_component_created",
        "ai_request_log",
        ["component", "created_at"],
    )
    op.create_index(
        "ix_ai_request_log_outcome_created",
        "ai_request_log",
        ["outcome", "created_at"],
    )

    op.create_table(
        "ai_request_daily_rollup",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("bucket_date", sa.Date(), nullable=False),
        sa.Column("component", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.BigInteger(), nullable=True),
        sa.Column("model_key", sa.String(length=64), nullable=False, server_default="none"),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_latency_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("max_latency_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["model_id"], ["ai_model_registry.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "bucket_date",
            "component",
            "model_key",
            "outcome",
            name="uq_ai_request_daily_rollup_bucket",
        ),
    )
    op.create_index(
        "ix_ai_request_daily_rollup_bucket_date", "ai_request_daily_rollup", ["bucket_date"]
    )
    op.create_index(
        "ix_ai_request_daily_rollup_component", "ai_request_daily_rollup", ["component"]
    )

    op.create_table(
        "ai_evaluation_records",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("model_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("dataset_label", sa.String(length=160), nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "is_synthetic", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("uploaded_by", sa.BigInteger(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["model_id"], ["ai_model_registry.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["uploaded_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_evaluation_records_model_id", "ai_evaluation_records", ["model_id"])

    op.create_table(
        "correction_requests",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("subject_type", sa.String(length=36), nullable=False),
        sa.Column("subject_id", sa.BigInteger(), nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), nullable=False),
        sa.Column("requested_by", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("proposed_change", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("original_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("decided_by", sa.BigInteger(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_ref", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["assessment_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "subject_type IN ('RESULT', 'EVIDENCE_VERIFICATION', 'OTHER_VERIFIED_RECORD')",
            name="correction_req_subject_type",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED', 'APPLIED', 'WITHDRAWN', 'EXPIRED')",
            name="correction_req_status",
        ),
    )
    op.create_index(
        "uq_correction_requests_one_pending",
        "correction_requests",
        ["subject_type", "subject_id"],
        unique=True,
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.create_index(
        "ix_correction_requests_assn_status",
        "correction_requests",
        ["assignment_id", "status"],
    )
    op.create_index("ix_correction_requests_requested_by", "correction_requests", ["requested_by"])

    op.create_table(
        "retention_runs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("started_by", sa.BigInteger(), nullable=False),
        sa.Column("second_approver_id", sa.BigInteger(), nullable=True),
        sa.Column("mode", sa.String(length=16), nullable=False, server_default="DRY_RUN"),
        sa.Column("scope", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("counts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="COMPLETED"),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "recent_backup_confirmed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("confirmation_ref", sa.String(length=128), nullable=True),
        sa.Column("confirmation_token_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "confirmation_consumed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("dry_run_id", sa.BigInteger(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["started_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["second_approver_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dry_run_id"], ["retention_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("mode IN ('DRY_RUN', 'EXECUTE')", name="retention_run_mode"),
        sa.CheckConstraint(
            "status IN ('COMPLETED', 'PARTIAL', 'FAILED', 'BLOCKED')",
            name="retention_run_status",
        ),
    )
    op.create_index("ix_retention_runs_mode_started", "retention_runs", ["mode", "started_at"])

    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(length=96), nullable=False),
        sa.Column("value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column(
            "is_security", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_index("ix_system_settings_category", "system_settings", ["category"])

    op.create_table(
        "analytics_cache",
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ttl_seconds", sa.Integer(), nullable=False, server_default="300"),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_index("ix_analytics_cache_computed_at", "analytics_cache", ["computed_at"])

    # Read-analytics & retention performance indexes on existing tables (Override 7)
    op.create_index("ix_users_created_at", "users", ["created_at"])
    op.create_index(
        "ix_assessment_status_history_at",
        "assessment_status_history",
        ["assignment_id", "to_status", "at"],
    )
    op.create_index("ix_evidence_status_created_at", "evidence", ["status", "created_at"])
    op.create_index(
        "ix_notification_deliveries_status_queued_at",
        "notification_deliveries",
        ["status", "queued_at"],
    )
    op.create_index(
        "ix_sync_operations_outcome_created_at",
        "sync_operations",
        ["outcome", "created_at"],
    )
    op.create_index(
        "ix_sync_conflicts_resolved_at", "sync_conflicts", ["status", "resolved_at"]
    )
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_audit_logs_created_at", table_name="audit_logs")
    op.drop_index("ix_sync_conflicts_resolved_at", table_name="sync_conflicts")
    op.drop_index("ix_sync_operations_outcome_created_at", table_name="sync_operations")
    op.drop_index(
        "ix_notification_deliveries_status_queued_at",
        table_name="notification_deliveries",
    )
    op.drop_index("ix_evidence_status_created_at", table_name="evidence")
    op.drop_index(
        "ix_assessment_status_history_at",
        table_name="assessment_status_history",
    )
    op.drop_index("ix_users_created_at", table_name="users")

    op.drop_index("ix_analytics_cache_computed_at", table_name="analytics_cache")
    op.drop_table("analytics_cache")
    op.drop_index("ix_system_settings_category", table_name="system_settings")
    op.drop_table("system_settings")
    op.drop_index("ix_retention_runs_mode_started", table_name="retention_runs")
    op.drop_table("retention_runs")
    op.drop_index("ix_correction_requests_requested_by", table_name="correction_requests")
    op.drop_index("ix_correction_requests_assn_status", table_name="correction_requests")
    op.drop_index("uq_correction_requests_one_pending", table_name="correction_requests")
    op.drop_table("correction_requests")
    op.drop_index("ix_ai_evaluation_records_model_id", table_name="ai_evaluation_records")
    op.drop_table("ai_evaluation_records")
    op.drop_index("ix_ai_request_daily_rollup_component", table_name="ai_request_daily_rollup")
    op.drop_index("ix_ai_request_daily_rollup_bucket_date", table_name="ai_request_daily_rollup")
    op.drop_table("ai_request_daily_rollup")
    op.drop_index("ix_ai_request_log_outcome_created", table_name="ai_request_log")
    op.drop_index("ix_ai_request_log_component_created", table_name="ai_request_log")
    op.drop_table("ai_request_log")
    op.drop_table("ai_model_registry")
