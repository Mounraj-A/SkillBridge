from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

TrainingMode = Literal["CLASSROOM", "ONLINE", "BLENDED", "ON_THE_JOB"]
TrainingPlanStatus = Literal["DRAFT", "APPROVED", "SUPERSEDED"]
RecommendationDecision = Literal["PENDING", "APPROVED", "REJECTED"]


# ----------------------------------------------------------------------
# Admin Catalogue CRUD Schemas
# ----------------------------------------------------------------------


class TrainingProviderCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    contact_email: str | None = Field(default=None, max_length=255)
    location: str = Field(min_length=2, max_length=255)
    region: str = Field(min_length=2, max_length=128)
    website: str | None = Field(default=None, max_length=512)
    active: bool = True
    is_illustrative: bool = False


class TrainingProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=255)
    contact_email: str | None = Field(default=None, max_length=255)
    location: str | None = Field(default=None, min_length=2, max_length=255)
    region: str | None = Field(default=None, min_length=2, max_length=128)
    website: str | None = Field(default=None, max_length=512)
    active: bool | None = None
    is_illustrative: bool | None = None


class TrainingProviderRead(BaseModel):
    id: int
    name: str
    contact_email: str | None
    location: str
    region: str
    website: str | None
    active: bool
    is_illustrative: bool
    created_at: datetime
    updated_at: datetime


class TrainingModuleCreate(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=2, max_length=255)
    description: str = Field(min_length=3, max_length=4000)
    duration_hours: Decimal = Field(gt=Decimal("0"), le=Decimal("2000"))
    mode: TrainingMode
    languages: list[str] = Field(min_length=1)
    provider_id: int = Field(gt=0)
    location: str = Field(min_length=2, max_length=255)
    prerequisites_text: str | None = Field(default=None, max_length=1000)
    prerequisite_module_codes: list[str] = Field(default_factory=list)
    seats_available: int | None = Field(default=None, ge=0)
    next_start_date: date | None = None
    availability_note: str | None = Field(default=None, max_length=1000)
    resource_url: str | None = Field(default=None, max_length=512)
    active: bool = True
    is_illustrative: bool = False


class TrainingModuleUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=255)
    description: str | None = Field(default=None, min_length=3, max_length=4000)
    duration_hours: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("2000"))
    mode: TrainingMode | None = None
    languages: list[str] | None = None
    provider_id: int | None = Field(default=None, gt=0)
    location: str | None = Field(default=None, min_length=2, max_length=255)
    prerequisites_text: str | None = Field(default=None, max_length=1000)
    prerequisite_module_codes: list[str] | None = None
    seats_available: int | None = Field(default=None, ge=0)
    next_start_date: date | None = None
    availability_note: str | None = Field(default=None, max_length=1000)
    resource_url: str | None = Field(default=None, max_length=512)
    active: bool | None = None
    is_illustrative: bool | None = None


class TrainingModuleRead(BaseModel):
    id: int
    code: str
    revision: int
    is_latest: bool
    title: str
    description: str
    duration_hours: Decimal
    mode: TrainingMode
    languages: list[str]
    provider_id: int
    provider_name: str
    provider_location: str
    provider_active: bool
    location: str
    prerequisites_text: str | None
    prerequisite_module_codes: list[str]
    seats_available: int | None
    next_start_date: date | None
    availability_note: str | None
    resource_url: str | None
    active: bool
    is_illustrative: bool
    referenced_by_plan: bool = False
    created_at: datetime
    updated_at: datetime


class CompetencyMappingCreate(BaseModel):
    module_code: str = Field(min_length=2, max_length=64)
    qualification_code: str = Field(min_length=2, max_length=64)
    nos_code: str = Field(min_length=2, max_length=64)
    criterion_code: str | None = Field(default=None, max_length=64)
    relevance_weight: int = Field(default=3, ge=1, le=5)
    note: str | None = Field(default=None, max_length=1000)
    active: bool = True


class CompetencyMappingUpdate(BaseModel):
    relevance_weight: int | None = Field(default=None, ge=1, le=5)
    note: str | None = Field(default=None, max_length=1000)
    active: bool | None = None


