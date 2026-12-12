from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.modules.evidence.schemas import EvidenceIntegrityFlagRead

StudyCondition = Literal["BASELINE", "SKILLBRIDGE"]
ReviewerRole = Literal["SECOND", "THIRD_ADJUDICATOR"]
ReviewerAssignmentStatus = Literal["ASSIGNED", "IN_PROGRESS", "SUBMITTED", "VOIDED", "EXCLUDED"]
DisputeStatus = Literal["OPEN", "RESOLVED", "WITHDRAWN"]
AgreementScope = Literal["CRITERION", "ASSESSMENT", "STUDY"]


class ReviewerAssignmentCreate(BaseModel):
    assignment_id: int = Field(gt=0)
    reviewer_id: int = Field(gt=0)
    condition: StudyCondition | None = None
    random_allocate: bool = False
    allocation_seed: int | None = None
    role: ReviewerRole = "SECOND"
    due_at: datetime | None = None


class ReviewerAssignmentRead(BaseModel):
    id: int
    assignment_id: int
    reviewer_id: int
    study_code: str
    condition: StudyCondition
    role: ReviewerRole
    status: ReviewerAssignmentStatus
    allocation_seed: int | None = None
    due_at: datetime | None = None
    started_at: datetime | None = None
    submitted_at: datetime | None = None
    excluded_at: datetime | None = None
    void_reason: str | None = None
    is_synthetic: bool = False
    created_at: datetime
    updated_at: datetime


class ReviewerSummaryItem(BaseModel):
    """Blinded reviewer queue item (zero worker name, id, original assessor, or score leaks)."""

    reviewer_assignment_id: int
    assignment_id: int
    study_code: str
    qualification_code: str
    qualification_title: str
    qualification_version: str
    condition: StudyCondition
    role: ReviewerRole
    status: ReviewerAssignmentStatus
    due_at: datetime | None = None
    started_at: datetime | None = None
    submitted_at: datetime | None = None
    total_criteria: int
    scored_criteria: int


class BlindedRubricLevel(BaseModel):
    label: str
    description: str
    score_value: Decimal | None = None
    outcome_value: str | None = None
    sort_order: int


class BlindedCriterionItem(BaseModel):
    criterion_id: int
    nos_id: int
    nos_code: str
    nos_title: str
    criterion_code: str
    description: str
    scoring_type: Literal["NUMERIC", "CATEGORICAL", "PASS_FAIL"]
    max_score: Decimal | None = None
    allowed_outcomes: list[str] = Field(default_factory=list)
    mandatory: bool
    safety_critical: bool
    # Rubric fields are strictly None in BASELINE condition!
    rubric_title: str | None = None
    rubric_levels: list[BlindedRubricLevel] | None = None
    # Reviewer's own review entry
    review_id: int | None = None
    score: Decimal | None = None
    outcome: str | None = None
    note: str | None = None
    submitted: bool = False
    version: int = 1


class ReviewerEvidenceSegment(BaseModel):
    id: int
    criterion_id: int
    start_sec: int
    end_sec: int
    label: str | None = None


class ReviewerVerifiedEvidenceItem(BaseModel):
    id: int
    criterion_id: int
    type: str
    mime: str
    duration_sec: float | None = None
    original_filename: str
    segments: list[ReviewerEvidenceSegment] = Field(default_factory=list)
    integrity_flags: list[EvidenceIntegrityFlagRead] = Field(default_factory=list)


class BlindedChecklistResponse(BaseModel):
    reviewer_assignment_id: int
    assignment_id: int
    study_code: str
    qualification_code: str
    qualification_title: str
    qualification_version: str
    condition: StudyCondition
    role: ReviewerRole
    status: ReviewerAssignmentStatus
    read_only: bool
    official_non_mutation_notice: str
    baseline_information_notice: str | None = None
    criteria: list[BlindedCriterionItem]
    # Strictly empty in BASELINE or after submit/void!
    verified_evidence: list[ReviewerVerifiedEvidenceItem] = Field(default_factory=list)


class ReviewerPlaybackUrlRead(BaseModel):
    evidence_id: int
    variant: Literal["playback"]
    url: str
    expires_in_seconds: int
    mime: str


class AssessorReviewUpsertRequest(BaseModel):
    score: Decimal | None = None
    outcome: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=2000)
    version: int | None = Field(default=None, ge=1)
    client_id: str | None = Field(default=None, max_length=64)


class AssessorReviewRead(BaseModel):
    id: int
    reviewer_assignment_id: int
    criterion_id: int
    score: Decimal | None = None
    outcome: str | None = None
    note: str | None = None
    submitted: bool
    version: int
    client_id: str | None = None
    updated_at: datetime


class SubmitReviewResponse(BaseModel):
    reviewer_assignment_id: int
    status: ReviewerAssignmentStatus
    submitted_at: datetime
    read_only: bool = True


# ----------------------------------------------------------------------
# Comparison & Disputes
# ----------------------------------------------------------------------


class ComparisonRaterEntry(BaseModel):
    rater_pseudo_code: str
    rater_role: Literal["ORIGINAL_ASSESSOR", "SECOND", "THIRD_ADJUDICATOR"]
    condition: str | None = None
    score: Decimal | None = None
    outcome: str | None = None
    note: str | None = None


