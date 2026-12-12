"""
Quality and research layer SQLAlchemy models (P20).

CRITICAL DESIGN INVARIANT:
    Everything in `modules/quality` (`reviewer_assignments`, `assessor_reviews`,
    `review_agreement_results`, `disputes`) is an isolated QUALITY and RESEARCH
    layer. Nothing here ever modifies official `assessment_results` or
    `assessment_assignments` statuses. Changing an official score still goes
    exclusively through `AssessmentCorrection`.
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class ReviewerAssignment(Base):
    """
    Blinded quality/consistency review assignment linking an eligible ASSESSOR
    reviewer to a submitted assessment using a random server-side `study_code`.
    """

    __tablename__ = "reviewer_assignments"
    __table_args__ = (
        UniqueConstraint("assignment_id", "reviewer_id", name="uq_reviewer_assignments_assn_rev"),
        CheckConstraint(
            "reviewer_id <> original_assessor_user_id",
            name="reviewer_not_original_assessor",
        ),
        CheckConstraint(
            "condition IN ('BASELINE', 'SKILLBRIDGE')",
            name="reviewer_assignment_condition_enum",
        ),
        CheckConstraint(
            "role IN ('SECOND', 'THIRD_ADJUDICATOR')",
            name="reviewer_assignment_role_enum",
        ),
        CheckConstraint(
            "status IN ('ASSIGNED', 'IN_PROGRESS', 'SUBMITTED', 'VOIDED', 'EXCLUDED')",
            name="reviewer_assignment_status_enum",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reviewer_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    original_assessor_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    assigned_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    study_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    condition: Mapped[str] = mapped_column(String(24), nullable=False)
    role: Mapped[str] = mapped_column(String(24), nullable=False, default="SECOND")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ASSIGNED", index=True)
    allocation_seed: Mapped[int | None] = mapped_column(Integer, nullable=True)

    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    excluded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)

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

    assignment = relationship("AssessmentAssignment")
    reviewer = relationship("User", foreign_keys=[reviewer_id])
    reviews: Mapped[list["AssessorReview"]] = relationship(
        back_populates="reviewer_assignment",
        cascade="all, delete-orphan",
    )


class AssessorReview(Base):
    """Per-criterion score recorded by a blinded quality reviewer (no official effect)."""

    __tablename__ = "assessor_reviews"
    __table_args__ = (
        UniqueConstraint(
            "reviewer_assignment_id",
            "criterion_id",
            name="uq_assessor_reviews_ra_criterion",
        ),
        CheckConstraint("version >= 1", name="assessor_review_version_pos"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    reviewer_assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("reviewer_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    criterion_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("performance_criteria.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    score: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    client_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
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

    reviewer_assignment: Mapped[ReviewerAssignment] = relationship(back_populates="reviews")
    criterion = relationship("PerformanceCriterion")


class ReviewAgreementResult(Base):
    """Immutable append-only agreement statistics snapshot (keyed by input_fingerprint)."""

    __tablename__ = "review_agreement_results"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('CRITERION', 'ASSESSMENT', 'STUDY')",
            name="review_agreement_scope_enum",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    assignment_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    criterion_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("performance_criteria.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    scoring_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    condition: Mapped[str | None] = mapped_column(String(24), nullable=True)
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    ci_low: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    ci_high: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    n_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    n_raters: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    method: Mapped[str] = mapped_column(String(128), nullable=False)
    warnings: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    engine_version: Mapped[str] = mapped_column(String(64), nullable=False)
    input_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class Dispute(Base):
    """
    Research-layer scoring disagreement / adjudication record.
    Resolving a dispute writes ONLY `final_value` here and NEVER modifies `assessment_results`.
    """

    __tablename__ = "disputes"
    __table_args__ = (
        CheckConstraint(
            "status IN ('OPEN', 'RESOLVED', 'WITHDRAWN')",
            name="dispute_status_enum",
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
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="OPEN", index=True)
    opened_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    final_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    adjudicator_review_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("assessor_reviews.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)

    assignment = relationship("AssessmentAssignment")
    criterion = relationship("PerformanceCriterion")
    adjudicator_review = relationship("AssessorReview")
