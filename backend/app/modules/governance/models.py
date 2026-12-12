from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AIModelRegistry(Base):
    """Monitoring-only registry of rule engines and ML/AI components."""

    __tablename__ = "ai_model_registry"
    __table_args__ = (
        UniqueConstraint("name", "kind", "version", name="uq_ai_model_registry_identity"),
        CheckConstraint(
            "kind IN ('RULE_ENGINE', 'EMBEDDING', 'SPEECH', 'VIDEO_QA', 'OTHER')",
            name="ai_model_registry_kind_enum",
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'RETIRED')",
            name="ai_model_registry_status_enum",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    registered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIRequestLog(Base):
    """
    Privacy-safe AI/rule invocation telemetry row.
    Stores ONLY component, model reference, outcome, latency, and timestamp.
    ZERO user IDs, prompts, text inputs, outputs, or file references.
    Retention policy: AI_REQUEST_LOG_RETENTION_DAYS (default 30 days) after daily rollup.
    """

    __tablename__ = "ai_request_log"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('OK', 'ERROR', 'TIMEOUT', 'CONSENT_BLOCKED')",
            name="ai_request_log_outcome_enum",
        ),
        Index("ix_ai_request_log_component_created", "component", "created_at"),
        Index("ix_ai_request_log_outcome_created", "outcome", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    component: Mapped[str] = mapped_column(String(64), nullable=False)
    model_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("ai_model_registry.id", ondelete="SET NULL"),
        nullable=True,
    )
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class AIRequestDailyRollup(Base):
    """
    Daily aggregate metrics rollup per (bucket_date, component, model_id, outcome).
    Maintained non-blockingly alongside ai_request_log to bound raw log growth.
    """

    __tablename__ = "ai_request_daily_rollup"
    __table_args__ = (
        UniqueConstraint(
            "bucket_date",
            "component",
            "model_key",
            "outcome",
            name="uq_ai_request_daily_rollup_bucket",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    bucket_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    component: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    model_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("ai_model_registry.id", ondelete="SET NULL"),
        nullable=True,
    )
    model_key: Mapped[str] = mapped_column(String(64), nullable=False, default="none")
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    max_latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class AIEvaluationRecord(Base):
    """Uploaded offline/benchmark evaluation metrics linked to a registered model."""

    __tablename__ = "ai_evaluation_records"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    model_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("ai_model_registry.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    dataset_label: Mapped[str] = mapped_column(String(160), nullable=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class CorrectionRequest(Base):
    """
    Maker-checker approval workflow for post-submission RESULT and support corrections.
    RESULT approvals route strictly through ScoringService/AssessmentCorrection on apply;
    support corrections (EVIDENCE_VERIFICATION, OTHER_VERIFIED_RECORD) remain audited records
    where direct automatic mutation is not supported.
    """

    __tablename__ = "correction_requests"
    __table_args__ = (
        CheckConstraint(
            "subject_type IN ('RESULT', 'EVIDENCE_VERIFICATION', 'OTHER_VERIFIED_RECORD')",
            name="correction_req_subject_type",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED', 'APPLIED', 'WITHDRAWN', 'EXPIRED')",
            name="correction_req_status",
        ),
        Index(
            "uq_correction_requests_one_pending",
            "subject_type",
            "subject_id",
            unique=True,
            postgresql_where=text("status = 'PENDING'"),
        ),
        Index("ix_correction_requests_assn_status", "assignment_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    subject_type: Mapped[str] = mapped_column(String(36), nullable=False)
    subject_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
    )
    requested_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_change: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    original_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    decided_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_ref: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class RetentionRun(Base):
    """
    Execution and dry-run ledger for the strictly scoped data retention purge job.
    """

    __tablename__ = "retention_runs"
    __table_args__ = (
        CheckConstraint(
            "mode IN ('DRY_RUN', 'EXECUTE')",
            name="retention_run_mode",
        ),
        CheckConstraint(
            "status IN ('COMPLETED', 'PARTIAL', 'FAILED', 'BLOCKED')",
            name="retention_run_status",
        ),
        Index("ix_retention_runs_mode_started", "mode", "started_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    started_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    second_approver_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="DRY_RUN")
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="COMPLETED")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    recent_backup_confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    confirmation_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    confirmation_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    confirmation_consumed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    dry_run_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("retention_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SystemSetting(Base):
    """
    Mutable platform governance & policy parameters (bounds enforced in code; audited).
    Security setting updates take effect on NEW sessions only.
    """

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(96), primary_key=True)
    value_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    is_security: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    updated_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
