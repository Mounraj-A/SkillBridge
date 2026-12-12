from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.modules.qualifications.schemas import (
    EmbeddingStatus,
    ImportRowError,
    VersionStatus,
)


class TradePackImportResponse(BaseModel):
    """Response for dry-run or atomic import of a trade pack bundle (X-20)."""

    dry_run: bool
    valid: bool
    idempotent_replay: bool = False
    code: str | None = None
    version: str | None = None
    trade: str | None = None
    content_sha256: str | None = None
    trade_pack_id: int | None = None
    qualification_id: int | None = None
    qualification_version_id: int | None = None
    version_status: VersionStatus | None = None
    embedding_status: EmbeddingStatus | None = None
    taxonomy_id: int | None = None
    taxonomy_version: str | None = None
    summary: dict[str, Any] = Field(default_factory=dict)
    errors: list[ImportRowError] = Field(default_factory=list)


class TradePackRead(BaseModel):
    """Summary of an imported trade pack stored in the database."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    version: str
    title: str
    trade: str
    sector: str
    nsqf_level: int | None
    status: str
    qualification_version_id: int | None
    taxonomy_id: int | None
    taxonomy_version: str | None
    is_illustrative: bool
    source_filename: str | None
    content_sha256: str
    summary_json: dict[str, Any]
    imported_by: int
    created_at: datetime


class SkillTaxonomyRead(BaseModel):
    """Registered per-trade skill taxonomy metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    trade: str
    version: str
    is_illustrative: bool
    is_active: bool
    metadata_json: dict[str, Any]
    skill_count: int
    content_sha256: str
    created_at: datetime