class DisputeRead(BaseModel):
    id: int
    assignment_id: int
    criterion_id: int
    status: DisputeStatus
    opened_by: int
    opened_at: datetime
    resolution_note: str | None = None
    resolved_by: int | None = None
    resolved_at: datetime | None = None
    final_value: dict[str, Any] | None = None
    adjudicator_review_id: int | None = None
    is_synthetic: bool = False


class ComparisonCriterionRow(BaseModel):
    criterion_id: int
    nos_code: str
    criterion_code: str
    description: str
    scoring_type: Literal["NUMERIC", "CATEGORICAL", "PASS_FAIL"]
    max_score: Decimal | None = None
    rubric_levels: list[BlindedRubricLevel] = Field(default_factory=list)
    entries: list[ComparisonRaterEntry]
    differs: bool
    difference_summary: str | None = None
    verified_evidence: list[ReviewerVerifiedEvidenceItem] = Field(default_factory=list)
    disputes: list[DisputeRead] = Field(default_factory=list)


class AssessmentComparisonResponse(BaseModel):
    assignment_id: int
    study_code: str
    qualification_code: str
    qualification_title: str
    qualification_version: str
    unlocked: bool
    official_non_mutation_notice: str
    metrics_before_discussion_notice: str
    criteria: list[ComparisonCriterionRow]


class DisputeOpenRequest(BaseModel):
    assignment_id: int = Field(gt=0)
    criterion_id: int = Field(gt=0)
    note: str | None = Field(default=None, max_length=1000)


class DisputeResolveRequest(BaseModel):
    resolution_note: str = Field(min_length=3, max_length=2000)
    score: Decimal | None = None
    outcome: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=1000)
    adjudicator_review_id: int | None = Field(default=None, gt=0)


class DisputeWithdrawRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


# ----------------------------------------------------------------------
# Consistency Analytics, Personal Assessor Metrics & Synthetic Control
# ----------------------------------------------------------------------


class MetricEstimateRead(BaseModel):
    metric: str
    value: Decimal | None = None
    ci_low: Decimal | None = None
    ci_high: Decimal | None = None
    n_items: int
    n_raters: int
    method: str
    warnings: list[str] = Field(default_factory=list)


class BucketMetricsRead(BaseModel):
    scoring_type: str
    n_items: int
    n_assessments: int
    not_rated_by_both_count: int
    exact_agreement_rate: Decimal | None = None
    mean_absolute_difference: Decimal | None = None
    metrics: list[MetricEstimateRead]


class ConditionComparisonRead(BaseModel):
    scoring_type: str
    metric_name: str
    available: bool
    unavailable_reason: str | None = None
    baseline_assessments: int
    skillbridge_assessments: int
    baseline_reviewers: int
    skillbridge_reviewers: int
    baseline_value: Decimal | None = None
    baseline_ci_low: Decimal | None = None
    baseline_ci_high: Decimal | None = None
    skillbridge_value: Decimal | None = None
    skillbridge_ci_low: Decimal | None = None
    skillbridge_ci_high: Decimal | None = None
    observed_difference: Decimal | None = None
    difference_ci_low: Decimal | None = None
    difference_ci_high: Decimal | None = None
    bootstrap_resamples_completed: int = 0
    warnings: list[str] = Field(default_factory=list)


class DisputedCriterionSummaryRead(BaseModel):
    criterion_id: int
    criterion_code: str
    criterion_description: str
    scoring_type: str
    n_items: int
    disagreement_count: int
    disagreement_rate: Decimal
    mean_absolute_difference: Decimal | None = None


class RubricAmbiguityItemRead(BaseModel):
    criterion_id: int
    criterion_code: str
    criterion_description: str
    scoring_type: str
    baseline_items: int
    skillbridge_items: int
    baseline_disagreement_rate: Decimal | None = None
    skillbridge_disagreement_rate: Decimal | None = None
    disagreement_rate_gap: Decimal | None = None


class AgreementTrendPoint(BaseModel):
    computed_at: datetime
    input_fingerprint: str
    n_items: int
    is_synthetic: bool
    summary_metrics: dict[str, Decimal | None] = Field(default_factory=dict)


class QualityAnalyzeRequest(BaseModel):
    include_synthetic: bool = False


class QualityAnalyticsResponse(BaseModel):
    engine_version: str
    input_fingerprint: str
    cached_from_fingerprint: bool = False
    is_synthetic_included: bool
    synthetic_warning_banner: str | None = None
    official_non_mutation_notice: str
    baseline_information_notice: str
    metrics_before_discussion_notice: str
    rubric_clarity_notice: str
    total_assessments: int
    total_valid_items: int
    not_rated_by_both_count: int
    excluded_by_consent_count: int
    consent_exclusion_dates: list[str] = Field(default_factory=list)
    bootstrap_resamples_requested: int
    bootstrap_resamples_completed: int
    overall_buckets: list[BucketMetricsRead]
    condition_buckets: dict[str, list[BucketMetricsRead]]
    condition_comparisons: list[ConditionComparisonRead]
    most_disputed_criteria: list[DisputedCriterionSummaryRead]
    rubric_ambiguity: list[RubricAmbiguityItemRead]
    trend: list[AgreementTrendPoint] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class AssessorPersonalQualityResponse(BaseModel):
    visible: bool
    items_count: int
    min_required: int
    notice: str
    buckets: list[BucketMetricsRead] = Field(default_factory=list)
