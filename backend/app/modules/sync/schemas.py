"""Pydantic request and response schemas for P22 sync and conflict handling."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.assessments.offline_schemas import (
    OfflinePackageObservationRead,
    OfflinePackageResultRead,
)

SyncOpType = Literal["RESULT_UPSERT", "OBSERVATION_APPEND", "FLAGS_SET"]
SyncOpOutcome = Literal["APPLIED", "DUPLICATE", "CONFLICT", "REJECTED"]
SyncBatchStatus = Literal["RECEIVED", "APPLIED", "PARTIAL", "REJECTED"]
SyncConflictReason = Literal[
    "VERSION_MISMATCH",
    "ASSIGNMENT_NOT_IN_PROGRESS",
    "ASSIGNMENT_SUBMITTED",
    "CRITERION_NOT_IN_VERSION",
    "INVALID_VALUE",
]
SyncConflictStatus = Literal["OPEN", "RESOLVED"]
SyncConflictResolution = Literal[
    "KEEP_SERVER",
    "APPLY_LOCAL_AS_NEW",
    "CORRECTION_REQUESTED",
    "DISCARDED",
]


class SyncOperationIn(BaseModel):
    client_id: uuid.UUID
    op_type: SyncOpType
    criterion_id: int | None = None
    task_id: int | None = None
    base_version: int | None = None
    score: Decimal | None = None
    outcome: str | None = Field(default=None, max_length=128)
    # Intentionally accept >1000 here so invalid length rejects ONLY that op cleanly.
    observation: str | None = Field(default=None, max_length=5000)
    is_borderline: bool = False
    needs_more_evidence: bool = False
    client_timestamp: datetime | None = None


class SyncPushRequest(BaseModel):
    client_batch_id: uuid.UUID
    assignment_id: int
    device_id: str = Field(min_length=1, max_length=128)
    operations: list[SyncOperationIn] = Field(min_length=1, max_length=200)


class SyncCountsRead(BaseModel):
    applied: int = 0
    conflicts: int = 0
    rejected: int = 0
    duplicates: int = 0


class SyncOperationResultRead(BaseModel):
    client_id: uuid.UUID
    op_type: SyncOpType
    outcome: SyncOpOutcome
    reason_code: str | None = None
    message: str | None = None
    server_version_after: int | None = None
    conflict_id: int | None = None


class SyncPushResponse(BaseModel):
    batch_id: int
    client_batch_id: uuid.UUID
    assignment_id: int
    status: SyncBatchStatus
    counts: SyncCountsRead
    results: list[SyncOperationResultRead]


class SyncPullResponse(BaseModel):
    assignment_id: int
    status: str
    assignment_version: int
    etag: str
    results: list[OfflinePackageResultRead]
    observations: list[OfflinePackageObservationRead]


class SyncConflictAssessorRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    assignment_id: int
    criterion_id: int | None
    task_id: int | None
    criterion_code: str | None = None
    criterion_description: str | None = None
    assignment_status: str
    op_type: str
    client_id: uuid.UUID
    reason_code: str
    server_snapshot: dict[str, Any]
    client_snapshot: dict[str, Any]
    status: str
    resolution: str | None
    resolved_by: int | None
    resolved_at: datetime | None
    resolution_note: str | None
    correction_allowed: bool = False
    correction_blocked_reason: str | None = None
    created_at: datetime


class SyncConflictAdminRead(BaseModel):
    """Metadata-only conflict view for Admin support (never includes snapshots or notes)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    assignment_id: int
    criterion_id: int | None
    task_id: int | None
    op_type: str
    client_id: uuid.UUID
    reason_code: str
    status: str
    resolution: str | None
    resolved_by: int | None
    resolved_at: datetime | None
    created_at: datetime


class SyncBatchAdminRead(BaseModel):
    """Counts-only sync batch view for Admin support (never includes clinical values)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    assessor_user_id: int
    assignment_id: int
    client_batch_id: uuid.UUID
    device_id: str
    status: str
    counts: dict[str, int]
    received_at: datetime
    completed_at: datetime | None


class SyncConflictResolveRequest(BaseModel):
    resolution: SyncConflictResolution
    note: str | None = Field(default=None, max_length=1000)


class SyncConflictResolveResponse(BaseModel):
    conflict: SyncConflictAssessorRead
    server_version_after: int | None = None
    correction_id: int | None = None
    replayed: bool = False
