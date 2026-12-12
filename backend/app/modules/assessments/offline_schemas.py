"""Pydantic schemas for minimal P21 offline assessment package downloads."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from app.modules.qualifications.schemas import RubricRead, ScoringType


class OfflinePackageCriterionRead(BaseModel):
    id: int
    nos_id: int
    criterion_code: str
    description: str
    scoring_type: ScoringType
    max_score: Decimal | None
    required_level: Decimal | None
    mandatory: bool
    safety_critical: bool
    allowed_outcomes: list[str] | None
    sort_order: int
    rubric: RubricRead | None = None


class OfflinePackageTaskRead(BaseModel):
    id: int
    nos_id: int
    nos_code: str
    title: str
    sort_order: int
    criteria: list[OfflinePackageCriterionRead]


class OfflinePackageResultRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    criterion_id: int
    task_id: int
    score: Decimal | None
    outcome: str | None
    observation: str | None
    is_borderline: bool
    needs_more_evidence: bool
    version: int
    client_id: uuid.UUID | None
    updated_at: datetime


class OfflinePackageObservationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    criterion_id: int | None
    text: str
    author_id: int
    created_at: datetime


class OfflinePackageAssignmentRead(BaseModel):
    id: int
    status: str
    mode: str
    scheduled_at: datetime | None
    duration_minutes: int
    venue: str | None
    instructions: str | None
    qualification_id: int
    qualification_code: str
    qualification_title: str
    qualification_version_id: int
    qualification_version: str
    worker_display_name: str
    worker_trade: str | None


class OfflinePackageResponse(BaseModel):
    package_version: str
    etag: str
    generated_at: datetime
    expires_at: datetime
    ttl_days: int
    assignment: OfflinePackageAssignmentRead
    tasks: list[OfflinePackageTaskRead]
    existing_results: list[OfflinePackageResultRead]
    existing_observations: list[OfflinePackageObservationRead]
