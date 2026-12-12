import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_SHA256_RE = re.compile(r"^[a-fA-F0-9]{64}$")


class GeoInput(BaseModel):
    """Optional GPS capture coordinates submitted by the client."""

    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
    accuracy_m: float | None = Field(default=None, ge=0.0)


class EvidenceUploadInitRequest(BaseModel):
    """Payload to initialize a resumable chunked evidence upload session."""

    assignment_id: int = Field(gt=0)
    criterion_id: int = Field(gt=0)
    task_id: int | None = Field(default=None, gt=0)
    type: Literal["VIDEO", "PHOTO", "AUDIO", "DOC"]
    filename: str = Field(min_length=1, max_length=255)
    mime: str = Field(min_length=3, max_length=128)
    size_bytes: int = Field(gt=0)
    sha256: str
    chunk_size: int = Field(gt=0)
    total_parts: int | None = Field(default=None, ge=1)
    device_id: str = Field(min_length=1, max_length=128)
    captured_at: datetime
    duration_sec: int | None = Field(default=None, ge=0)
    geo: GeoInput | None = None

    @field_validator("sha256")
    @classmethod
    def _validate_sha256(cls, v: str) -> str:
        clean = v.strip().lower()
        if not _SHA256_RE.match(clean):
            raise ValueError("sha256 must be a 64-character hexadecimal string.")
        return clean

    @field_validator("device_id", "filename", "mime")
    @classmethod
    def _strip_required(cls, v: str) -> str:
        clean = v.strip()
        if not clean:
            raise ValueError("Value cannot be blank.")
        return clean


class EvidenceReplaceRequest(BaseModel):
    """Payload to upload a new version superseding an existing evidence item."""

    type: Literal["VIDEO", "PHOTO", "AUDIO", "DOC"] | None = None
    filename: str = Field(min_length=1, max_length=255)
    mime: str = Field(min_length=3, max_length=128)
    size_bytes: int = Field(gt=0)
    sha256: str
    chunk_size: int = Field(gt=0)
    total_parts: int | None = Field(default=None, ge=1)
    device_id: str = Field(min_length=1, max_length=128)
    captured_at: datetime
    duration_sec: int | None = Field(default=None, ge=0)
    geo: GeoInput | None = None

    @field_validator("sha256")
    @classmethod
    def _validate_sha256(cls, v: str) -> str:
        clean = v.strip().lower()
        if not _SHA256_RE.match(clean):
            raise ValueError("sha256 must be a 64-character hexadecimal string.")
        return clean

    @field_validator("device_id", "filename", "mime")
    @classmethod
    def _strip_required(cls, v: str) -> str:
        clean = v.strip()
        if not clean:
            raise ValueError("Value cannot be blank.")
        return clean


class EvidenceRead(BaseModel):
    """
    Public evidence metadata returned to assigned assessors and admins.

    Intentionally excludes cross-worker duplicate references and fraud flags so
    other workers' identities are never exposed and responses remain identical
    regardless of cross-worker duplicate checks.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    assignment_id: int
    worker_id: int
    task_id: int
    criterion_id: int
    type: str
    original_filename: str
    sha256: str
    size_bytes: int
    duration_sec: int | None
    mime: str
    captured_at: datetime
    captured_by: int
    device_id: str
    geo: dict[str, object] | None
    status: str
    version: int
    supersedes_id: int | None
    failure_reason: str | None
    probe: dict[str, Any] | None = None
    quality_flags: list[str] | None = None
    processing_log: list[dict[str, Any]] | None = None
    processing_attempts: int = 0
    processing_error: str | None = None
    processed_at: datetime | None = None
    scan_status: str | None = None
    has_playback: bool = False
    thumbnail_count: int = 0
    is_superseded: bool = False
    created_at: datetime


class UploadSessionRead(BaseModel):
    """Resumable upload session progress snapshot."""

    session_id: uuid.UUID
    evidence_id: int
    status: str
    chunk_size: int
    total_parts: int
    received_parts: list[int]
    missing_parts: list[int]
    expires_at: datetime


class UploadInitResponse(BaseModel):
    """Response returned on upload initialization or replacement initialization."""

    session: UploadSessionRead
    evidence: EvidenceRead
    geo_ignored_no_gps_consent: bool = False
    warnings: list[str] = Field(default_factory=list)


class PartUploadResponse(BaseModel):
    """Acknowledgement for a single uploaded chunk/part."""

    session_id: uuid.UUID
    part_number: int
    size_bytes: int
    sha256: str
    received_parts: list[int]
    missing_parts: list[int]


class UploadCompleteResponse(BaseModel):
    """Response returned once assembled evidence passes SHA-256 and magic validation."""

    session: UploadSessionRead
    evidence: EvidenceRead


class EvidenceStreamUrlResponse(BaseModel):
    """Short-lived signed URL response for viewing/streaming evidence."""

    evidence_id: int
    url: str
    expires_in_seconds: int
    mime: str
    disposition: str


class EvidenceAccessLogRead(BaseModel):
    """Admin-only view access log row."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    evidence_id: int
    actor_id: int
    action: str
    ip: str | None
    device: str | None
    accessed_at: datetime


