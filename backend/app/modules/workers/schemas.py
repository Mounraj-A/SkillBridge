from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ExperienceStatus = Literal["DRAFT", "SUBMITTED"]
SkillSource = Literal["AI", "MANUAL"]
SkillStatus = Literal["DECLARED", "CONFIRMED", "REMOVED"]
ConsentType = Literal["DATA", "MEDIA", "GPS", "AI", "RESEARCH"]
DocumentType = Literal["CERTIFICATE", "EMPLOYER_LETTER", "WORK_SAMPLE", "ID_DOC", "OTHER"]


class WorkerProfileUpdate(BaseModel):
    """Payload to update the current worker's profile."""

    trade: str | None = Field(default=None, max_length=128)
    years_experience: float | None = Field(default=None, ge=0, le=80)
    location: str | None = Field(default=None, max_length=255)
    dob: date | None = None
    gender: str | None = Field(default=None, max_length=32)
    preferred_language: str | None = Field(default=None, min_length=2, max_length=16)


class WorkerProfileRead(BaseModel):
    """Worker profile representation including computed completion percentage."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    trade: str | None
    years_experience: float | None
    location: str | None
    dob: date | None
    gender: str | None
    preferred_language: str
    completion_percentage: int
    missing_items: list[str]
    created_at: datetime
    updated_at: datetime


class WorkExperienceCreate(BaseModel):
    """Create a work experience entry (original_description is stored untouched)."""

    trade: str | None = Field(default=None, max_length=128)
    role_title: str | None = Field(default=None, max_length=255)
    employer_name: str | None = Field(default=None, max_length=255)
    years_experience: float | None = Field(default=None, ge=0, le=80)
    daily_activities: str | None = None
    original_description: str = Field(min_length=1)
    status: ExperienceStatus = "DRAFT"


class WorkExperienceUpdate(BaseModel):
    """Update structured fields or status of an experience; original_description stays fixed."""

    trade: str | None = Field(default=None, max_length=128)
    role_title: str | None = Field(default=None, max_length=255)
    employer_name: str | None = Field(default=None, max_length=255)
    years_experience: float | None = Field(default=None, ge=0, le=80)
    daily_activities: str | None = None
    status: ExperienceStatus | None = None


class WorkExperienceRead(BaseModel):
    """Serialized work experience record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    worker_id: int
    trade: str | None
    role_title: str | None
    employer_name: str | None
    years_experience: float | None
    daily_activities: str | None
    original_description: str
    status: ExperienceStatus
    created_at: datetime
    updated_at: datetime


class WorkerDocumentRead(BaseModel):
    """Metadata for a worker's uploaded document."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    worker_id: int
    doc_type: str
    original_filename: str
    storage_key: str
    mime_type: str
    size_bytes: int
    sha256: str
    created_at: datetime


class WorkerSkillItem(BaseModel):
    """Single declared/confirmed/removed skill entry submitted by a worker."""

    id: int | None = None
    skill_name: str = Field(min_length=1, max_length=255)
    source: SkillSource = "MANUAL"
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    status: SkillStatus = "DECLARED"


class WorkerSkillsPutRequest(BaseModel):
    """Batch upsert/update of worker declared skills."""

    skills: list[WorkerSkillItem] = Field(min_length=1)


class WorkerSkillRead(BaseModel):
    """Serialized worker skill record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    worker_id: int
    skill_name: str
    source: SkillSource
    confidence: float | None
    status: SkillStatus
    created_at: datetime
    updated_at: datetime


class ConsentCreate(BaseModel):
    """Grant or revoke a specific consent version."""

    consent_type: ConsentType
    version: str = Field(min_length=1, max_length=32)
    granted: bool


class ConsentRead(BaseModel):
    """Consent event record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    consent_type: ConsentType
    version: str
    granted: bool
    ip: str | None
    device: str | None
    created_at: datetime


class ConsentsOverview(BaseModel):
    """Latest status per consent type plus full consent ledger history."""

    current: dict[ConsentType, ConsentRead]
    history: list[ConsentRead]


class DeletionRequestCreate(BaseModel):
    """Optional reason when requesting personal data erasure."""

    reason: str | None = Field(default=None, max_length=1000)


class DeletionRequestRead(BaseModel):
    """Serialized deletion request record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    worker_id: int
    user_id: int
    reason: str | None
    status: str
    requested_at: datetime
    resolved_at: datetime | None


class WorkerDataExport(BaseModel):
    """Complete JSON export of a worker's personal records (W-25)."""

    exported_at: datetime
    profile: WorkerProfileRead
    experiences: list[WorkExperienceRead]
    skills: list[WorkerSkillRead]
    documents: list[WorkerDocumentRead]
    consents: list[ConsentRead]
    deletion_requests: list[DeletionRequestRead]
