from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.rate_limit import (
    enforce_report_download_rate_limit,
    enforce_report_generate_rate_limit,
    enforce_verify_rate_limit,
)
from app.core.rbac import CurrentUser, get_current_user, require_roles
from app.core.responses import Envelope, success_response
from app.core.storage import ObjectStorage, get_object_storage
from app.db.session import get_db
from app.modules.reports.schemas import (
    AdminReportRowRead,
    AdminReviewerUserRead,
    AssessmentReportDetailRead,
    AssessmentReportsWorkspaceRead,
    AssignReviewerRequest,
    AwardingReviewerAssignmentRead,
    PublicVerifyReportRead,
    ReportDecisionRequest,
    ReportDownloadUrlRead,
    ReportSubmitRequest,
    ReviewerQueueItemRead,
    TokenRevokeResponse,
    WorkerReportItemRead,
)
from app.modules.reports.service import ReportService
from app.modules.workers.service import RequestContext

reports_router = APIRouter(prefix="/reports", tags=["Reports"])
worker_reports_router = APIRouter(prefix="/workers", tags=["Workers"])
verify_router = APIRouter(prefix="/verify", tags=["Public Verification"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


def _service(
    db: Session,
    storage: ObjectStorage | None = None,
) -> ReportService:
    return ReportService(db, storage=storage)


# ------------------------------------------------------------------
# Assessor / Shared Workspace & Lifecycle Endpoints
# ------------------------------------------------------------------


@reports_router.post(
    "/assessments/{assignment_id}/generate",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[AssessmentReportDetailRead],
    dependencies=[Depends(enforce_report_generate_rate_limit)],
)
def generate_assessment_report(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
) -> dict[str, Any]:
    detail = _service(db, storage).generate_report(
        _ctx(request, current_user), assignment_id
    )
    return success_response(detail.model_dump())


@reports_router.get(
    "/assessments/{assignment_id}",
    response_model=Envelope[AssessmentReportsWorkspaceRead],
)
def get_assessment_reports_workspace(
    request: Request,
    assignment_id: int,
    current_user: Annotated[
        CurrentUser,
        Depends(require_roles("ASSESSOR", "AWARDING_REVIEWER", "ADMIN")),
    ],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    ws = _service(db).get_assessment_workspace(
        _ctx(request, current_user), assignment_id
    )
    return success_response(ws.model_dump())


@reports_router.post(
    "/{report_id}/retry-pdf",
    response_model=Envelope[AssessmentReportDetailRead],
    dependencies=[Depends(enforce_report_generate_rate_limit)],
)
def retry_report_pdf(
    request: Request,
    report_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
) -> dict[str, Any]:
    detail = _service(db, storage).retry_pdf(_ctx(request, current_user), report_id)
    return success_response(detail.model_dump())


@reports_router.post(
    "/{report_id}/submit",
    response_model=Envelope[AssessmentReportDetailRead],
)
def submit_report(
    request: Request,
    report_id: int,
    payload: ReportSubmitRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    detail = _service(db).submit_report(
        _ctx(request, current_user), report_id, payload
    )
    return success_response(detail.model_dump())


@reports_router.post(
    "/{report_id}/withdraw",
    response_model=Envelope[AssessmentReportDetailRead],
)
def withdraw_report(
    request: Request,
    report_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    detail = _service(db).withdraw_report(_ctx(request, current_user), report_id)
    return success_response(detail.model_dump())


# ------------------------------------------------------------------
# Reviewer Queue & Final Official Decision
# ------------------------------------------------------------------


@reports_router.get(
    "/reviewer/queue",
    response_model=Envelope[list[ReviewerQueueItemRead]],
)
def get_reviewer_queue(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("AWARDING_REVIEWER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = _service(db).list_reviewer_queue(_ctx(request, current_user))
    return success_response([item.model_dump() for item in items])


@reports_router.post(
    "/{report_id}/decision",
    response_model=Envelope[AssessmentReportDetailRead],
)
def record_report_decision(
    request: Request,
    report_id: int,
    payload: ReportDecisionRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("AWARDING_REVIEWER"))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
) -> dict[str, Any]:
    detail = _service(db, storage).record_decision(
        _ctx(request, current_user), report_id, payload
    )
    return success_response(detail.model_dump())


# ------------------------------------------------------------------
# Admin Oversight, Reviewer Pool Assignment & Token Revocation
# (Placed BEFORE /{report_id} path param routes cleanly)
# ------------------------------------------------------------------


@reports_router.get(
    "/admin/reviewers",
    response_model=Envelope[list[AdminReviewerUserRead]],
)
def admin_list_reviewer_users(
    request: Request,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    rows = _service(db).list_reviewer_users(_ctx(request, admin_user))
    return success_response([r.model_dump() for r in rows])


@reports_router.post(
    "/admin/assignments/{assignment_id}/reviewers",
    response_model=Envelope[AwardingReviewerAssignmentRead],
)
def admin_assign_reviewer(
    request: Request,
    assignment_id: int,
    payload: AssignReviewerRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    created = _service(db).assign_reviewer(
        _ctx(request, admin_user), assignment_id, payload
    )
    return success_response(created.model_dump())


@reports_router.post(
    "/admin/assignments/{assignment_id}/reviewers/{reviewer_user_id}/deactivate",
    response_model=Envelope[AwardingReviewerAssignmentRead],
)
def admin_deactivate_reviewer(
    request: Request,
    assignment_id: int,
    reviewer_user_id: int,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    updated = _service(db).deactivate_reviewer_assignment(
        _ctx(request, admin_user), assignment_id, reviewer_user_id
    )
    return success_response(updated.model_dump())


@reports_router.get(
    "/admin/list",
    response_model=Envelope[list[AdminReportRowRead]],
)
def admin_list_reports(
    request: Request,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    pdf_status_filter: Annotated[str | None, Query(alias="pdf_status")] = None,
) -> dict[str, Any]:
    rows = _service(db).admin_list_reports(
        _ctx(request, admin_user),
        status_filter=status_filter,
        pdf_status_filter=pdf_status_filter,
    )
    return success_response([r.model_dump() for r in rows])


@reports_router.post(
    "/admin/tokens/{token_id}/revoke",
    response_model=Envelope[TokenRevokeResponse],
)
def admin_revoke_verification_token(
    request: Request,
    token_id: int,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = _service(db).revoke_verification_token(_ctx(request, admin_user), token_id)
    return success_response(res.model_dump())


# ------------------------------------------------------------------
# Report Detail & Signed Short-Lived Downloads
# ------------------------------------------------------------------


@reports_router.get(
    "/{report_id}",
    response_model=Envelope[AssessmentReportDetailRead],
)
def get_report_detail(
    request: Request,
    report_id: int,
    current_user: Annotated[
        CurrentUser,
        Depends(require_roles("ASSESSOR", "AWARDING_REVIEWER", "ADMIN")),
    ],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    detail = _service(db).get_report_detail(_ctx(request, current_user), report_id)
    return success_response(detail.model_dump())


@reports_router.get(
    "/{report_id}/download",
    response_model=Envelope[ReportDownloadUrlRead],
    dependencies=[Depends(enforce_report_download_rate_limit)],
)
def get_reviewer_pdf_download_url(
    request: Request,
    report_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
) -> dict[str, Any]:
    res = _service(db, storage).issue_download_url(
        _ctx(request, current_user), report_id, audience="REVIEWER"
    )
    return success_response(res.model_dump())


@reports_router.get(
    "/{report_id}/download-worker",
    response_model=Envelope[ReportDownloadUrlRead],
    dependencies=[Depends(enforce_report_download_rate_limit)],
)
def get_worker_pdf_download_url(
    request: Request,
    report_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
) -> dict[str, Any]:
    res = _service(db, storage).issue_download_url(
        _ctx(request, current_user), report_id, audience="WORKER"
    )
    return success_response(res.model_dump())


# ------------------------------------------------------------------
# Worker Reports Endpoint
# ------------------------------------------------------------------


@worker_reports_router.get(
    "/me/reports",
    response_model=Envelope[list[WorkerReportItemRead]],
)
def list_worker_reports(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    rows = _service(db).list_worker_reports(_ctx(request, current_user))
    return success_response([r.model_dump() for r in rows])


# ------------------------------------------------------------------
# Public Unauthenticated Verification Endpoint
# ------------------------------------------------------------------


@verify_router.get(
    "/{token}",
    response_model=Envelope[PublicVerifyReportRead],
    dependencies=[Depends(enforce_verify_rate_limit)],
)
def verify_public_report(
    token: str,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    res = _service(db).verify_public_token(token)
    return success_response(res.model_dump())
