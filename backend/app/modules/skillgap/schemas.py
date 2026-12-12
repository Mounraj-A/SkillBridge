from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

GapRunStatus = Literal["DRAFT", "RETURNED", "SUPERSEDED", "APPROVED"]
GapCriterionStatus = Literal[
    "DEMONSTRATED",
    "PARTIALLY_DEMONSTRATED",
    "GAP_IDENTIFIED",
    "PENDING_VERIFICATION",
]


class ApproveSkillGapRunRequest(BaseModel):
    acknowledge_pending: bool = False
    comment: str | None = Field(default=None, max_length=1000)


class ReturnSkillGapRunRequest(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)


class SkillGapNosSummaryRead(BaseModel):
    nos_id: int
    nos_code: str
    nos_title: str
    total_criteria: int
    demonstrated_count: int
    partially_demonstrated_count: int
    gap_identified_count: int
    pending_verification_count: int


class SkillGapCriticalItemRead(BaseModel):
    criterion_id: int
    criterion_code: str
    nos_code: str
    status: GapCriterionStatus
    is_mandatory: bool
    is_safety_critical: bool
    critical_reason: str


class SkillGapResultRead(BaseModel):
    id: int
    run_id: int
    criterion_id: int
    criterion_code: str
    criterion_description: str
    nos_id: int
    nos_code: str
    nos_title: str
    scoring_type: str
    status: GapCriterionStatus
    is_mandatory: bool
    is_safety_critical: bool
    critical: bool
    critical_reason: str | None = None
    data_quality_warning: str | None = None
    required_level: Decimal | None = None
    assessed_score: Decimal | None = None
    assessed_outcome: str | None = None
    rubric_level_label: str | None = None
    verified_evidence_ids: list[int] = Field(default_factory=list)
    worker_reason_code: str
    explanation: str


class SkillGapRunSummaryRead(BaseModel):
    """Counts per status plus critical items list; never an overall pass/competent/percentage."""

    total_criteria: int
    demonstrated_count: int
    partially_demonstrated_count: int
    gap_identified_count: int
    pending_verification_count: int
    data_quality_warning_count: int
    critical_items: list[SkillGapCriticalItemRead]
    nos_summaries: list[SkillGapNosSummaryRead]


class SkillGapRunMetaRead(BaseModel):
    id: int
    assignment_id: int
    run_number: int
    status: GapRunStatus
    engine_version: str
    input_fingerprint: str
    total_criteria: int
    demonstrated_count: int
    partially_demonstrated_count: int
    gap_identified_count: int
    pending_verification_count: int
    data_quality_warning_count: int
    generated_at: datetime
    approved_at: datetime | None = None
    returned_at: datetime | None = None


class SkillGapRunRead(BaseModel):
    id: int
    assignment_id: int
    assignment_status: str
    worker_id: int
    qualification_id: int
    qualification_version_id: int
    qualification_version: str
    qualification_code: str
    qualification_title: str
    run_number: int
    status: GapRunStatus
    engine_version: str
    input_fingerprint: str
    generated_by: int
    generated_at: datetime
    approved_by: int | None = None
    approved_at: datetime | None = None
    approval_comment: str | None = None
    acknowledge_pending: bool = False
    returned_by: int | None = None
    returned_at: datetime | None = None
    return_comment: str | None = None
    summary: SkillGapRunSummaryRead
    results: list[SkillGapResultRead]
    disclaimer: str


class AssessmentSkillGapsResponse(BaseModel):
    assignment_id: int
    assignment_status: str
    qualification_code: str
    qualification_title: str
    qualification_version: str
    latest_run: SkillGapRunRead | None = None
    runs: list[SkillGapRunMetaRead] = Field(default_factory=list)


# ----------------------------------------------------------------------
# Worker-facing schema (Rule 1):
# Strictly neutral labels, criterion description, NOS title, Required item
# tag, and fixed number-free wording mapped from worker_reason_code.
# NO scores, observations, rubric labels, flags, evidence IDs, or numbers.
# ----------------------------------------------------------------------


class WorkerSkillGapCriterionRead(BaseModel):
    criterion_id: int
    criterion_description: str
    status: GapCriterionStatus
    status_label: str
    is_required_item: bool
    worker_reason: str


class WorkerSkillGapNosGroupRead(BaseModel):
    nos_id: int
    nos_title: str
    items: list[WorkerSkillGapCriterionRead]


class WorkerSkillGapReportRead(BaseModel):
    assignment_id: int
    qualification_title: str
    approved_at: datetime
    disclaimer: str
    nos_groups: list[WorkerSkillGapNosGroupRead]