class CriterionEvidenceCompleteness(BaseModel):
    """Per-criterion evidence summary for an assessment assignment."""

    criterion_id: int
    criterion_code: str
    criterion_description: str
    nos_code: str
    mandatory: bool
    evidence_count: int
    verified_count: int = 0
    uploading_count: int
    has_evidence: bool
    has_verified_evidence: bool = False
    status_counts: dict[str, int]


class EvidenceCompletenessResponse(BaseModel):
    """Overall evidence completeness breakdown across a pinned qualification version."""

    assignment_id: int
    qualification_version_id: int
    media_consent_granted: bool = False
    gps_consent_granted: bool = False
    criteria_with_evidence: int
    criteria_with_verified_evidence: int = 0
    total_criteria: int
    completeness_ratio: float
    verified_completeness_ratio: float = 0.0
    criteria: list[CriterionEvidenceCompleteness]


class ProcessingFailureRead(BaseModel):
    """Admin view of technical evidence processing failures eligible for retry."""

    evidence_id: int
    assignment_id: int
    worker_id: int
    type: str
    status: str
    scan_status: str | None
    processing_attempts: int
    processing_error: str | None
    processing_started_at: datetime | None
    created_at: datetime


class ReprocessResponse(BaseModel):
    """Response returned when admin queues reprocessing for a PROCESSING_FAILED item."""

    evidence: EvidenceRead
    queued: bool


class SSETicketResponse(BaseModel):
    """Short-lived single-use SSE stream ticket (replaces JWT in query strings)."""

    ticket: str
    expires_in_seconds: int


