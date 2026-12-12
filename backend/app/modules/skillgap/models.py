from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class SkillGapRun(Base):
    """
    Immutable persisted snapshot of a rule-based skill-gap analysis run for an assignment.

    - Re-runs create a new row (`run_number` increments) and mark prior DRAFT runs SUPERSEDED.
    - At most one APPROVED run is permitted per assignment via partial unique index.
    """

    __tablename__ = "skill_gap_runs"
    __table_args__ = (
        UniqueConstraint(
            "assignment_id", "run_number", name="uq_skill_gap_runs_assignment_run_num"
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'RETURNED', 'SUPERSEDED', 'APPROVED')",
            name="skill_gap_run_status_enum",
        ),
        Index(
            "uq_skill_gap_runs_one_approved",
            "assignment_id",
            unique=True,
            postgresql_where=text("status = 'APPROVED'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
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
    qualification_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualifications.id", ondelete="RESTRICT"),
        nullable=False,
    )
    qualification_version_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualification_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    run_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="DRAFT", index=True)
    engine_version: Mapped[str] = mapped_column(String(64), nullable=False)
    input_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    total_criteria: Mapped[int] = mapped_column(Integer, nullable=False)
    demonstrated_count: Mapped[int] = mapped_column(Integer, nullable=False)
    partially_demonstrated_count: Mapped[int] = mapped_column(Integer, nullable=False)
    gap_identified_count: Mapped[int] = mapped_column(Integer, nullable=False)
    pending_verification_count: Mapped[int] = mapped_column(Integer, nullable=False)
    data_quality_warning_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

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

    approved_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approval_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    acknowledge_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    returned_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    return_comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    assignment = relationship("AssessmentAssignment")
    qualification = relationship("Qualification")
    qualification_version = relationship("QualificationVersion")
    results: Mapped[list["SkillGapResult"]] = relationship(
        back_populates="run",
        order_by="SkillGapResult.sort_order.asc(), SkillGapResult.id.asc()",
        cascade="all, delete-orphan",
    )


class SkillGapResult(Base):
    """Normalized per-criterion skill-gap result belonging to an immutable SkillGapRun."""

    __tablename__ = "skill_gap_results"
    __table_args__ = (
        UniqueConstraint("run_id", "criterion_id", name="uq_skill_gap_results_run_criterion"),
        CheckConstraint(
            "status IN ("
            "'DEMONSTRATED', 'PARTIALLY_DEMONSTRATED', "
            "'GAP_IDENTIFIED', 'PENDING_VERIFICATION'"
            ")",
            name="skill_gap_result_status_enum",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("skill_gap_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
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
    nos_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualification_nos.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_safety_critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    critical_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_quality_warning: Mapped[str | None] = mapped_column(Text, nullable=True)
    required_level: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    assessed_score: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    assessed_outcome: Mapped[str | None] = mapped_column(String(128), nullable=True)
    rubric_level_label: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verified_evidence_ids: Mapped[list[int]] = mapped_column(JSONB, nullable=False, default=list)
    worker_reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    run: Mapped[SkillGapRun] = relationship(back_populates="results")
    criterion = relationship("PerformanceCriterion")
    nos = relationship("QualificationNOS")
