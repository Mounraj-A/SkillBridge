from datetime import datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ChannelName = Literal["IN_APP", "EMAIL", "SMS", "WHATSAPP", "PUSH"]
ExternalChannelName = Literal["EMAIL", "SMS", "WHATSAPP", "PUSH"]
ContactType = Literal["EMAIL", "MOBILE"]


class NotificationItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    notification_type: str
    title: str
    body: str
    entity_type: str
    entity_id: str
    deep_link: str | None = None
    mandatory: bool = False
    read_at: datetime | None = None
    created_at: datetime


class NotificationListResponse(BaseModel):
    items: list[NotificationItemRead]
    total: int
    unread_count: int
    page: int
    page_size: int


class ChannelPreferenceItemRead(BaseModel):
    channel: ExternalChannelName
    opted_in: bool
    opted_in_at: datetime | None = None
    version: int
    contact_verified: bool
    masked_contact: str | None = None
    last_failed_code: str | None = None
    last_failed_at: datetime | None = None


class NotificationPreferencesRead(BaseModel):
    email_masked: str | None = None
    mobile_masked: str | None = None
    email_verified_at: datetime | None = None
    mobile_verified_at: datetime | None = None
    channels: list[ChannelPreferenceItemRead]
    quiet_start: str
    quiet_end: str
    timezone: str
    muted_event_types: list[str]
    mandatory_event_types: list[str]
    urgent_event_types: list[str]
    available_event_types: list[str]


class ChannelOptInUpdateItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: ExternalChannelName
    opted_in: bool


class UpdateNotificationPreferencesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channels: list[ChannelOptInUpdateItem] | None = None
    quiet_start: time | None = None
    quiet_end: time | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    muted_event_types: list[str] | None = None


class ContactSendCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_type: ContactType
    contact_value: str = Field(min_length=3, max_length=255)

    @field_validator("contact_value")
    @classmethod
    def _clean_contact(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned or "<" in cleaned or ">" in cleaned:
            raise ValueError("Invalid contact value")
        return cleaned


class ContactConfirmCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_type: ContactType
    code: str = Field(min_length=4, max_length=12)


class ContactVerificationStatusResponse(BaseModel):
    contact_type: ContactType
    masked_target: str
    expires_in_minutes: int
    verified_at: datetime | None = None


class NotificationTemplateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_type: str
    channel: ChannelName
    language: Literal["en", "ta"]
    subject: str | None = None
    body: str
    active: bool
    needs_native_review: bool
    version: int
    updated_by: int | None = None
    updated_at: datetime
    warnings: list[str] = Field(default_factory=list)


class UpsertTemplateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str | None = Field(default=None, max_length=255)
    body: str = Field(min_length=1, max_length=2000)
    needs_native_review: bool = False


class TemplatePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: ChannelName
    language: Literal["en", "ta"]
    subject: str | None = None
    body: str = Field(min_length=1, max_length=2000)
    sample_link: str = "/worker/reports"
    sample_date: str = "2026-12-10"
    sample_time: str = "10:30 IST"


class TemplatePreviewResponse(BaseModel):
    subject: str | None = None
    body: str
    warnings: list[str] = Field(default_factory=list)


class AdminDeliveryRowRead(BaseModel):
    id: int
    notification_id: int
    channel: ChannelName
    status: str
    attempts: int
    last_error_code: str | None = None
    suppressed_reason: str | None = None
    requested_language: str | None = None
    rendered_language: str | None = None
    fallback_used: bool
    masked_target: str | None = None
    queued_at: datetime
    sent_at: datetime | None = None
    next_attempt_at: datetime | None = None


class AdminDeliveriesListResponse(BaseModel):
    items: list[AdminDeliveryRowRead]
    total: int
    counts_by_status: dict[str, int]
    counts_by_channel: dict[str, int]
