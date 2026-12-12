import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.modules.assessments.state_machine import ALL_ASSESSMENT_STATUSES

_STATUS_CHECK_SQL = (
    "status IN (" + ", ".join(f"'{s}'" for s in sorted(ALL_ASSESSMENT_STATUSES)) + ")"
)


class AssessmentAssignment(Base):
    """Assessment lifecycle record with pinned qualification version and optimistic locking."""

    __tablename__ = "assessment_assignments"
    __table_args__ = (
        CheckConstraint(_STATUS_CHECK_SQL, name="assessment_assignment_status"),
        CheckConstraint(
            "mode IN ('ONLINE', 'OFFLINE', 'HYBRID')",
            name="assessment_assignment_mode",
        ),
        CheckConstraint("duration_minutes > 0", name="assessment_duration_positive"),
        Index(
            "uq_open_assignment_worker_qual",
            "worker_id",
            "qualification_id",
            unique=True,
            postgresql_where=text("status NOT IN ('APPROVED', 'REJECTED', 'CANCELLED')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    worker_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worker_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    assessor_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("assessor_profiles.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    qualification_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualifications.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    qualification_version_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualification_versions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="OFFLINE")
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    venue: Mapped[str | None] = mapped_column(String(255), nullable=True)
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PROFILE_SUBMITTED"
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_synthetic: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false"), index=True
    )
    created_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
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

    __mapper_args__ = {"version_id_col": version}

    worker = relationship("WorkerProfile")
    assessor = relationship("AssessorProfile")
    qualification = relationship("Qualification")
    qualification_version = relationship("QualificationVersion")
    tasks: Mapped[list["AssessmentTask"]] = relationship(
        back_populates="assignment",
        order_by="AssessmentTask.sort_order.asc(), AssessmentTask.id.asc()",
        cascade="all, delete-orphan",
    )
    history: Mapped[list["AssessmentStatusHistory"]] = relationship(
        back_populates="assignment",
        order_by="AssessmentStatusHistory.at.asc(), AssessmentStatusHistory.id.asc()",
        cascade="all, delete-orphan",
    )


class AssessmentTask(Base):
    """One assessment task per NOS generated from the pinned qualification version."""

    __tablename__ = "assessment_tasks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    nos_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualification_nos.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    nos_code: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    assignment: Mapped[AssessmentAssignment] = relationship(back_populates="tasks")
    nos = relationship("QualificationNOS")


class AssessmentStatusHistory(Base):
    """Immutable log of every assessment status transition."""

    __tablename__ = "assessment_status_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    assignment: Mapped[AssessmentAssignment] = relationship(back_populates="history")


class Notification(Base):
    """In-app notification record (minimal data only; delivery deferred to P24)."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index(
            "uq_notifications_dedup_key",
            "dedup_key",
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    notification_type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    deep_link: Mapped[str | None] = mapped_column(String(255), nullable=True)
    dedup_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class DocumentAccessLog(Base):
    """Dedicated record of every assessor presigned URL access to a worker document."""

    __tablename__ = "document_access_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worker_documents.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    worker_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worker_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    accessor_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    expires_in_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    device: Mapped[str | None] = mapped_column(String(256), nullable=True)
    accessed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class AssessmentResult(Base):
    """
    Criterion-level score/outcome recorded during IN_PROGRESS practical assessment.

    Note: outcome='NOT_ASSESSED' MUST be treated as PENDING_VERIFICATION by the
    downstream gap engine (never as a gap or a pass).
    """

    __tablename__ = "assessment_results"
    __table_args__ = (
        UniqueConstraint(
            "assignment_id", "criterion_id", name="uq_assessment_result_assignment_criterion"
        ),
        UniqueConstraint(
            "assignment_id", "client_id", name="uq_assessment_result_assignment_client"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    criterion_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("performance_criteria.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    task_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    score: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(128), nullable=True)
    observation: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_borderline: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    needs_more_evidence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    entered_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    client_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_synthetic: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false"), index=True
    )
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

    __mapper_args__ = {"version_id_col": version}


class AssessorObservation(Base):
    """Append-only text observation per task or criterion (no update/delete)."""

    __tablename__ = "assessor_observations"
    __table_args__ = (
        Index(
            "uq_assessor_observation_assignment_client",
            "assignment_id",
            "client_id",
            unique=True,
            postgresql_where=text("client_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    task_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    criterion_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("performance_criteria.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    author_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    client_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class AssessmentCorrection(Base):
    """
    Post-submit correction request submitted by an assessor (old value preserved).

    Approval workflow is deferred to a later phase; requesting a correction here
    never mutates assessment_results directly.
    """

    __tablename__ = "assessment_corrections"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED')",
            name="assessment_correction_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    result_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_results.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    old_value: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    new_value: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    requested_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    approved_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class AssessmentIdentityCheck(Base):
    """Identity confirmation recorded by the assigned assessor when starting an assessment."""

    __tablename__ = "assessment_identity_checks"
    __table_args__ = (
        CheckConstraint(
            "method IN ('VISUAL', 'ID_DOCUMENT', 'OTHER')",
            name="assessment_identity_check_method",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    checked_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    method: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str | None] = mapped_column(String(250), nullable=True)
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class ScoringFlag(Base):
    """Advisory P17 scoring-support flag stored separately from official results."""

    __tablename__ = "scoring_flags"
    __table_args__ = (
        UniqueConstraint(
            "assignment_id",
            "criterion_id",
            "flag_type",
            name="uq_scoring_flags_key",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "flag_type IN ("
            "'UNSCORED_CRITERION', 'MISSING_EVIDENCE', 'UNVERIFIED_EVIDENCE', "
            "'LOW_SCORE', 'BORDERLINE', 'NOTE_SCORE_MISMATCH', 'UNUSUAL_PATTERN'"
            ")",
            name="scoring_flag_type_enum",
        ),
        CheckConstraint(
            "severity IN ('HIGH', 'MEDIUM', 'LOW')",
            name="scoring_flag_severity_enum",
        ),
        CheckConstraint(
            "status IN ('OPEN', 'ACKNOWLEDGED', 'DISMISSED', 'RESOLVED')",
            name="scoring_flag_status_enum",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    criterion_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("performance_criteria.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    flag_type: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_ids: Mapped[list[int]] = mapped_column(JSONB, nullable=False, default=list)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    input_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="OPEN", index=True)
    resolution_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    acted_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    acted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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
