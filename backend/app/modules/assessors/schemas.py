from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CredentialStatus = Literal["PENDING", "VERIFIED", "REJECTED", "EXPIRED"]


class AssessorCreateRequest(BaseModel):
    """Create an assessor profile for an existing ASSESSOR-role user."""

    user_id: int
    trade_specialisations: list[str] = Field(min_length=1)
    region: str | None = Field(default=None, max_length=128)
    active: bool = True


class AssessorUpdateRequest(BaseModel):
    trade_specialisations: list[str] | None = Field(default=None, min_length=1)
    region: str | None = Field(default=None, max_length=128)
    active: bool | None = None


class CredentialCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    credential_type: str = Field(min_length=2, max_length=128)
    issuer: str = Field(min_length=2, max_length=255)
    valid_from: datetime
    valid_until: datetime


class CredentialVerifyRequest(BaseModel):
    status: Literal["VERIFIED", "REJECTED"] = "VERIFIED"


class AvailabilityCreateRequest(BaseModel):
    start_at: datetime
    end_at: datetime
    notes: str | None = Field(default=None, max_length=500)


class AssessorCredentialRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    assessor_id: int
    name: str
    credential_type: str
    issuer: str
    valid_from: datetime
    valid_until: datetime
    status: CredentialStatus
    verified_by: int | None
    verified_at: datetime | None
    created_at: datetime


class AssessorAvailabilityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    assessor_id: int
    start_at: datetime
    end_at: datetime
    notes: str | None
    created_at: datetime


class AssessorProfileRead(BaseModel):
    id: int
    user_id: int
    user_name: str
    user_email: str | None
    user_mobile: str | None
    user_status: str
    trade_specialisations: list[str]
    region: str | None
    active: bool
    created_at: datetime
    updated_at: datetime
    credentials: list[AssessorCredentialRead] = Field(default_factory=list)
    availability_slots: list[AssessorAvailabilityRead] = Field(default_factory=list)