class CompetencyMappingRead(BaseModel):
    id: int
    module_code: str
    module_title: str | None = None
    qualification_code: str
    nos_code: str
    criterion_code: str | None
    relevance_weight: int
    note: str | None
    active: bool
    needs_attention: bool = False
    attention_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class QualificationProgrammeHoursUpdate(BaseModel):
    full_programme_hours: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("5000"))


class QualificationProgrammeHoursRead(BaseModel):
    qualification_id: int
    code: str
    title: str
    full_programme_hours: Decimal | None


class CoverageCriterionRow(BaseModel):
    qualification_code: str
    qualification_title: str
    version: str
    nos_code: str
    nos_title: str
    criterion_code: str
    criterion_description: str
    mapped_modules: list[dict[str, Any]]
    uncovered: bool


class TrainingCoverageReport(BaseModel):
    items: list[CoverageCriterionRow]
    uncovered_count: int
    data_quality_warnings: list[str] = Field(default_factory=list)


class PaginatedResponse(BaseModel):
    items: list[Any]
    total: int
    page: int
    page_size: int


# ----------------------------------------------------------------------
# Assessor / Admin Training Plan & Recommendation Schemas
# ----------------------------------------------------------------------


class DecideRecommendationRequest(BaseModel):
    decision: Literal["APPROVED", "REJECTED"]
    reason: str | None = Field(default=None, max_length=1000)


class SuggestAlternativeRequest(BaseModel):
    module_code: str = Field(min_length=2, max_length=64)
    reason: str = Field(min_length=3, max_length=1000)
    alternative_of: int | None = Field(default=None, gt=0)
    criterion_codes: list[str] | None = None


class ApproveTrainingPlanRequest(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)


class TrainingRecommendationRead(BaseModel):
    id: int
    plan_id: int
    module_id: int
    module_revision: int
    module_code: str
    module_title: str
    module_description: str
    duration_hours: Decimal
    mode: TrainingMode
    languages: list[str]
    provider_id: int
    provider_name: str
    provider_city: str
    provider_contact_email: str | None = None
    prerequisites_text: str | None
    prerequisite_module_codes: list[str]
    availability_note: str | None
    seats_available: int | None
    next_start_date: date | None
    resource_url: str | None
    covers: list[dict[str, Any]]
    rank: int
    reasons: list[dict[str, Any]]
    decision: RecommendationDecision
    decision_reason: str | None = None
    decided_by: int | None = None
    decided_at: datetime | None = None
    alternative_of: int | None = None
    is_alternative: bool
    is_assessor_suggested: bool
    is_unmapped_suggestion: bool
    prerequisite_of_module_codes: list[str]


class TrainingPlanMetaRead(BaseModel):
    id: int
    assignment_id: int
    plan_number: int
    status: TrainingPlanStatus
    skill_gap_run_id: int
    generated_at: datetime
    generated_on_ist: date
    reviewed_at: datetime | None = None


class TrainingPlanRead(BaseModel):
    id: int
    assignment_id: int
    assignment_status: str
    worker_id: int
    skill_gap_run_id: int
    qualification_code: str
    qualification_title: str
    plan_number: int
    status: TrainingPlanStatus
    generated_by: int
    generated_at: datetime
    generated_on_ist: date
    reviewed_by: int | None = None
    reviewed_at: datetime | None = None
    approval_comment: str | None = None
    engine_version: str
    input_fingerprint: str
    summary: dict[str, Any]
    recommendations: list[TrainingRecommendationRead]
    disclaimer: str


class AssessmentTrainingPlanResponse(BaseModel):
    assignment_id: int
    assignment_status: str
    qualification_code: str
    qualification_title: str
    has_approved_gap_run: bool
    latest_plan: TrainingPlanRead | None = None
    plans: list[TrainingPlanMetaRead] = Field(default_factory=list)


# ----------------------------------------------------------------------
# Worker-safe Training Plan Projection (Rules 3, 4, 6, 10):
# NO module_revision, rank, alternative flags, assessor-suggested flags,
# rejected items, assessor reasons, contact_email, scores, or raw numbers.
# ----------------------------------------------------------------------


