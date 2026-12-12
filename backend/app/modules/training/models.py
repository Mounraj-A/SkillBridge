from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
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


class TrainingProvider(Base):
    """Training provider or centre delivering bridge modules."""

    __tablename__ = "training_providers"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    location: Mapped[str] = mapped_column(String(255), nullable=False)
    region: Mapped[str] = mapped_column(String(128), nullable=False)
    website: Mapped[str | None] = mapped_column(String(512), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    is_illustrative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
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

    modules: Mapped[list["TrainingModule"]] = relationship(back_populates="provider")


class TrainingModule(Base):
    """
    Training catalogue module with immutable historical revision rows.

    - Mappings and prerequisites reference the stable `code`, never row `id`.
    - Editing an unreferenced module updates the latest row in place.
    - Editing a module referenced by any `TrainingRecommendation` sets `is_latest=False`
      on the prior row and inserts a new row with `revision = prev + 1, is_latest=True`.
    """

    __tablename__ = "training_modules"
    __table_args__ = (
        UniqueConstraint("code", "revision", name="uq_training_modules_code_revision"),
        Index(
            "uq_training_modules_latest_code",
            "code",
            unique=True,
            postgresql_where=text("is_latest IS TRUE"),
        ),
        CheckConstraint("revision >= 1", name="training_module_revision_pos"),
        CheckConstraint("duration_hours > 0", name="training_module_duration_pos"),
        CheckConstraint(
            "mode IN ('CLASSROOM', 'ONLINE', 'BLENDED', 'ON_THE_JOB')",
            name="training_module_mode_enum",
        ),
        CheckConstraint(
            "seats_available IS NULL OR seats_available >= 0",
            name="training_module_seats_nonneg",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_latest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    duration_hours: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    mode: Mapped[str] = mapped_column(String(24), nullable=False)
    languages: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    provider_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("training_providers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    location: Mapped[str] = mapped_column(String(255), nullable=False)
    prerequisites_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Completed-module codes from COMPLETED training enrolments feed prerequisite
    # resolution here via `prerequisite_module_codes` when generating new plans.
    prerequisite_module_codes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )

    seats_available: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    availability_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resource_url: Mapped[str | None] = mapped_column(String(512), nullable=True)

    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    is_illustrative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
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

    provider: Mapped[TrainingProvider] = relationship(back_populates="modules")


class CompetencyTrainingMap(Base):
    """
    Stable-code mapping from `(qualification_code, nos_code, criterion_code?)` to `module_code`.
    `criterion_code=None` means the mapping applies to the entire NOS.
    """

    __tablename__ = "competency_training_map"
    __table_args__ = (
        UniqueConstraint(
            "module_code",
            "qualification_code",
            "nos_code",
            "criterion_code",
            name="uq_comp_training_map_key",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "relevance_weight BETWEEN 1 AND 5",
            name="comp_training_map_weight_range",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    module_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    qualification_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    nos_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    criterion_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    relevance_weight: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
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


class TrainingPlan(Base):
    """
    Assessor-reviewed training plan generated solely from an APPROVED skill-gap run.
    At most one APPROVED plan may exist per assignment.
    """

    __tablename__ = "training_plans"
    __table_args__ = (
        UniqueConstraint("assignment_id", "plan_number", name="uq_training_plans_assignment_num"),
        CheckConstraint(
            "status IN ('DRAFT', 'APPROVED', 'SUPERSEDED')",
            name="training_plan_status_enum",
        ),
        Index(
            "uq_training_plans_one_approved",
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
    skill_gap_run_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("skill_gap_runs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    plan_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="DRAFT", index=True)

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
    generated_on_ist: Mapped[date] = mapped_column(Date, nullable=False)

    reviewed_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approval_comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    engine_version: Mapped[str] = mapped_column(String(64), nullable=False)
    input_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    assignment = relationship("AssessmentAssignment")
    skill_gap_run = relationship("SkillGapRun")
    recommendations: Mapped[list["TrainingRecommendation"]] = relationship(
        back_populates="plan",
        order_by="TrainingRecommendation.rank.asc(), TrainingRecommendation.id.asc()",
        cascade="all, delete-orphan",
    )


class TrainingRecommendation(Base):
    """Per-module recommendation inside a TrainingPlan pointing to exact module revision."""

    __tablename__ = "training_recommendations"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('PENDING', 'APPROVED', 'REJECTED')",
            name="training_rec_decision_enum",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("training_plans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    module_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("training_modules.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    module_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    covers: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    decision: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", index=True
    )
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    alternative_of: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("training_recommendations.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_alternative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_assessor_suggested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_unmapped_suggestion: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    prerequisite_of_module_codes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    plan: Mapped[TrainingPlan] = relationship(back_populates="recommendations")
    module: Mapped[TrainingModule] = relationship()


class TrainingEnrolment(Base):
    """
    Worker training enrolment linked to an APPROVED recommendation.

    Completing a training module NEVER alters any assessment result, skill-gap
    result, or assessment approval; only a future reassessment can change those.
    At most one active enrolment may exist per `(worker_id, module_code)`.
    """

    __tablename__ = "training_enrolments"
    __table_args__ = (
        CheckConstraint(
            "status IN ('REQUESTED', 'ENROLLED', 'IN_PROGRESS', "
            "'COMPLETION_CLAIMED', 'COMPLETED', 'WITHDRAWN', 'DECLINED')",
            name="training_enrolment_status_enum",
        ),
        CheckConstraint(
            "reported_progress_percent IS NULL OR "
            "(reported_progress_percent >= 0 AND reported_progress_percent <= 100)",
            name="training_enrolment_progress_range",
        ),
        CheckConstraint("version >= 1", name="training_enrolment_version_pos"),
        Index(
            "uq_training_enrolments_one_active",
            "worker_id",
            "module_code",
            unique=True,
            postgresql_where=text(
                "status IN ('REQUESTED', 'ENROLLED', 'IN_PROGRESS', 'COMPLETION_CLAIMED')"
            ),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    worker_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worker_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    plan_recommendation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("training_recommendations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    module_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("training_modules.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    module_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    module_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="REQUESTED", index=True)
    reported_progress_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)

    enrolled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completion_claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_without_proof: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    provider_reference_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    prerequisite_overridden: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    prerequisite_override_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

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
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    __mapper_args__ = {"version_id_col": version}

    worker = relationship("WorkerProfile")
    recommendation: Mapped[TrainingRecommendation] = relationship()
    module: Mapped[TrainingModule] = relationship()
    proofs: Mapped[list["TrainingCompletionProof"]] = relationship(
        back_populates="enrolment",
        order_by="TrainingCompletionProof.uploaded_at.asc(), TrainingCompletionProof.id.asc()",
        cascade="all, delete-orphan",
    )
    events: Mapped[list["TrainingEnrolmentEvent"]] = relationship(
        back_populates="enrolment",
        order_by="TrainingEnrolmentEvent.at.asc(), TrainingEnrolmentEvent.id.asc()",
        cascade="all, delete-orphan",
    )


class TrainingCompletionProof(Base):
    """Scanned training completion proof document uploaded by the worker."""

    __tablename__ = "training_completion_proofs"
    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="training_proof_size_pos"),
        CheckConstraint(
            "scan_status IN ('CLEAN', 'INFECTED', 'SKIPPED_DEV', 'SCAN_FAILED')",
            name="training_proof_scan_status_enum",
        ),
        CheckConstraint(
            "review_status IN ('PENDING', 'ACCEPTED', 'REJECTED')",
            name="training_proof_review_status_enum",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    enrolment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("training_enrolments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    scan_status: Mapped[str] = mapped_column(String(24), nullable=False)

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

    review_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", index=True
    )
    reviewed_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    enrolment: Mapped[TrainingEnrolment] = relationship(back_populates="proofs")


class TrainingEnrolmentEvent(Base):
    """Append-only transition history for training enrolments."""

    __tablename__ = "training_enrolment_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    enrolment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("training_enrolments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmed_without_proof: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    enrolment: Mapped[TrainingEnrolment] = relationship(back_populates="events")


class TrainingProofAccessLog(Base):
    """Audit/access log record for every signed URL issued for a completion proof."""

    __tablename__ = "training_proof_access_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    proof_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("training_completion_proofs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    enrolment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("training_enrolments.id", ondelete="CASCADE"),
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
