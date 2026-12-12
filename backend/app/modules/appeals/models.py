from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

ALL_APPEAL_SUBJECT_TYPES = ("REPORT_DECISION", "GAP_RESULT", "TRAINING_PLAN", "OTHER")
ALL_OTHER_APPEAL_CATEGORIES = ("access", "scheduling", "data", "other")
ALL_APPEAL_STATUSES = ("OPEN", "UNDER_REVIEW", "RESPONDED", "CLOSED", "WITHDRAWN")

APPEAL_RESPONSE_DISCLAIMER = (
    "An appeal response does not itself change a score, report, or official decision. "
    "Any official change requires an authorised correction request or formal reassessment."
)


class WorkerAppeal(Base):
    """Worker appeal/grievance record; never alters official assessments or decisions."""

    __tablename__ = "worker_appeals"
    __table_args__ = (
        CheckConstraint(
            "subject_type IN ('REPORT_DECISION', 'GAP_RESULT', 'TRAINING_PLAN', 'OTHER')",
            name="worker_appeals_subject_type_enum",
        ),
        CheckConstraint(
            "category IS NULL OR category IN ('access', 'scheduling', 'data', 'other')",
            name="worker_appeals_category_enum",
        ),
        CheckConstraint(
            "subject_type != 'OTHER' OR category IS NOT NULL",
            name="worker_appeals_other_requires_category",
        ),
        CheckConstraint(
            "status IN ('OPEN', 'UNDER_REVIEW', 'RESPONDED', 'CLOSED', 'WITHDRAWN')",
            name="worker_appeals_status_enum",
        ),
        Index(
            "uq_worker_appeals_one_active_subject",
            "worker_id",
            "assignment_id",
            "subject_type",
            text("COALESCE(subject_ref, '')"),
            unique=True,
            postgresql_where=text("status IN ('OPEN', 'UNDER_REVIEW')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    worker_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worker_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    subject_type: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    subject_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="OPEN", index=True)
    assigned_to: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    internal_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    responded_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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
    )

    events: Mapped[list["WorkerAppealEvent"]] = relationship(
        back_populates="appeal",
        cascade="all, delete-orphan",
        order_by="WorkerAppealEvent.id.asc()",
    )


class WorkerAppealEvent(Base):
    """Append-only lifecycle transition log for worker appeals."""

    __tablename__ = "worker_appeal_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    appeal_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worker_appeals.id", ondelete="CASCADE"),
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
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    appeal: Mapped[WorkerAppeal] = relationship(back_populates="events")
