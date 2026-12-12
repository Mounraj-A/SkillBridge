from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

VersionStatus = Literal["DRAFT", "ACTIVE", "RETIRED"]
EmbeddingStatus = Literal["PENDING", "DONE", "FAILED"]
ScoringType = Literal["NUMERIC", "CATEGORICAL", "PASS_FAIL"]


class RubricLevelInput(BaseModel):
    label: str = Field(min_length=1, max_length=128)
    score_value: Decimal | None = Field(default=None, ge=Decimal("0"))
    outcome_value: str | None = Field(default=None, max_length=128)
    description: str = Field(min_length=1)
    sort_order: int = Field(default=0, ge=0)


class RubricLevelRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    label: str
    score_value: Decimal | None
    outcome_value: str | None
    description: str
    sort_order: int


class RubricInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    notes: str | None = None
    levels: list[RubricLevelInput] = Field(default_factory=list)


class RubricRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    notes: str | None
    levels: list[RubricLevelRead] = Field(default_factory=list)


class CriterionInput(BaseModel):
    criterion_code: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1)
    max_score: Decimal | None = Field(default=None, gt=Decimal("0"))
    required_level: Decimal | None = Field(default=None, ge=Decimal("0"))
    mandatory: bool = True
    safety_critical: bool = False
    scoring_type: ScoringType
    allowed_outcomes: list[str] | None = None
    sort_order: int = Field(default=0, ge=0)
    rubric: RubricInput | None = None


class CriterionRead(BaseModel):
    id: int
    criterion_code: str
    description: str
    max_score: Decimal | None
    required_level: Decimal | None
    mandatory: bool
    safety_critical: bool
    scoring_type: ScoringType
    allowed_outcomes: list[str] | None
    has_embedding: bool
    sort_order: int
    rubric: RubricRead | None = None


class NOSInput(BaseModel):
    nos_code: str = Field(min_length=1, max_length=64)
    qp_code: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    description: str | None = None
    sort_order: int = Field(default=0, ge=0)
    criteria: list[CriterionInput] = Field(min_length=1)


class NOSRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nos_code: str
    qp_id: int | None
    title: str
    description: str | None
    sort_order: int
    criteria: list[CriterionRead] = Field(default_factory=list)


class QualificationPackInput(BaseModel):
    qp_code: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    description: str | None = None


class QualificationPackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    qp_code: str
    title: str
    description: str | None


class QualificationVersionDetail(BaseModel):
    id: int
    qualification_id: int
    version: str
    status: VersionStatus
    is_active: bool
    effective_from: datetime | None
    effective_to: datetime | None
    retired_at: datetime | None
    embedding_status: EmbeddingStatus
    embedding_model: str | None
    embedding_error: str | None
    created_at: datetime
    updated_at: datetime
    packs: list[QualificationPackRead] = Field(default_factory=list)
    nos_items: list[NOSRead] = Field(default_factory=list)


class QualificationVersionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    qualification_id: int
    version: str
    status: VersionStatus
    is_active: bool
    effective_from: datetime | None
    effective_to: datetime | None
    retired_at: datetime | None
    embedding_status: EmbeddingStatus
    embedding_model: str | None
    embedding_error: str | None
    created_at: datetime
    updated_at: datetime


class QualificationSummary(BaseModel):
    id: int
    code: str
    title: str
    nsqf_level: int | None
    sector: str
    full_programme_hours: Decimal | None = None
    status: str
    is_illustrative: bool
    created_at: datetime
    updated_at: datetime
    versions: list[QualificationVersionSummary] = Field(default_factory=list)


class QualificationDetail(BaseModel):
    id: int
    code: str
    title: str
    nsqf_level: int | None
    sector: str
    full_programme_hours: Decimal | None = None
    status: str
    is_illustrative: bool
    created_at: datetime
    updated_at: datetime
    versions: list[QualificationVersionDetail] = Field(default_factory=list)


# --- Worker-safe public read projections (no scoring internals or non-active versions) ---


class WorkerCriterionRead(BaseModel):
    """Public criterion view for workers: description only, no scoring internals."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    criterion_code: str
    description: str


class WorkerNOSRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nos_code: str
    title: str
    description: str | None
    sort_order: int
    criteria: list[WorkerCriterionRead] = Field(default_factory=list)


class WorkerQualificationPackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    qp_code: str
    title: str
    description: str | None


class WorkerQualificationVersionRead(BaseModel):
    id: int
    version: str
    effective_from: datetime | None
    effective_to: datetime | None
    packs: list[WorkerQualificationPackRead] = Field(default_factory=list)
    nos_items: list[WorkerNOSRead] = Field(default_factory=list)


class WorkerQualificationRead(BaseModel):
    """Worker-facing qualification projection exposing only active version public fields."""

    id: int
    code: str
    title: str
    nsqf_level: int | None
    sector: str
    is_illustrative: bool
    active_version: WorkerQualificationVersionRead


# --- Import & Lifecycle Inputs / Outputs ---


class ImportRowError(BaseModel):
    row: int
    field: str
    message: str


class QualificationImportResponse(BaseModel):
    dry_run: bool
    valid: bool
    format: Literal["json", "csv"]
    qualification_code: str | None = None
    version: str | None = None
    version_id: int | None = None
    version_status: VersionStatus | None = None
    embedding_status: EmbeddingStatus | None = None
    summary: dict[str, int] = Field(default_factory=dict)
    errors: list[ImportRowError] = Field(default_factory=list)


class QualificationVersionUpdate(BaseModel):
    new_version: str | None = Field(default=None, min_length=1, max_length=64)
    effective_from: datetime | None = None
    packs: list[QualificationPackInput] = Field(default_factory=list)
    nos_items: list[NOSInput] = Field(min_length=1)


class EmbeddingStatusRead(BaseModel):
    version_id: int
    qualification_id: int
    version: str
    status: VersionStatus
    embedding_status: EmbeddingStatus
    embedding_model: str | None
    embedding_error: str | None
    total_criteria: int
    embedded_criteria: int