class WorkerApprovedModuleRead(BaseModel):
    recommendation_id: int
    title: str
    description: str
    duration_hours: Decimal
    mode: TrainingMode
    languages: list[str]
    provider_name: str
    provider_city: str
    prerequisites_text: str | None = None
    prerequisite_titles: list[str] = Field(default_factory=list)
    prerequisite_warnings: list[str] = Field(default_factory=list)
    availability_note: str | None = None
    resource_url: str | None = None
    can_enrol: bool = True
    enrol_blocked_reason: str | None = None
    headline: str
    addressed_skills: list[str]
    reason: str


class WorkerUncoveredSkillRead(BaseModel):
    criterion_description: str
    note: str


class WorkerTrainingPlanRead(BaseModel):
    assignment_id: int
    qualification_title: str
    approved_at: datetime
    message: str
    disclaimer: str
    total_recommended_hours: Decimal
    training_saved_hours: Decimal | None = None
    training_saved_is_estimate: bool = False
    modules: list[WorkerApprovedModuleRead]
    uncovered_skills: list[WorkerUncoveredSkillRead] = Field(default_factory=list)


# ----------------------------------------------------------------------
# P19b Enrolment, Self-Reported Progress & Proof Schemas
# ----------------------------------------------------------------------

EnrolmentStatus = Literal[
    "REQUESTED",
    "ENROLLED",
    "IN_PROGRESS",
    "COMPLETION_CLAIMED",
    "COMPLETED",
    "WITHDRAWN",
    "DECLINED",
]
ProofReviewStatus = Literal["PENDING", "ACCEPTED", "REJECTED"]
ProofScanStatus = Literal["CLEAN", "INFECTED", "SKIPPED_DEV", "SCAN_FAILED"]


class WorkerEnrolRequest(BaseModel):
    recommendation_id: int = Field(gt=0)
    note: str | None = Field(default=None, max_length=1000)


class ReviewerEnrolOverrideRequest(BaseModel):
    recommendation_id: int = Field(gt=0)
    override_prerequisite_reason: str = Field(min_length=3, max_length=1000)


class WorkerProgressUpdateRequest(BaseModel):
    version: int = Field(ge=1)
    reported_progress_percent: int | None = Field(default=None, ge=0, le=100)
    note: str | None = Field(default=None, max_length=1000)
    provider_reference_text: str | None = Field(default=None, max_length=500)


class WorkerEnrolmentActionRequest(BaseModel):
    version: int | None = Field(default=None, ge=1)
    note: str | None = Field(default=None, max_length=1000)


class ClaimCompletionRequest(BaseModel):
    version: int | None = Field(default=None, ge=1)
    provider_reference_text: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=1000)


class ConfirmEnrolmentRequest(BaseModel):
    version: int | None = Field(default=None, ge=1)
    override_prerequisite_reason: str | None = Field(default=None, max_length=1000)
    note: str | None = Field(default=None, max_length=1000)


class DeclineEnrolmentRequest(BaseModel):
    version: int | None = Field(default=None, ge=1)
    reason: str = Field(min_length=3, max_length=1000)


class ConfirmCompletionRequest(BaseModel):
    version: int | None = Field(default=None, ge=1)
    reason: str | None = Field(default=None, max_length=1000)


class RejectCompletionClaimRequest(BaseModel):
    version: int | None = Field(default=None, ge=1)
    reason: str = Field(min_length=3, max_length=1000)


class ReviewProofRequest(BaseModel):
    decision: Literal["ACCEPTED", "REJECTED"]
    comment: str | None = Field(default=None, max_length=1000)


class TrainingProofUrlRead(BaseModel):
    proof_id: int
    enrolment_id: int
    url: str
    expires_in_seconds: int
    original_filename: str
    mime: str
    disposition: str


