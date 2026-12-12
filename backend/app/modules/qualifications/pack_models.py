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
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class SkillTaxonomy(Base):
    """
    Versioned per-trade skill taxonomy registered in the database.

    IMPORTANT (P26): Switching or adding a taxonomy version NEVER rewrites or
    mutates skills already stored in ``worker_skills``.
    """

    __tablename__ = "skill_taxonomies"
    __table_args__ = (
        UniqueConstraint("trade", "version", name="uq_skill_taxonomies_trade_version"),
        Index("ix_skill_taxonomies_trade_active", "trade", "is_active"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    trade: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    is_illustrative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    skills_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    imported_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class TradePack(Base):
    """
    Imported versioned trade pack bundle combining qualification, skill taxonomy,
    and optional training catalogue metadata under a canonical SHA-256 hash.
    """

    __tablename__ = "trade_packs"
    __table_args__ = (
        UniqueConstraint("code", "version", name="uq_trade_packs_code_version"),
        CheckConstraint("status IN ('IMPORTED')", name="trade_packs_status_enum"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    trade: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    sector: Mapped[str] = mapped_column(String(128), nullable=False)
    nsqf_level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="IMPORTED")
    qualification_version_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("qualification_versions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    taxonomy_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("skill_taxonomies.id", ondelete="SET NULL"),
        nullable=True,
    )
    taxonomy_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_illustrative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    imported_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    qualification_version = relationship("QualificationVersion")
    taxonomy = relationship("SkillTaxonomy")
