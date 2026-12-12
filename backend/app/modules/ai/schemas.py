from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ExtractSkillsRequest(BaseModel):
    """Input payload for POST /api/v1/ai/extract-skills."""

    text: str = Field(min_length=1, max_length=10000)
    language: Literal["en", "ta"] | None = None
    input_reference: str | None = Field(default=None, max_length=255)
    trade: str | None = Field(default=None, max_length=128)


class ExtractedSkillItem(BaseModel):
    """Single extracted skill returned in API response."""

    name: str
    confidence: float
    source_span: str


class ExtractSkillsResponse(BaseModel):
    """Advisory AI skill extraction result."""

    extraction_id: int
    detected_language: str
    model_name: str
    model_version: str
    used_fallback: bool
    input_reference: str
    skills: list[ExtractedSkillItem]
    created_at: datetime
    resolved_trade: str = "tailoring"
    taxonomy_version: str = "2026.01-illustrative"
    taxonomy_fallback_used: bool = False


class TranscribeEnqueueResponse(BaseModel):
    """Response when an audio transcription job is queued."""

    task_id: str
    status: str


class AITaskRead(BaseModel):
    """Status and result of an async AI task."""

    model_config = ConfigDict(from_attributes=True)

    task_id: str
    task_type: str
    status: str
    language_hint: str | None
    result: dict[str, Any] | None
    error_message: str | None
    model_name: str | None
    model_version: str | None
    created_at: datetime
    updated_at: datetime