class TrainingProofWorkerRead(BaseModel):
    """Worker-safe proof view (never exposes storage_key or internal reviewer ids)."""

    id: int
    enrolment_id: int
    original_filename: str
    mime: str
    size_bytes: int
    sha256: str
    scan_status: ProofScanStatus
    uploaded_at: datetime
    review_status: ProofReviewStatus
    reviewed_at: datetime | None = None
    review_comment: str | None = None


class TrainingProofReviewerRead(TrainingProofWorkerRead):
    """Assessor/Admin proof view (still never exposes storage_key)."""

    uploaded_by: int
    reviewed_by: int | None = None


class TrainingEnrolmentEventWorkerRead(BaseModel):
    id: int
    from_status: str | None = None
    to_status: str
    role: str
    reason: str | None = None
    confirmed_without_proof: bool = False
    at: datetime


class TrainingEnrolmentEventReviewerRead(TrainingEnrolmentEventWorkerRead):
    actor_id: int


class WorkerEnrolmentRead(BaseModel):
    id: int
    plan_recommendation_id: int
    module_title: str
    module_description: str
    duration_hours: Decimal
    mode: TrainingMode
    provider_name: str
    provider_city: str
    status: EnrolmentStatus
    reported_progress_percent: int | None = None
    progress_is_self_reported: bool = True
    confirmed_without_proof: bool = False
    provider_reference_text: str | None = None
    note: str | None = None
    decision_reason: str | None = None
    claim_valid: bool = False
    enrolled_at: datetime | None = None
    started_at: datetime | None = None
    completion_claimed_at: datetime | None = None
    completed_at: datetime | None = None
    confirmed_at: datetime | None = None
    prerequisite_warnings: list[str] = Field(default_factory=list)
    prerequisite_overridden: bool = False
    version: int
    created_at: datetime
    updated_at: datetime
    proofs: list[TrainingProofWorkerRead] = Field(default_factory=list)
    events: list[TrainingEnrolmentEventWorkerRead] = Field(default_factory=list)


class ReviewerEnrolmentRead(BaseModel):
    id: int
    worker_id: int
    worker_name: str
    assignment_id: int
    plan_id: int
    plan_recommendation_id: int
    module_id: int
    module_code: str
    module_revision: int
    module_title: str
    provider_id: int
    provider_name: str
    status: EnrolmentStatus
    reported_progress_percent: int | None = None
    enrolled_at: datetime | None = None
    started_at: datetime | None = None
    completion_claimed_at: datetime | None = None
    completed_at: datetime | None = None
    confirmed_by: int | None = None
    confirmed_at: datetime | None = None
    confirmed_without_proof: bool = False
    provider_reference_text: str | None = None
    note: str | None = None
    decision_reason: str | None = None
    unmet_prerequisite_codes: list[str] = Field(default_factory=list)
    unmet_prerequisite_titles: list[str] = Field(default_factory=list)
    prerequisite_overridden: bool = False
    prerequisite_override_reason: str | None = None
    claim_valid: bool = False
    can_confirm_with_proof: bool = False
    version: int
    created_at: datetime
    updated_at: datetime
    proofs: list[TrainingProofReviewerRead] = Field(default_factory=list)
    events: list[TrainingEnrolmentEventReviewerRead] = Field(default_factory=list)


class TrainingCompletionReportRow(BaseModel):
    module_code: str
    module_title: str
    provider_id: int
    provider_name: str
    provider_city: str
    total_enrolments: int
    requested_count: int
    enrolled_count: int
    in_progress_count: int
    completion_claimed_count: int
    completed_count: int
    withdrawn_count: int
    declined_count: int
    confirmed_without_proof_count: int
    duration_sample_count: int
    excluded_duration_count: int
    avg_completion_hours: Decimal | None = None
    median_completion_hours: Decimal | None = None


class TrainingCompletionReportResponse(BaseModel):
    items: list[TrainingCompletionReportRow]
    total: int
    page: int
    page_size: int
    overall_completed_count: int
    overall_confirmed_without_proof_count: int
    overall_duration_sample_count: int
    overall_excluded_duration_count: int
    overall_avg_completion_hours: Decimal | None = None
    overall_median_completion_hours: Decimal | None = None
