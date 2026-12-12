from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.assessments.schemas import (
    AssessmentMode,
    AssessmentStatusHistoryRead,
    AssessmentTaskRead,
)
from app.modules.qualifications.matching.schemas import ChoiceStatus, QualificationMatchItem


class AssessorDashboardRead(BaseModel):
    """Dashboard metrics scoped strictly to the authenticated assessor."""

    assigned: int
    pending: int
    scheduled: int
    in_progress: int
    completed: int
    reassessment_requested: int
    unread_notifications: int
    pending_evidence_verification: int = 0
    pending_evidence_verification_available: bool = False
    pending_evidence_verification_note: str


class AssessorCandidateSummaryRead(BaseModel):
    """Candidate summary row returned in the assessor's paginated list."""

    assignment_id: int
    worker_id: int
    worker_name: str
    worker_trade: str | None
    worker_location: str | None
    qualification_id: int
    qualification_code: str
    qualification_title: str
    qualification_version: str
    is_illustrative: bool
    status: str
    choice_status: ChoiceStatus | None = None
    mode: AssessmentMode
    scheduled_at: datetime | None
    duration_minutes: int
    venue: str | None
    version: int
    updated_at: datetime


class AssessorCandidatePage(BaseModel):
    """Paginated list of candidates assigned to this assessor."""

    items: list[AssessorCandidateSummaryRead]
    total: int
    page: int
    page_size: int


class AssessorCandidateProfileRead(BaseModel):
    """
    Strictly scoped worker profile visible to an assigned assessor.

    Excludes dob, gender, mobile, email, credentials, MFA secrets, and consent history.
    """

    worker_id: int
    worker_name: str
    trade: str | None
    years_experience: float | None
    location: str | None
    preferred_language: str
    profile_completion_percentage: int


class AssessorWorkExperienceRead(BaseModel):
    """Worker work experience visible to an assigned assessor (verbatim original text)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    trade: str | None
    role_title: str | None
    employer_name: str | None
    years_experience: float | None
    daily_activities: str | None
    original_description: str
    status: str
    created_at: datetime
    updated_at: datetime


class AssessorCandidateSkillRead(BaseModel):
    """
    Worker skill shown to assessor; always explicitly marked claimed=True and never verified.
    """

    id: int
    skill_name: str
    source: Literal["AI", "MANUAL"]
    confidence: float | None
    status: Literal["DECLARED", "CONFIRMED"]
    claimed: Literal[True] = True


class AssessorDocumentMetaRead(BaseModel):
    """Non-sensitive document metadata visible to assessor (no storage_key, no ID_DOC)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    doc_type: str
    original_filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    created_at: datetime


class AssessorDocumentUrlRead(BaseModel):
    """Short-lived signed document access response (no storage_key)."""

    document_id: int
    original_filename: str
    mime_type: str
    url: str
    expires_in_seconds: int
    expires_at: datetime


class AssessorQualificationChoiceSummary(BaseModel):
    id: int
    qualification_id: int
    qualification_version_id: int
    qualification_code: str
    qualification_title: str
    version: str
    is_illustrative: bool
    status: ChoiceStatus
    note: str | None
    assessor_review_note: str | None
    reviewed_at: datetime | None
    info_requested_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AssessorMatchSummaryRead(BaseModel):
    run_id: str | None = None
    created_at: datetime | None = None
    no_strong_match: bool = True
    disclaimer: str
    suggestions: list[QualificationMatchItem] = Field(default_factory=list)


class AssessorAssignmentHistoryItem(BaseModel):
    id: int
    qualification_code: str
    qualification_title: str
    qualification_version: str
    status: str
    mode: AssessmentMode
    scheduled_at: datetime | None
    updated_at: datetime


class AssessorCurrentAssignmentRead(BaseModel):
    id: int
    worker_id: int
    qualification_id: int
    qualification_version_id: int
    qualification_code: str
    qualification_title: str
    qualification_version: str
    is_illustrative: bool
    warning: str | None
    mode: AssessmentMode
    scheduled_at: datetime | None
    duration_minutes: int
    venue: str | None
    instructions: str | None
    status: str
    version: int
    created_at: datetime
    updated_at: datetime
    tasks: list[AssessmentTaskRead] = Field(default_factory=list)
    history: list[AssessmentStatusHistoryRead] = Field(default_factory=list)


class AssessorCandidateDetailRead(BaseModel):
    """Complete assessor dossier for one assigned candidate."""

    assignment: AssessorCurrentAssignmentRead
    profile: AssessorCandidateProfileRead
    media_consent_granted: bool
    experiences: list[AssessorWorkExperienceRead] = Field(default_factory=list)
    skills: list[AssessorCandidateSkillRead] = Field(default_factory=list)
    qualification_choice: AssessorQualificationChoiceSummary | None = None
    latest_match_summary: AssessorMatchSummaryRead | None = None
    previous_assessments: list[AssessorAssignmentHistoryItem] = Field(default_factory=list)
    documents: list[AssessorDocumentMetaRead] = Field(default_factory=list)


class ConfirmQualificationRequest(BaseModel):
    note: str | None = Field(default=None, max_length=1000)
    version: int | None = None


class FlagMismatchRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)
    version: int | None = None


class RequestMoreInfoRequest(BaseModel):
    message: str = Field(min_length=3, max_length=1000)
    version: int | None = None


class QualificationReviewActionResponse(BaseModel):
    assignment_id: int
    assignment_status: str
    assignment_version: int
    choice_status: ChoiceStatus
    assessor_review_note: str | None
    reviewed_at: datetime | None
    info_requested_at: datetime | None
