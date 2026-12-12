from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class QualificationMatch(Base):
    """Immutable record of an AI qualification matching suggestion run for a worker."""

    __tablename__ = "qualification_matches"
    __table_args__ = (
        CheckConstraint(
            "band IN ('STRONG', 'PARTIAL', 'WEAK')",
            name="qual_match_band",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    worker_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worker_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    qualification_version_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualification_versions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    score: Mapped[float] = mapped_column(Float, nullable=False)
    band: Mapped[str] = mapped_column(String(16), nullable=False)
    matched_nos: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    unmatched_nos: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    input_skill_ids: Mapped[list[int]] = mapped_column(JSONB, nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(128), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    qualification_version = relationship("QualificationVersion")


class WorkerQualificationChoice(Base):
    """
    Worker's single current preferred qualification suggestion and review state.

    Note: CONFIRMED_BY_ASSESSOR and REJECTED_BY_ASSESSOR statuses are set by P11
    assessor-review endpoints and are not reachable yet in P9.
    """

    __tablename__ = "worker_qualification_choices"
    __table_args__ = (
        UniqueConstraint("worker_id", name="uq_worker_qualification_choice_worker"),
        CheckConstraint(
            "status IN ("
            "'CHOSEN', 'REVIEW_REQUESTED', 'CONFIRMED_BY_ASSESSOR', 'REJECTED_BY_ASSESSOR'"
            ")",
            name="worker_qual_choice_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    worker_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worker_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    qualification_version_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualification_versions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    match_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("qualification_matches.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="CHOSEN")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    assessor_review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    info_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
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

    qualification_version = relationship("QualificationVersion")
    match = relationship("QualificationMatch")
