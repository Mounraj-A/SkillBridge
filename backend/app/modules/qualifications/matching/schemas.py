from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

MatchBand = Literal["STRONG", "PARTIAL", "WEAK"]
ChoiceStatus = Literal[
    "CHOSEN",
    "REVIEW_REQUESTED",
    # Set by P11 assessor-review endpoints; not reachable yet in P9.
    "CONFIRMED_BY_ASSESSOR",
    "REJECTED_BY_ASSESSOR",
]


class MatchedNOSItem(BaseModel):
    nos_id: int
    nos_code: str
    nos_title: str
    matched_skill_id: int | None = None
    matched_skill_name: str
    matched_criterion_code: str
    strength: float


class UnmatchedNOSItem(BaseModel):
    nos_id: int
    nos_code: str
    nos_title: str
    best_strength: float


class QualificationMatchItem(BaseModel):
    id: int
    run_id: str
    qualification_id: int
    qualification_version_id: int
    qualification_code: str
    qualification_title: str
    nsqf_level: int | None
    sector: str
    version: str
    is_illustrative: bool
    score: float
    band: MatchBand
    trade_hint_matched: bool = False
    matched_nos: list[MatchedNOSItem]
    unmatched_nos: list[UnmatchedNOSItem]
    input_skill_ids: list[int]
    model_name: str
    model_version: str
    engine_version: str
    explanation: str
    created_at: datetime


class QualificationMatchRunResponse(BaseModel):
    run_id: str | None = None
    reused_cached_run: bool = False
    no_strong_match: bool = False
    message: str
    disclaimer: str
    suggestions: list[QualificationMatchItem] = Field(default_factory=list)


class WorkerChoiceCreateRequest(BaseModel):
    qualification_version_id: int
    match_id: int | None = None
    note: str | None = Field(default=None, max_length=1000)


class WorkerReviewRequestBody(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class WorkerQualificationChoiceRead(BaseModel):
    id: int
    worker_id: int
    qualification_version_id: int
    qualification_id: int
    qualification_code: str
    qualification_title: str
    nsqf_level: int | None
    is_illustrative: bool
    version: str
    chosen_version_status: str
    chosen_version_is_active: bool
    match_id: int | None
    status: ChoiceStatus
    note: str | None
    assessor_review_note: str | None = None
    reviewed_at: datetime | None = None
    info_requested_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