def _normalize_plain_text(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.replace("\r\n", "\n").strip()
    return normalized if normalized else None


class EvidenceVerifyRequest(BaseModel):
    """Assessor verification decision payload (plain-text comment)."""

    decision: Literal["VERIFIED", "REJECTED", "ADDITIONAL_EVIDENCE_REQUIRED"]
    comment: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _validate_comment_rules(self) -> "EvidenceVerifyRequest":
        self.comment = _normalize_plain_text(self.comment)
        if (
            self.decision in ("REJECTED", "ADDITIONAL_EVIDENCE_REQUIRED")
            and not self.comment
        ):
            raise ValueError(
                f"A plain-text comment is required for decision '{self.decision}'."
            )
        return self


class EvidenceVerificationRead(BaseModel):
    """Recorded evidence verification decision (append-only)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    evidence_id: int
    verifier_id: int
    verifier_name: str | None = None
    decision: str
    comment: str | None
    decided_after_submission: bool = False
    created_at: datetime


class EvidenceVerifyResponse(BaseModel):
    """Result returned when verifying evidence (supports safe idempotent replay)."""

    evidence: EvidenceRead
    verification: EvidenceVerificationRead
    replayed: bool = False


class EvidenceSegmentCreateRequest(BaseModel):
    """Create a timestamped criterion tag on VIDEO/AUDIO evidence."""

    criterion_id: int = Field(gt=0)
    start_sec: int = Field(ge=0)
    end_sec: int = Field(gt=0)
    label: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def _validate_range_and_label(self) -> "EvidenceSegmentCreateRequest":
        if self.end_sec <= self.start_sec:
            raise ValueError("end_sec must be strictly greater than start_sec.")
        self.label = _normalize_plain_text(self.label)
        return self


class EvidenceSegmentRead(BaseModel):
    """Timestamped segment attached to video/audio evidence."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    evidence_id: int
    criterion_id: int
    criterion_code: str | None = None
    criterion_description: str | None = None
    is_primary_criterion: bool = False
    start_sec: int
    end_sec: int
    label: str | None
    range_unverified: bool = False
    created_by: int
    created_by_name: str | None = None
    created_at: datetime
    deleted_at: datetime | None = None
    deleted_by: int | None = None


class EvidenceCommentCreateRequest(BaseModel):
    """Create a plain-text assessor comment optionally anchored to a timestamp."""

    at_sec: int | None = Field(default=None, ge=0)
    body: str = Field(min_length=1, max_length=1000)

    @field_validator("body")
    @classmethod
    def _validate_body(cls, value: str) -> str:
        clean = _normalize_plain_text(value)
        if not clean:
            raise ValueError("Comment body must not be blank.")
        return clean


class EvidenceCommentRead(BaseModel):
    """Plain-text assessor comment attached to an evidence item."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    evidence_id: int
    author_id: int
    author_name: str | None = None
    at_sec: int | None
    body: str
    created_at: datetime


class EvidenceIntegrityFlagRead(BaseModel):
    """Advisory integrity signal attached to evidence (assessor, assigned reviewer, admin only)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    evidence_id: int
    assignment_id: int
    flag_type: str
    severity: Literal["ADVISORY"] = "ADVISORY"
    headline: str = "Worth a second look"
    explanation: str
    innocent_causes_note: str = (
        "Shared devices at assessment camps, device clock skew, or offline sync "
        "delays can cause these signals legitimately."
    )
    thresholds_json: dict[str, Any] = Field(default_factory=dict)
    details_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class EvidenceHistoryResponse(BaseModel):
    """Verification, segment, comment, and integrity-signal history for an evidence item."""

    evidence: EvidenceRead
    possible_duplicate: bool = False
    verifications: list[EvidenceVerificationRead] = Field(default_factory=list)
    segments: list[EvidenceSegmentRead] = Field(default_factory=list)
    comments: list[EvidenceCommentRead] = Field(default_factory=list)
    integrity_flags: list[EvidenceIntegrityFlagRead] = Field(default_factory=list)


class AdminEvidenceListItem(BaseModel):
    """Admin overview row for evidence management (omits storage keys & other worker names)."""

    evidence: EvidenceRead
    worker_name: str
    assessor_id: int | None = None
    assessor_name: str | None = None
    assignment_status: str
    qualification_code: str
    criterion_code: str
    possible_duplicate: bool = False
    latest_verification: EvidenceVerificationRead | None = None


class AdminEvidenceListResponse(BaseModel):
    """Paginated admin evidence overview response."""

    items: list[AdminEvidenceListItem]
    total: int
    limit: int
    offset: int


class AdminRejectedMissingItem(BaseModel):
    """Criterion needing evidence action (missing usable or rejected/additional required)."""

    assignment_id: int
    assignment_status: str
    worker_id: int
    worker_name: str
    assessor_name: str | None = None
    qualification_code: str
    criterion_id: int
    criterion_code: str
    criterion_description: str
    mandatory: bool
    safety_critical: bool
    missing_usable_evidence: bool
    rejected_count: int
    additional_evidence_required_count: int
    latest_rejection_comment: str | None = None


class AdminRejectedMissingResponse(BaseModel):
    """Paginated admin view of criteria missing usable or rejected evidence."""

    items: list[AdminRejectedMissingItem]
    total: int
    limit: int
    offset: int


class EvidenceRetentionSettingRead(BaseModel):
    """Configured retention period for an evidence media category."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    evidence_type: Literal["VIDEO", "PHOTO", "AUDIO", "DOC"]
    retention_days: int
    notes: str | None = None
    updated_by: int | None = None
    updated_at: datetime


class EvidenceRetentionUpdateItem(BaseModel):
    """Single evidence-type retention update entry."""

    evidence_type: Literal["VIDEO", "PHOTO", "AUDIO", "DOC"]
    retention_days: int = Field(ge=30, le=3650)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, value: str | None) -> str | None:
        return _normalize_plain_text(value)


class EvidenceRetentionUpdateRequest(BaseModel):
    """Batch update of retention policy settings requiring a documented audit reason."""

    items: list[EvidenceRetentionUpdateItem] = Field(min_length=1, max_length=4)
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        clean = _normalize_plain_text(value)
        if not clean or len(clean) < 3:
            raise ValueError("An audit reason of at least 3 characters is required.")
        return clean


class AdminIntegrityFlagAggregateItem(BaseModel):
    """Single row in admin read-only integrity aggregate summary."""

    flag_type: str
    label: str
    count: int | None
    suppressed: bool
    suppression_reason: str | None = None
    suppression_display: str | None = None


class AdminIntegrityFlagsAnalyticsResponse(BaseModel):
    """Suppressed aggregate integrity-signal counts across non-synthetic evidence."""

    small_cell_threshold: int
    innocent_causes_note: str
    total_flags: int | None
    total_suppressed: bool
    items: list[AdminIntegrityFlagAggregateItem]
