from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AssessmentMode = Literal["ONLINE", "OFFLINE", "HYBRID"]


class AssessmentTaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nos_id: int
    nos_code: str
    title: str
    sort_order: int


class AssessmentStatusHistoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    from_status: str | None
    to_status: str
    actor_id: int
    reason: str | None
    at: datetime


class AssessmentCreateRequest(BaseModel):
    worker_id: int
    mode: AssessmentMode = "OFFLINE"
    note: str | None = Field(default=None, max_length=500)


class AssessmentAssignRequest(BaseModel):
    assessor_id: int
    version: int | None = None
    reason: str | None = Field(default=None, max_length=500)


class AssessmentScheduleRequest(BaseModel):
    scheduled_at: datetime
    duration_minutes: int = Field(default=60, ge=15, le=480)
    mode: AssessmentMode | None = None
    venue: str | None = Field(default=None, max_length=255)
    instructions: str | None = Field(default=None, max_length=2000)
    version: int | None = None
    reason: str | None = Field(default=None, max_length=500)


class AssessmentCancelRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
    version: int | None = None


class AssessmentAssignmentRead(BaseModel):
    id: int
    worker_id: int
    worker_name: str
    assessor_id: int | None
    assessor_name: str | None
    qualification_id: int
    qualification_code: str
    qualification_title: str
    qualification_version_id: int
    qualification_version: str
    is_illustrative: bool
    warning: str | None = None
    mode: AssessmentMode
    scheduled_at: datetime | None
    duration_minutes: int
    venue: str | None
    instructions: str | None = None
    status: str
    created_by: int
    version: int
    created_at: datetime
    updated_at: datetime
    tasks: list[AssessmentTaskRead] = Field(default_factory=list)
    history: list[AssessmentStatusHistoryRead] = Field(default_factory=list)


class WorkerAssessmentRead(BaseModel):
    """Worker-safe assignment projection: assessor display name only, no contact PII."""

    id: int
    status: str
    mode: AssessmentMode
    scheduled_at: datetime | None
    duration_minutes: int
    venue: str | None
    instructions: str | None = None
    qualification_code: str
    qualification_title: str
    qualification_version: str
    is_illustrative: bool
    assessor_display_name: str | None
    approval_status_label: str | None = None
    tasks: list[AssessmentTaskRead] = Field(default_factory=list)
    updated_at: datetime


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    notification_type: str
    title: str
    body: str
    entity_type: str
    entity_id: str
    read_at: datetime | None
    created_at: datetime


class AssessorSuggestionItem(BaseModel):
    assessor_id: int
    assessor_name: str
    trade_specialisations: list[str]
    region: str | None = None
    location_match: bool
    open_assignments_count: int
    credential_summary: str
    reasons: list[str]


class ExcludedAssessorItem(BaseModel):
    assessor_id: int
    assessor_name: str
    reasons: list[str]


class AssessorSuggestionsResponse(BaseModel):
    assignment_id: int
    qualification_code: str
    qualification_title: str
    scheduled_at: datetime | None = None
    duration_minutes: int
    coarse_worker_location: str | None = None
    advisory_notice: str
    eligible: list[AssessorSuggestionItem]
    excluded: list[ExcludedAssessorItem]

