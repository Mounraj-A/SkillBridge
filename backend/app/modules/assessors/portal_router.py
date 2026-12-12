from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.auth import CurrentUser, require_roles
from app.core.rate_limit import (
    enforce_assessor_detail_rate_limit,
    enforce_doc_url_rate_limit,
)
from app.core.responses import Envelope, success_response
from app.core.storage import ObjectStorage, get_object_storage
from app.db.session import get_db
from app.modules.assessments.schemas import AssessmentAssignmentRead, AssessmentScheduleRequest
from app.modules.assessors.portal_schemas import (
    AssessorCandidateDetailRead,
    AssessorCandidatePage,
    AssessorDashboardRead,
    AssessorDocumentUrlRead,
    ConfirmQualificationRequest,
    FlagMismatchRequest,
    QualificationReviewActionResponse,
    RequestMoreInfoRequest,
)
from app.modules.assessors.portal_service import AssessorPortalService
from app.modules.assessors.schemas import AssessorAvailabilityRead
from app.modules.workers.service import RequestContext

assessor_portal_router = APIRouter(prefix="/assessor", tags=["Assessor Portal"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


@assessor_portal_router.get(
    "/dashboard",
    response_model=Envelope[AssessorDashboardRead],
)
def get_assessor_dashboard(
    request: Request,
    assessor_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AssessorPortalService(db).get_dashboard(_ctx(request, assessor_user))
    return success_response(res.model_dump())


@assessor_portal_router.get(
    "/candidates",
    response_model=Envelope[AssessorCandidatePage],
)
def list_assessor_candidates(
    request: Request,
    assessor_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
    q: Annotated[str | None, Query()] = None,
    trade: Annotated[str | None, Query()] = None,
    qualification: Annotated[str | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> dict[str, Any]:
    res = AssessorPortalService(db).list_candidates(
        _ctx(request, assessor_user),
        q=q,
        trade=trade,
        qualification=qualification,
        status_filter=status_filter,
        page=page,
        page_size=page_size,
    )
    return success_response(res.model_dump())


@assessor_portal_router.get(
    "/candidates/{assignment_id}",
    dependencies=[Depends(enforce_assessor_detail_rate_limit)],
    response_model=Envelope[AssessorCandidateDetailRead],
)
def get_assessor_candidate_detail(
    request: Request,
    assignment_id: int,
    assessor_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AssessorPortalService(db).get_candidate_detail(
        _ctx(request, assessor_user), assignment_id
    )
    return success_response(res.model_dump())


@assessor_portal_router.get(
    "/candidates/{assignment_id}/documents/{doc_id}/url",
    dependencies=[Depends(enforce_doc_url_rate_limit)],
    response_model=Envelope[AssessorDocumentUrlRead],
)
def get_candidate_document_signed_url(
    request: Request,
    assignment_id: int,
    doc_id: int,
    assessor_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
) -> dict[str, Any]:
    res = AssessorPortalService(db, storage=storage).get_document_signed_url(
        _ctx(request, assessor_user), assignment_id, doc_id
    )
    return success_response(res.model_dump())


@assessor_portal_router.post(
    "/candidates/{assignment_id}/confirm-qualification",
    response_model=Envelope[QualificationReviewActionResponse],
)
def confirm_candidate_qualification(
    request: Request,
    assignment_id: int,
    payload: ConfirmQualificationRequest,
    assessor_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AssessorPortalService(db).confirm_qualification(
        _ctx(request, assessor_user), assignment_id, payload
    )
    return success_response(res.model_dump())


@assessor_portal_router.post(
    "/candidates/{assignment_id}/flag-mismatch",
    response_model=Envelope[QualificationReviewActionResponse],
)
def flag_candidate_mismatch(
    request: Request,
    assignment_id: int,
    payload: FlagMismatchRequest,
    assessor_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AssessorPortalService(db).flag_mismatch(
        _ctx(request, assessor_user), assignment_id, payload
    )
    return success_response(res.model_dump())


@assessor_portal_router.post(
    "/candidates/{assignment_id}/request-more-info",
    response_model=Envelope[QualificationReviewActionResponse],
)
def request_candidate_more_info(
    request: Request,
    assignment_id: int,
    payload: RequestMoreInfoRequest,
    assessor_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AssessorPortalService(db).request_more_info(
        _ctx(request, assessor_user), assignment_id, payload
    )
    return success_response(res.model_dump())


@assessor_portal_router.put(
    "/candidates/{assignment_id}/schedule",
    response_model=Envelope[AssessmentAssignmentRead],
)
def reschedule_own_assessment(
    request: Request,
    assignment_id: int,
    payload: AssessmentScheduleRequest,
    assessor_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AssessorPortalService(db).schedule_own_assignment(
        _ctx(request, assessor_user), assignment_id, payload
    )
    return success_response(res.model_dump())


@assessor_portal_router.get(
    "/availability",
    response_model=Envelope[list[AssessorAvailabilityRead]],
)
def list_my_availability(
    request: Request,
    assessor_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    slots = AssessorPortalService(db).list_own_availability(_ctx(request, assessor_user))
    return success_response([s.model_dump() for s in slots])
