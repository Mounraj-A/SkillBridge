"""FastAPI routers for P20 Assessor Consistency Analysis & Quality Reviews."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.auth import CurrentUser, require_roles
from app.core.rate_limit import (
    enforce_quality_analyze_rate_limit,
    enforce_quality_evidence_url_rate_limit,
)
from app.core.responses import Envelope, success_response
from app.core.storage import ObjectStorage, get_object_storage
from app.db.session import get_db
from app.modules.quality.schemas import (
    AssessmentComparisonResponse,
    AssessorPersonalQualityResponse,
    AssessorReviewRead,
    AssessorReviewUpsertRequest,
    BlindedChecklistResponse,
    DisputeOpenRequest,
    DisputeRead,
    DisputeResolveRequest,
    DisputeWithdrawRequest,
    QualityAnalyticsResponse,
    QualityAnalyzeRequest,
    ReviewerAssignmentCreate,
    ReviewerAssignmentRead,
    ReviewerPlaybackUrlRead,
    ReviewerSummaryItem,
    ReviewerVerifiedEvidenceItem,
    SubmitReviewResponse,
)
from app.modules.quality.service import QualityService
from app.modules.workers.service import RequestContext

quality_router = APIRouter(prefix="/quality", tags=["Assessor Quality"])
assessor_quality_router = APIRouter(
    prefix="/assessor-quality", tags=["Assessor Consistency"]
)


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


# ----------------------------------------------------------------------
# Admin Quality Oversight, Analytics & Export Endpoints (ADMIN only)
# ----------------------------------------------------------------------


@quality_router.post(
    "/reviewer-assignments",
    response_model=Envelope[ReviewerAssignmentRead],
    status_code=status.HTTP_201_CREATED,
)
def create_reviewer_assignment(
    request: Request,
    payload: ReviewerAssignmentCreate,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    item = QualityService(db).create_reviewer_assignment(
        _ctx(request, current_user), payload
    )
    return success_response(item.model_dump())


@quality_router.get(
    "/reviewer-assignments",
    response_model=Envelope[list[ReviewerAssignmentRead]],
)
def list_reviewer_assignments_admin(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    assignment_id: Annotated[int | None, Query(ge=1)] = None,
    include_synthetic: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    items = QualityService(db).list_reviewer_assignments_admin(
        assignment_id=assignment_id,
        include_synthetic=include_synthetic,
    )
    return success_response([item.model_dump() for item in items])


@quality_router.post(
    "/analyze",
    response_model=Envelope[QualityAnalyticsResponse],
)
def analyze_assessor_consistency(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    _: Annotated[None, Depends(enforce_quality_analyze_rate_limit)],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[QualityAnalyzeRequest | None, Body()] = None,
) -> dict[str, Any]:
    req = payload or QualityAnalyzeRequest()
    res = QualityService(db).analyze_and_persist(
        _ctx(request, current_user),
        include_synthetic=req.include_synthetic,
    )
    return success_response(res.model_dump())


@quality_router.get(
    "/analytics",
    response_model=Envelope[QualityAnalyticsResponse],
)
def get_quality_analytics(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    condition: Annotated[str | None, Query()] = None,
    trade: Annotated[str | None, Query()] = None,
    qualification_code: Annotated[str | None, Query()] = None,
    date_from: Annotated[datetime | None, Query()] = None,
    date_to: Annotated[datetime | None, Query()] = None,
    criterion_code: Annotated[str | None, Query()] = None,
    include_synthetic: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    res = QualityService(db).get_admin_analytics(
        condition=condition,
        trade=trade,
        qualification_code=qualification_code,
        date_from=date_from,
        date_to=date_to,
        criterion_code=criterion_code,
        include_synthetic=include_synthetic,
    )
    return success_response(res.model_dump())


@quality_router.get("/export")
def export_quality_study_csv(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    include_synthetic: Annotated[bool, Query()] = False,
) -> Response:
    csv_text = QualityService(db).export_pseudonymous_csv(
        _ctx(request, current_user),
        include_synthetic=include_synthetic,
    )
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="assessor_consistency_study.csv"'
        },
    )


# ----------------------------------------------------------------------
# Reviewer & Assessor Consistency Endpoints
# ----------------------------------------------------------------------


@assessor_quality_router.get(
    "/me",
    response_model=Envelope[AssessorPersonalQualityResponse],
)
def get_my_quality_metrics(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = QualityService(db).get_personal_quality(_ctx(request, current_user))
    return success_response(res.model_dump())


@assessor_quality_router.get(
    "/reviews",
    response_model=Envelope[list[ReviewerSummaryItem]],
)
def list_my_reviewer_assignments(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = QualityService(db).list_my_reviewer_assignments(_ctx(request, current_user))
    return success_response([item.model_dump() for item in items])


@assessor_quality_router.get(
    "/reviews/{ra_id}/checklist",
    response_model=Envelope[BlindedChecklistResponse],
)
def get_reviewer_checklist(
    request: Request,
    ra_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = QualityService(db).get_reviewer_checklist(_ctx(request, current_user), ra_id)
    return success_response(res.model_dump())


@assessor_quality_router.get(
    "/reviews/{ra_id}/evidence",
    response_model=Envelope[list[ReviewerVerifiedEvidenceItem]],
)
def list_reviewer_verified_evidence(
    request: Request,
    ra_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = QualityService(db).list_reviewer_verified_evidence(
        _ctx(request, current_user), ra_id
    )
    return success_response([item.model_dump() for item in items])


@assessor_quality_router.get(
    "/reviews/{ra_id}/evidence/{evidence_id}/url",
    response_model=Envelope[ReviewerPlaybackUrlRead],
)
def get_reviewer_evidence_playback_url(
    request: Request,
    ra_id: int,
    evidence_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    _: Annotated[None, Depends(enforce_quality_evidence_url_rate_limit)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
    variant: Annotated[str, Query()] = "playback",
) -> dict[str, Any]:
    res = QualityService(db, storage=storage).get_reviewer_evidence_playback_url(
        _ctx(request, current_user), ra_id, evidence_id, variant=variant
    )
    return success_response(res.model_dump())


@assessor_quality_router.put(
    "/reviews/{ra_id}/criteria/{criterion_id}",
    response_model=Envelope[AssessorReviewRead],
)
def upsert_reviewer_criterion(
    request: Request,
    ra_id: int,
    criterion_id: int,
    payload: AssessorReviewUpsertRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = QualityService(db).upsert_reviewer_criterion(
        _ctx(request, current_user), ra_id, criterion_id, payload
    )
    return success_response(res.model_dump())


@assessor_quality_router.post(
    "/reviews/{ra_id}/submit",
    response_model=Envelope[SubmitReviewResponse],
)
def submit_reviewer_assignment(
    request: Request,
    ra_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = QualityService(db).submit_reviewer_assignment(
        _ctx(request, current_user), ra_id
    )
    return success_response(res.model_dump())


@assessor_quality_router.get(
    "/assignments/{assignment_id}/comparison",
    response_model=Envelope[AssessmentComparisonResponse],
)
def get_assessment_comparison(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = QualityService(db).get_comparison(_ctx(request, current_user), assignment_id)
    return success_response(res.model_dump())


@assessor_quality_router.post(
    "/disputes",
    response_model=Envelope[DisputeRead],
    status_code=status.HTTP_201_CREATED,
)
def open_quality_dispute(
    request: Request,
    payload: DisputeOpenRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = QualityService(db).open_dispute(_ctx(request, current_user), payload)
    return success_response(res.model_dump())


@assessor_quality_router.post(
    "/disputes/{dispute_id}/resolve",
    response_model=Envelope[DisputeRead],
)
def resolve_quality_dispute(
    request: Request,
    dispute_id: int,
    payload: DisputeResolveRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = QualityService(db).resolve_dispute(
        _ctx(request, current_user), dispute_id, payload
    )
    return success_response(res.model_dump())


@assessor_quality_router.post(
    "/disputes/{dispute_id}/withdraw",
    response_model=Envelope[DisputeRead],
)
def withdraw_quality_dispute(
    request: Request,
    dispute_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[DisputeWithdrawRequest | None, Body()] = None,
) -> dict[str, Any]:
    res = QualityService(db).withdraw_dispute(
        _ctx(request, current_user), dispute_id, payload or DisputeWithdrawRequest()
    )
    return success_response(res.model_dump())
