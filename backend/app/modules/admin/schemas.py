from datetime import datetime
from typing import Literal

from pydantic import BaseModel

RoleLiteral = Literal["WORKER", "ASSESSOR", "ADMIN"]


class AdminUserRead(BaseModel):
    id: int
    name: str
    email: str | None
    mobile: str | None
    role: str
    status: str
    language: str
    otp_verified: bool
    mfa_enabled: bool
    created_at: datetime
    worker_profile_id: int | None = None
    assessor_profile_id: int | None = None
    qualification_choice_code: str | None = None
    qualification_choice_status: str | None = None


class AdminRoleUpdateRequest(BaseModel):
    role: RoleLiteral


class AdminDashboardKPIs(BaseModel):
    total_workers: int
    total_assessors: int
    active_assessors: int
    total_qualifications: int
    active_qualifications: int
    total_assignments: int
    assignments_by_status: dict[str, int]
    suppression_threshold: int = 5
    evidence_verified_count: int | None = None
    evidence_verified_suppressed: bool = False
    reports_final_count: int | None = None
    reports_final_suppressed: bool = False
    open_appeals_count: int | None = None
    open_appeals_suppressed: bool = False
    pending_corrections_count: int | None = None
    completed_enrolments_count: int | None = None
    completed_enrolments_suppressed: bool = False
