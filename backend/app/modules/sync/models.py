"""SQLAlchemy models for P22 sync batches, idempotent operations, and conflicts."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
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
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SyncBatch(Base):
    """Tracks one client sync push batch for idempotency and counts-only admin/audit reporting."""

    __tablename__ = "sync_batches"
    __table_args__ = (
        UniqueConstraint(
            "assessor_user_id",
            "client_batch_id",
            name="uq_sync_batch_assessor_client",
        ),
        CheckConstraint(
            "status IN ('RECEIVED', 'APPLIED', 'PARTIAL', 'REJECTED')",
            name="sync_batch_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    assessor_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    client_batch_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    device_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="RECEIVED")
    counts: Mapped[dict[str, int]] = mapped_column(JSONB, nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SyncOperation(Base):
    """Per-operation idempotency ledger keyed by `(assignment_id, client_id)`."""

    __tablename__ = "sync_operations"
    __table_args__ = (
        UniqueConstraint(
            "assignment_id",
            "client_id",
            name="uq_sync_operation_assignment_client",
        ),
        CheckConstraint(
            "op_type IN ('RESULT_UPSERT', 'OBSERVATION_APPEND', 'FLAGS_SET')",
            name="sync_operation_op_type",
        ),
        CheckConstraint(
            "outcome IN ('APPLIED', 'DUPLICATE', 'CONFLICT', 'REJECTED')",
            name="sync_operation_outcome",
        ),
        Index("ix_sync_operations_batch_id", "batch_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("sync_batches.id", ondelete="CASCADE"),
        nullable=False,
    )
    assignment_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("assessment_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    client_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    op_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_key: Mapped[str] = mapped_column(String(128), nullable=False)
    base_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    op_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    server_version_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    conflict_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    client_timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class SyncConflict(Base):
    """
    Recorded sync conflict preserving both server and client snapshots.
    Resolved conflicts are NEVER deleted (retained per SYNC_CONFLICT_RETENTION_DAYS policy).
    """

    __tablename__ = "sync_conflicts"
    __table_args__ = (
        CheckConstraint(
            "op_type IN ('RESULT_UPSERT', 'OBSERVATION_APPEND', 'FLAGS_SET')",
            name="sync_conflict_op_type",
        ),
        CheckConstraint(
            "reason_code IN ("
            "'VERSION_MISMATCH', 'ASSIGNMENT_NOT_IN_PROGRESS', "
            "'ASSIGNMENT_SUBMITTED', 'CRITERION_NOT_IN_VERSION', 'INVALID_VALUE'"
            ")",
            name="sync_conflict_reason_code",
        ),
        CheckConstraint(
            "status IN ('OPEN', 'RESOLVED')",
            name="sync_conflict_status",
        ),
        CheckConstraint(
            "resolution IS NULL OR resolution IN ("
            "'KEEP_SERVER', 'APPLY_LOCAL_AS_NEW', 'CORRECTION_REQUESTED', 'DISCARDED'"
            ")",
            name="sync_conflict_resolution",
        ),
        Index("ix_sync_conflicts_assignment_status", "assignment_id", "status"),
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
    task_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("assessment_tasks.id", ondelete="CASCADE"),
        nullable=True,
    )
    op_type: Mapped[str] = mapped_column(String(32), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    server_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    client_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="OPEN")
    resolution: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
