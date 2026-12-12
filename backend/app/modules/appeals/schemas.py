from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AppealSubjectType = Literal["REPORT_DECISION", "GAP_RESULT", "TRAINING_PLAN", "OTHER"]
OtherAppealCategory = Literal["access", "scheduling", "data", "other"]
AppealStatus = Literal["OPEN", "UNDER_REVIEW", "RESPONDED", "CLOSED", "WITHDRAWN"]


def _assert_plain_text(val: str, field_name: str) -> str:
    cleaned = val.strip()
    if "<" in cleaned or ">" in cleaned:
        raise ValueError(f"{field_name} must be plain text without HTML tags or angle brackets.")
    return cleaned


class AppealCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_id: int = Field(ge=1)
    subject_type: AppealSubjectType
    category: OtherAppealCategory | None = None
    subject_ref: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=10, max_length=1500)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, v: str) -> str:
        return _assert_plain_text(v, "reason")

    @field_validator("subject_ref")
    @classmethod
    def _clean_ref(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = _assert_plain_text(v, "subject_ref")
        return cleaned or None

    @model_validator(mode="after")
    def _validate_other_category(self) -> "AppealCreateRequest":
        if self.subject_type == "OTHER" and self.category is None:
            raise ValueError(
                "Category (access, scheduling, data, or other) is required for OTHER appeals."
            )
        if self.subject_type != "OTHER" and self.category is not None:
            raise ValueError("Category is only applicable when subject_type is OTHER.")
        return self


class AppealWithdrawRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)


class AppealStartReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("note")
    @classmethod
    def _clean_note(cls, v: str | None) -> str | None:
        return _assert_plain_text(v, "note") if v is not None else None


class AppealInternalNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(min_length=3, max_length=2000)
    expected_version: int = Field(ge=1)

    @field_validator("note")
    @classmethod
    def _clean_note(cls, v: str) -> str:
        return _assert_plain_text(v, "note")


class AppealRespondRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    response_text: str = Field(min_length=10, max_length=2000)
    internal_note: str | None = Field(default=None, max_length=2000)
    close_immediately: bool = False
    expected_version: int = Field(ge=1)

    @field_validator("response_text")
    @classmethod
    def _clean_resp(cls, v: str) -> str:
        return _assert_plain_text(v, "response_text")

    @field_validator("internal_note")
    @classmethod
    def _clean_int_note(cls, v: str | None) -> str | None:
        return _assert_plain_text(v, "internal_note") if v is not None else None


class AppealCloseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    internal_note: str | None = Field(default=None, max_length=1000)
    expected_version: int = Field(ge=1)

    @field_validator("internal_note")
    @classmethod
    def _clean_note(cls, v: str | None) -> str | None:
        return _assert_plain_text(v, "internal_note") if v is not None else None


class WorkerAppealRead(BaseModel):
    id: int
    assignment_id: int
    qualification_code: str
    qualification_title: str
    subject_type: AppealSubjectType
    category: OtherAppealCategory | None = None
    subject_ref: str | None = None
    reason: str
    status: AppealStatus
    response_text: str | None = None
    responded_at: datetime | None = None
    closed_at: datetime | None = None
    version: int
    created_at: datetime
    updated_at: datetime
    disclaimer: str


class AppealEventRead(BaseModel):
    id: int
    appeal_id: int
    from_status: str | None
    to_status: str
    actor_id: int
    role: str
    note: str | None = None
    at: datetime


class HandlerAppealRead(WorkerAppealRead):
    worker_id: int
    worker_display_name: str
    assigned_to: int | None = None
    internal_note: str | None = None
    responded_by: int | None = None
    category_routing_hint: str | None = None
    events: list[AppealEventRead] = Field(default_factory=list)
