from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ReportStatus = Literal["DRAFT", "SUBMITTED", "SUPERSEDED", "FINAL"]
PdfStatus = Literal["PENDING", "READY", "FAILED"]
ReportDecisionValue = Literal["APPROVED", "REJECTED", "REASSESSMENT_REQUIRED"]


class ReportSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    acknowledge: bool
    expected_version: int | None = None


class ReportDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: ReportDecisionValue
    comment: str | None = Field(default=None, max_length=2000)
    comment_for_worker: str | None = Field(default=None, max_length=500)
    expected_version: int = Field(ge=1)


class AssignReviewerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewer_user_id: int = Field(ge=1)


class ReportDecisionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    report_id: int
    assignment_id: int
    decision: ReportDecisionValue
    comment: str | None
    comment_for_worker: str | None
    decided_by: int
    decided_at: datetime
    decider_role: str


class AwardingReviewerAssignmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    assignment_id: int
    reviewer_user_id: int
    reviewer_name: str
    reviewer_email: str | None = None
    active: bool
    created_at: datetime
    deactivated_at: datetime | None = None


class AssessmentReportSummaryRead(BaseModel):
    id: int
    assignment_id: int
    assignment_status: str
    version: int
    status: ReportStatus
    pdf_status: PdfStatus
    failure_reason: str | None = None
    content_hash: str
    pdf_sha256: str | None = None
    worker_pdf_sha256: str | None = None
    template_version: str
    engine_version: str
    generated_at: datetime
    submitted_at: datetime | None = None
    submission_acknowledged: bool
    awaiting_reviewer_assignment: bool = False
    decision: ReportDecisionRead | None = None
    disclaimer: str


class AssessmentReportDetailRead(AssessmentReportSummaryRead):
    source_ids: dict[str, Any]
    reviewer_snapshot: dict[str, Any]
    assigned_reviewers: list[AwardingReviewerAssignmentRead] = Field(default_factory=list)


class AssessmentReportsWorkspaceRead(BaseModel):
    assignment_id: int
    assignment_status: str
    has_approved_gap_run: bool
    latest_report: AssessmentReportDetailRead | None = None
    history: list[AssessmentReportSummaryRead] = Field(default_factory=list)


class ReviewerQueueItemRead(BaseModel):
    report_id: int
    assignment_id: int
    assignment_status: str
    version: int
    report_status: ReportStatus
    pdf_status: PdfStatus
    worker_display_name: str
    qualification_code: str
    qualification_title: str
    qualification_version: str
    is_illustrative: bool
    submitted_at: datetime | None = None
    decision: ReportDecisionRead | None = None
    content_hash: str
    disclaimer: str


class ReportDownloadUrlRead(BaseModel):
    report_id: int
    audience: Literal["REVIEWER", "WORKER"]
    url: str
    expires_in_seconds: int
    sha256: str


class WorkerReportItemRead(BaseModel):
    report_id: int
    assignment_id: int
    version: int
    qualification_title: str
    qualification_version: str
    is_illustrative: bool
    decision: ReportDecisionValue
    neutral_decision_label: str
    decided_at: datetime
    comment_for_worker: str | None = None
    worker_snapshot: dict[str, Any]
    pdf_ready: bool
    disclaimer: str


class PublicVerifyReportRead(BaseModel):
    valid: bool = True
    report_id: int
    version: int
    decision_date: datetime
    qualification_title: str
    qualification_version: str
    neutral_decision_label: str
    content_hash: str
    pdf_sha256: str | None = None
    worker_pdf_sha256: str | None = None
    expires_at: datetime
    disclaimer: str


class AdminReportRowRead(BaseModel):
    report_id: int
    assignment_id: int
    assignment_status: str
    version: int
    status: ReportStatus
    pdf_status: PdfStatus
    failure_reason: str | None = None
    awaiting_reviewer_assignment: bool
    assigned_reviewer_count: int
    content_hash: str
    pdf_sha256: str | None = None
    worker_pdf_sha256: str | None = None
    generated_at: datetime
    submitted_at: datetime | None = None
    decision: ReportDecisionValue | None = None
    decided_at: datetime | None = None
    verification_token_id: int | None = None
    verification_token_expires_at: datetime | None = None
    verification_token_revoked_at: datetime | None = None
    verification_token_use_count: int = 0


class AdminReviewerUserRead(BaseModel):
    id: int
    name: str
    email: str | None
    mobile: str | None
    status: str
    mfa_enabled: bool
    created_at: datetime


class TokenRevokeResponse(BaseModel):
    token_id: int
    report_id: int
    revoked_at: datetime
