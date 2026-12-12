import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.qualifications.schemas import RubricRead, ScoringType

IdentityCheckMethod = Literal["VISUAL", "ID_DOCUMENT", "OTHER"]

_LONG_DIGITS_RE = re.compile(r"(?:\d[\s-]*){6,}")


def _validate_no_id_numbers(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if _LONG_DIGITS_RE.search(cleaned):
        raise ValueError(
            "Do not record ID numbers or long numeric identifiers in the identity check note."
        )
    return cleaned


class StartAssessmentRequest(BaseModel):
    method: IdentityCheckMethod
    note: str | None = Field(
        default=None,
        max_length=250,
        description="Optional identity confirmation observation. Do not record ID numbers.",
    )

    @field_validator("note")
    @classmethod
    def check_no_id_numbers(cls, value: str | None) -> str | None:
        return _validate_no_id_numbers(value)


class AssessmentIdentityCheckRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    assignment_id: int
    checked_by: int
    method: IdentityCheckMethod
    note: str | None
    confirmed_at: datetime


class ResultUpsertRequest(BaseModel):
    """
    Create or update a criterion score/outcome during IN_PROGRESS assessment.

    - Omit `client_id` for non-idempotent updates (guarded strictly by `version`).
    - Provide `client_id` (UUID) for idempotent create retries: same client_id + same
      payload returns the existing row; same client_id + different payload returns 409.
    - Note: `outcome='NOT_ASSESSED'` is valid ONLY for non-mandatory, non-safety_critical
      criteria with a reason in `observation`, and MUST be treated as PENDING_VERIFICATION
      by the downstream gap engine (never as a gap or a pass).
    """

    score: Decimal | None = None
    outcome: str | None = Field(default=None, max_length=128)
    observation: str | None = Field(default=None, max_length=1000)
    version: int | None = None
    client_id: uuid.UUID | None = None
    device_id: str | None = Field(default=None, max_length=128)


class ResultFlagsRequest(BaseModel):
    is_borderline: bool = False
    needs_more_evidence: bool = False
    version: int | None = None


class AssessmentResultRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    assignment_id: int
    criterion_id: int
    task_id: int
    score: Decimal | None
    outcome: str | None
    observation: str | None
    is_borderline: bool
    needs_more_evidence: bool
    entered_by: int
    version: int
    client_id: uuid.UUID | None
    device_id: str | None
    created_at: datetime
    updated_at: datetime


class ObservationCreateRequest(BaseModel):
    task_id: int
    criterion_id: int | None = None
    text: str = Field(min_length=1, max_length=1000)

    @field_validator("text")
    @classmethod
    def check_non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Observation text must not be blank.")
        return cleaned


class AssessorObservationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    assignment_id: int
    task_id: int
    criterion_id: int | None
    text: str
    author_id: int
    created_at: datetime


class SubmitAssessmentRequest(BaseModel):
    version: int | None = None


class CorrectionCreateRequest(BaseModel):
    criterion_id: int
    new_score: Decimal | None = None
    new_outcome: str | None = Field(default=None, max_length=128)
    reason: str = Field(min_length=3, max_length=1000)


class AssessmentCorrectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    assignment_id: int
    result_id: int
    old_value: dict[str, Any]
    new_value: dict[str, Any]
    reason: str
    requested_by: int
    approved_by: int | None
    status: str
    created_at: datetime


class ChecklistCriterionRead(BaseModel):
    id: int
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
    result: AssessmentResultRead | None = None
    observations: list[AssessorObservationRead] = Field(default_factory=list)
    usable_evidence_count: int = 0
    verified_evidence_count: int = 0
    pending_verification_count: int = 0
    rejected_evidence_count: int = 0
    additional_evidence_required_count: int = 0
    has_usable_evidence: bool = False
    has_verified_evidence: bool = False


class ChecklistTaskRead(BaseModel):
    id: int
    nos_id: int
    nos_code: str
    title: str
    sort_order: int
    criteria: list[ChecklistCriterionRead] = Field(default_factory=list)
    task_observations: list[AssessorObservationRead] = Field(default_factory=list)


class MissingCriterionInfo(BaseModel):
    criterion_id: int
    criterion_code: str
    nos_code: str
    mandatory: bool
    safety_critical: bool
    description: str


class ChecklistProgressSummary(BaseModel):
    total_criteria: int
    entered_criteria: int
    mandatory_total: int
    mandatory_entered: int
    safety_critical_total: int
    safety_critical_entered: int
    needs_more_evidence_count: int
    needs_more_evidence_criteria: list[MissingCriterionInfo] = Field(default_factory=list)
    unverified_scored_criteria_count: int = 0
    unverified_scored_criteria: list[MissingCriterionInfo] = Field(default_factory=list)
    open_high_flags_count: int = 0
    open_high_flags: list["ScoringFlagRead"] = Field(default_factory=list)


class ScoringFlagRead(BaseModel):
    """Advisory scoring-support flag visible only to assigned assessors and read-only admins."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    assignment_id: int
    criterion_id: int | None
    criterion_code: str | None = None
    flag_type: str
    group: Literal["WORKFLOW", "AUTOMATED"]
    severity: Literal["HIGH", "MEDIUM", "LOW"]
    explanation: str
    evidence_ids: list[int] = Field(default_factory=list)
    confidence: float | None = None
    input_fingerprint: str
    engine_version: str
    status: Literal["OPEN", "ACKNOWLEDGED", "DISMISSED", "RESOLVED"]
    resolution_reason: str | None = None
    acted_by: int | None = None
    acted_by_name: str | None = None
    acted_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ScoringFlagDismissRequest(BaseModel):
    """Required plain-text reason when an assessor dismisses an advisory flag."""

    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def check_reason(cls, value: str) -> str:
        clean = value.replace("\r\n", "\n").strip()
        if len(clean) < 3:
            raise ValueError("Dismiss reason must be at least 3 non-whitespace characters.")
        return clean


class ScoringAnalysisResponse(BaseModel):
    """Grouped output from POST /assessments/{id}/analyze-scoring."""

    assignment_id: int
    assignment_status: str
    engine_version: str
    automated_status: Literal["COMPLETED", "CONSENT_REQUIRED"]
    automated_error_code: str | None = None
    automated_message: str | None = None
    ai_consent_granted: bool
    advisory_disclaimer: str
    workflow_flags: list[ScoringFlagRead] = Field(default_factory=list)
    automated_flags: list[ScoringFlagRead] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)


class ScoringFlagListResponse(BaseModel):
    """Filtered list response for GET /assessments/{id}/scoring-flags."""

    assignment_id: int
    ai_consent_granted: bool
    automated_status: Literal["COMPLETED", "CONSENT_REQUIRED"]
    advisory_disclaimer: str
    items: list[ScoringFlagRead] = Field(default_factory=list)


class ChecklistResponse(BaseModel):
    assignment_id: int
    status: str
    version: int
    mode: str
    scheduled_at: datetime | None
    started_at: datetime | None
    submitted_at: datetime | None
    worker_name: str
    qualification_id: int
    qualification_code: str
    qualification_title: str
    qualification_version_id: int
    qualification_version: str
    is_illustrative: bool
    identity_check: AssessmentIdentityCheckRead | None = None
    progress: ChecklistProgressSummary
    tasks: list[ChecklistTaskRead] = Field(default_factory=list)
    corrections: list[AssessmentCorrectionRead] = Field(default_factory=list)
