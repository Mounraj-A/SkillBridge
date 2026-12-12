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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class AwardingReviewerAssignment(Base):
    """
    Explicit Admin assignment linking an AWARDING_REVIEWER user to an assessment.
    A reviewer cannot view or decide any assessment without an active assignment here
    and passing conflict-of-interest checks.
    """

    __tablename__ = "awarding_reviewer_assignments"
    __table_args__ = (
        UniqueConstraint(
            "assignment_id",
            "reviewer_user_id",
            name="uq_awarding_reviewer_assignments_assn_user",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reviewer_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    assigned_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    deactivated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deactivated_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    reviewer_user = relationship("User", foreign_keys=[reviewer_user_id])


class AssessmentReport(Base):
    """
    Versioned immutable snapshot of an official assessment report supporting the
    awarding decision (NOT a certificate and NOT a pass/fail score).
    At most one report per assignment may hold status SUBMITTED or FINAL.
    """

    __tablename__ = "assessment_reports"
    __table_args__ = (
        UniqueConstraint(
            "assignment_id", "version", name="uq_assessment_reports_assn_version"
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'SUBMITTED', 'SUPERSEDED', 'FINAL')",
            name="assessment_report_status_enum",
        ),
        CheckConstraint(
            "pdf_status IN ('PENDING', 'READY', 'FAILED')",
            name="assessment_report_pdf_status_enum",
        ),
        Index(
            "uq_assessment_reports_one_active",
            "assignment_id",
            unique=True,
            postgresql_where=text("status IN ('SUBMITTED', 'FINAL')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="DRAFT", index=True
    )

    source_ids: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    reviewer_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    worker_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    template_version: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(64), nullable=False)

    generated_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    submitted_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    submission_acknowledged: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    pdf_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    pdf_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    worker_pdf_storage_key: Mapped[str | None] = mapped_column(
        String(512), nullable=True
    )
    worker_pdf_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pdf_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", index=True
    )
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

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

    decision_record: Mapped["ReportDecision | None"] = relationship(
        back_populates="report",
        uselist=False,
    )


class ReportDecision(Base):
    """
    Append-only official decision recorded by an eligible AWARDING_REVIEWER.
    Enforces at most one final decision per assignment at the database layer.
    """

    __tablename__ = "report_decisions"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('APPROVED', 'REJECTED', 'REASSESSMENT_REQUIRED')",
            name="report_decision_enum",
        ),
        UniqueConstraint("report_id", name="uq_report_decisions_report_id"),
        UniqueConstraint("assignment_id", name="uq_report_decisions_assignment_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_reports.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    comment_for_worker: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    decider_role: Mapped[str] = mapped_column(String(32), nullable=False)

    report: Mapped[AssessmentReport] = relationship(back_populates="decision_record")


class VerificationToken(Base):
    """
    Cryptographic verification token hash linked to a FINAL report.
    Plain tokens are 256-bit random strings returned only inside QR/verify URLs
    and never stored in plaintext.
    """

    __tablename__ = "verification_tokens"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_reports.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    use_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
