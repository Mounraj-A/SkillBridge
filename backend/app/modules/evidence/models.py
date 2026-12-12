import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.modules.evidence.state_machine import (
    ALL_EVIDENCE_STATUSES,
)

ALL_EVIDENCE_TYPES = ("VIDEO", "PHOTO", "AUDIO", "DOC")
ALL_UPLOAD_SESSION_STATUSES = (
    "ACTIVE",
    "COMPLETED",
    "FAILED",
    "EXPIRED",
    "ABORTED",
)
ALL_VERIFICATION_DECISIONS = (
    "VERIFIED",
    "REJECTED",
    "ADDITIONAL_EVIDENCE_REQUIRED",
)

_TYPE_CHECK_SQL = "type IN (" + ", ".join(f"'{t}'" for t in ALL_EVIDENCE_TYPES) + ")"
_STATUS_CHECK_SQL = "status IN (" + ", ".join(f"'{s}'" for s in ALL_EVIDENCE_STATUSES) + ")"
_SESSION_STATUS_CHECK_SQL = (
    "status IN (" + ", ".join(f"'{s}'" for s in ALL_UPLOAD_SESSION_STATUSES) + ")"
)
_VERIFICATION_DECISION_CHECK_SQL = (
    "decision IN (" + ", ".join(f"'{d}'" for d in ALL_VERIFICATION_DECISIONS) + ")"
)


class Evidence(Base):
    """
    Immutable evidence artifact metadata record linked to Worker, Assignment,
    Task, and Criterion.

    Content is never modified or overwritten; replacements create version+1
    with ``supersedes_id`` pointing to the prior item and mark the prior item
    ``SUPERSEDED`` atomically when the replacement upload completes.
    """

    __tablename__ = "evidence"
    __table_args__ = (
        CheckConstraint(_TYPE_CHECK_SQL, name="evidence_type_enum"),
        CheckConstraint(_STATUS_CHECK_SQL, name="evidence_status_enum"),
        CheckConstraint("size_bytes > 0", name="evidence_size_positive"),
        CheckConstraint("version >= 1", name="evidence_version_positive"),
        Index("ix_evidence_assignment_criterion", "assignment_id", "criterion_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    worker_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worker_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    task_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_tasks.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    criterion_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("performance_criteria.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    storage_key: Mapped[str | None] = mapped_column(String(512), unique=True, nullable=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    duration_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mime: Mapped[str] = mapped_column(String(128), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    captured_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    device_id: Mapped[str] = mapped_column(String(128), nullable=False)
    geo: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(String(36), nullable=False, default="UPLOADING")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    supersedes_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("evidence.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    duplicate_of: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("evidence.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    flags: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # P14 media processing fields
    probe: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    playback_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    thumbnail_keys: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    quality_flags: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    processing_log: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    processing_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processing_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    processing_token: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    processing_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    scan_status: Mapped[str | None] = mapped_column(String(32), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    assignment = relationship("AssessmentAssignment")
    worker = relationship("WorkerProfile")
    task = relationship("AssessmentTask")
    criterion = relationship("PerformanceCriterion")
    upload_session: Mapped["UploadSession | None"] = relationship(
        back_populates="evidence",
        uselist=False,
    )


class EvidenceSegment(Base):
    """
    Timestamped criterion segments linked to video/audio evidence.

    Note: A segment tagged to a criterion other than ``evidence.criterion_id`` is
    informational only; only ``evidence.criterion_id`` counts toward completeness,
    verified counts, and gap-analysis evidence sufficiency.
    """

    __tablename__ = "evidence_segments"
    __table_args__ = (
        CheckConstraint("start_sec >= 0", name="evidence_segment_start_non_neg"),
        CheckConstraint("end_sec > start_sec", name="evidence_segment_end_after_start"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    evidence_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    criterion_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("performance_criteria.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    start_sec: Mapped[int] = mapped_column(Integer, nullable=False)
    end_sec: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    range_unverified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )
    deleted_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )


class EvidenceVerification(Base):
    """Append-only evidence verification decisions."""

    __tablename__ = "evidence_verifications"
    __table_args__ = (
        CheckConstraint(_VERIFICATION_DECISION_CHECK_SQL, name="evidence_verification_decision"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    evidence_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("evidence.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    verifier_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    decision: Mapped[str] = mapped_column(String(36), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_after_submission: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class EvidenceComment(Base):
    """Plain-text assessor comments optionally anchored to a media timestamp."""

    __tablename__ = "evidence_comments"
    __table_args__ = (
        CheckConstraint("at_sec IS NULL OR at_sec >= 0", name="evidence_comment_at_sec_non_neg"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    evidence_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    author_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    at_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class EvidenceRetentionSetting(Base):
    """
    Configured retention durations per evidence media type (settings only; no auto-delete).
    """

    __tablename__ = "evidence_retention_settings"
    __table_args__ = (
        CheckConstraint(
            "evidence_type IN (" + ", ".join(f"'{t}'" for t in ALL_EVIDENCE_TYPES) + ")",
            name="evidence_retention_type_enum",
        ),
        CheckConstraint(
            "retention_days >= 30 AND retention_days <= 3650",
            name="evidence_retention_days_bounds",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    evidence_type: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class EvidenceAccessLog(Base):
    """Audit trail recording every signed-URL view issuance for evidence objects."""

    __tablename__ = "evidence_access_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    evidence_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("evidence.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    actor_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    device: Mapped[str | None] = mapped_column(String(256), nullable=True)
    accessed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class UploadSession(Base):
    """Resumable chunked upload session backed by staged MinIO part objects."""

    __tablename__ = "upload_sessions"
    __table_args__ = (
        CheckConstraint(_SESSION_STATUS_CHECK_SQL, name="upload_session_status_enum"),
        CheckConstraint("chunk_size > 0", name="upload_session_chunk_size_positive"),
        CheckConstraint("total_parts >= 1", name="upload_session_total_parts_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    evidence_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    provider_upload_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    chunk_size: Mapped[int] = mapped_column(Integer, nullable=False)
    total_parts: Mapped[int] = mapped_column(Integer, nullable=False)
    received_parts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE")
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    created_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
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

    evidence: Mapped["Evidence"] = relationship(back_populates="upload_session")


ALL_INTEGRITY_FLAG_TYPES = (
    "DUPLICATE_HASH",
    "OUTSIDE_ASSESSMENT_WINDOW",
    "SHARED_DEVICE_ACROSS_WORKERS",
    "METADATA_ODDITY",
    "REPEATED_REJECTED_EVIDENCE",
)
_INTEGRITY_FLAG_CHECK_SQL = (
    "flag_type IN (" + ", ".join(f"'{f}'" for f in ALL_INTEGRITY_FLAG_TYPES) + ")"
)


class EvidenceIntegrityFlag(Base):
    """
    Advisory non-blocking integrity signals attached to evidence items (P26 X-16).

    Never blocks upload, processing, verification, scoring, or submission,
    and is NEVER exposed in worker endpoints, reports, PDFs, or notifications.
    """

    __tablename__ = "evidence_integrity_flags"
    __table_args__ = (
        UniqueConstraint("evidence_id", "flag_type", name="uq_evidence_integrity_flag_type"),
        CheckConstraint(_INTEGRITY_FLAG_CHECK_SQL, name="evidence_integrity_flag_type_enum"),
        CheckConstraint("severity IN ('ADVISORY')", name="evidence_integrity_flag_severity_enum"),
        Index("ix_evidence_integrity_flags_assignment_type", "assignment_id", "flag_type"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    evidence_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    flag_type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="ADVISORY")
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    thresholds_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    details_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

