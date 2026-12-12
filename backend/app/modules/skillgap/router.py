from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy.orm import Session

from app.core.auth import CurrentUser, require_roles
from app.core.rate_limit import enforce_skill_gap_analyze_rate_limit
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.skillgap.schemas import (
    ApproveSkillGapRunRequest,
    AssessmentSkillGapsResponse,
    ReturnSkillGapRunRequest,
    SkillGapRunRead,
    WorkerSkillGapReportRead,
)
from app.modules.skillgap.service import SkillGapService
from app.modules.workers.service import RequestContext

skill_gaps_router = APIRouter(prefix="/skill-gaps", tags=["Skill Gaps"])
assessments_skill_gaps_router = APIRouter(prefix="/assessments", tags=["Skill Gaps"])
worker_skill_gaps_router = APIRouter(prefix="/workers", tags=["Workers"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


@skill_gaps_router.post(
    "/analyze/{assignment_id}",
    response_model=Envelope[SkillGapRunRead],
    dependencies=[Depends(enforce_skill_gap_analyze_rate_limit)],
)
def analyze_skill_gaps(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    """Run deterministic rule-based skill-gap analysis for an assignment (assessor only)."""
    run = SkillGapService(db).analyze_assignment(_ctx(request, current_user), assignment_id)
    return success_response(run.model_dump())


@skill_gaps_router.get(
    "/runs/{run_id}",
    response_model=Envelope[SkillGapRunRead],
)
def get_skill_gap_run(
    request: Request,
    run_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    """Fetch one persisted skill-gap run (assigned assessor or admin read-only)."""
    run = SkillGapService(db).get_run(_ctx(request, current_user), run_id)
    return success_response(run.model_dump())


@assessments_skill_gaps_router.get(
    "/{assignment_id}/skill-gaps",
    response_model=Envelope[AssessmentSkillGapsResponse],
)
def list_assessment_skill_gaps(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    """List latest skill-gap run and immutable run history for an assignment."""
    resp = SkillGapService(db).list_for_assignment(_ctx(request, current_user), assignment_id)
    return success_response(resp.model_dump())


@skill_gaps_router.post(
    "/runs/{run_id}/approve",
    response_model=Envelope[SkillGapRunRead],
)
def approve_skill_gap_run(
    request: Request,
    run_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[ApproveSkillGapRunRequest | None, Body()] = None,
) -> dict[str, Any]:
    """Approve a DRAFT skill-gap run and transition assignment to GAP_ANALYSIS_DONE."""
    req = payload or ApproveSkillGapRunRequest()
    run = SkillGapService(db).approve_run(_ctx(request, current_user), run_id, req)
    return success_response(run.model_dump())


@skill_gaps_router.post(
    "/runs/{run_id}/return",
    response_model=Envelope[SkillGapRunRead],
)
def return_skill_gap_run(
    request: Request,
    run_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[ReturnSkillGapRunRequest | None, Body()] = None,
) -> dict[str, Any]:
    """Return a DRAFT skill-gap run for additional evidence verification (stays UNDER_REVIEW)."""
    req = payload or ReturnSkillGapRunRequest()
    run = SkillGapService(db).return_run(_ctx(request, current_user), run_id, req)
    return success_response(run.model_dump())


@worker_skill_gaps_router.get(
    "/me/skill-gaps",
    response_model=Envelope[list[WorkerSkillGapReportRead]],
)
def get_worker_skill_gaps(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    """Return approved competency and skill-gap reports for the authenticated worker."""
    reports = SkillGapService(db).list_for_worker(_ctx(request, current_user))
    return success_response([item.model_dump() for item in reports])
