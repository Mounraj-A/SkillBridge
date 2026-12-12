from datetime import UTC, datetime
from decimal import Decimal

from pgvector.sqlalchemy import Vector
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

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.db.base import Base


class Qualification(Base):
    """Master qualification record (code, title, sector, optional NSQF level, illustrative flag)."""

    __tablename__ = "qualifications"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE', 'RETIRED')", name="qualification_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    nsqf_level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sector: Mapped[str] = mapped_column(String(128), nullable=False)
    full_programme_hours: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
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

    versions: Mapped[list["QualificationVersion"]] = relationship(
        back_populates="qualification",
        order_by="QualificationVersion.id.desc()",
    )


class QualificationVersion(Base):
    """Versioned qualification snapshot with strict DRAFT -> ACTIVE -> RETIRED lifecycle."""

    __tablename__ = "qualification_versions"
    __table_args__ = (
        UniqueConstraint("qualification_id", "version", name="qual_version_unique"),
        CheckConstraint(
            "status IN ('DRAFT', 'ACTIVE', 'RETIRED')",
            name="qual_version_status",
        ),
        CheckConstraint(
            "(NOT is_active) OR status = 'ACTIVE'",
            name="qual_version_active_status_sync",
        ),
        CheckConstraint(
            "embedding_status IN ('PENDING', 'DONE', 'FAILED')",
            name="qual_version_embedding_status",
        ),
        Index(
            "uq_qualification_versions_one_active",
            "qualification_id",
            unique=True,
            postgresql_where=text("is_active IS TRUE"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    qualification_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualifications.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="DRAFT")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    embedding_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PENDING"
    )
    embedding_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    embedding_error: Mapped[str | None] = mapped_column(Text, nullable=True)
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

    qualification: Mapped[Qualification] = relationship(back_populates="versions")
    packs: Mapped[list["QualificationPack"]] = relationship(
        back_populates="version",
        order_by="QualificationPack.id.asc()",
        cascade="all, delete-orphan",
    )
    nos_items: Mapped[list["QualificationNOS"]] = relationship(
        back_populates="version",
        order_by="QualificationNOS.sort_order.asc(), QualificationNOS.id.asc()",
        cascade="all, delete-orphan",
    )


class QualificationPack(Base):
    """Qualification Pack (QP) belonging to a qualification version."""

    __tablename__ = "qualification_packs"
    __table_args__ = (
        UniqueConstraint("version_id", "qp_code", name="qual_pack_version_code"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    version_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualification_versions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    qp_code: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    version: Mapped[QualificationVersion] = relationship(back_populates="packs")
    nos_items: Mapped[list["QualificationNOS"]] = relationship(back_populates="pack")


class QualificationNOS(Base):
    """National Occupational Standard (NOS) unit within a qualification version."""

    __tablename__ = "qualification_nos"
    __table_args__ = (
        UniqueConstraint("version_id", "nos_code", name="qual_nos_version_code"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    version_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualification_versions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    qp_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("qualification_packs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    nos_code: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    version: Mapped[QualificationVersion] = relationship(back_populates="nos_items")
    pack: Mapped[QualificationPack | None] = relationship(back_populates="nos_items")
    criteria: Mapped[list["PerformanceCriterion"]] = relationship(
        back_populates="nos",
        order_by="PerformanceCriterion.sort_order.asc(), PerformanceCriterion.id.asc()",
        cascade="all, delete-orphan",
    )


class PerformanceCriterion(Base):
    """Performance criterion with scoring metadata and 384-d Sentence-BERT pgvector embedding."""

    __tablename__ = "performance_criteria"
    __table_args__ = (
        UniqueConstraint("nos_id", "criterion_code", name="perf_criterion_nos_code"),
        CheckConstraint(
            "scoring_type IN ('NUMERIC', 'CATEGORICAL', 'PASS_FAIL')",
            name="perf_criterion_scoring_type",
        ),
        Index(
            "ix_performance_criteria_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nos_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("qualification_nos.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    criterion_code: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    max_score: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    required_level: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    safety_critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    scoring_type: Mapped[str] = mapped_column(String(32), nullable=False)
    allowed_outcomes: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(EMBEDDING_DIMENSION), nullable=True
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    nos: Mapped[QualificationNOS] = relationship(back_populates="criteria")
    rubric: Mapped["Rubric | None"] = relationship(
        back_populates="criterion",
        uselist=False,
        cascade="all, delete-orphan",
    )


class Rubric(Base):
    """Assessment scoring rubric attached to a performance criterion."""

    __tablename__ = "rubrics"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    criterion_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("performance_criteria.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    criterion: Mapped[PerformanceCriterion] = relationship(back_populates="rubric")
    levels: Mapped[list["RubricLevel"]] = relationship(
        back_populates="rubric",
        order_by="RubricLevel.sort_order.asc(), RubricLevel.id.asc()",
        cascade="all, delete-orphan",
    )


class RubricLevel(Base):
    """Individual performance level anchor within a criterion rubric."""

    __tablename__ = "rubric_levels"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    rubric_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rubrics.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    score_value: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    outcome_value: Mapped[str | None] = mapped_column(String(128), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    rubric: Mapped[Rubric] = relationship(back_populates="levels")
