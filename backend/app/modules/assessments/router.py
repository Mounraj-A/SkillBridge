from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, Header, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.auth import CurrentUser, get_current_user, require_roles
from app.core.rate_limit import (
    enforce_assessor_suggestions_rate_limit,
    enforce_offline_package_rate_limit,
    enforce_scoring_analyze_rate_limit,
)
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.assessments.offline_schemas import OfflinePackageResponse
from app.modules.assessments.offline_service import OfflinePackageService
from app.modules.assessments.schemas import (
    AssessmentAssignmentRead,
    AssessmentAssignRequest,
    AssessmentCancelRequest,
    AssessmentCreateRequest,
    AssessmentScheduleRequest,
    AssessorSuggestionsResponse,
)
from app.modules.assessments.scoring_schemas import (
    AssessmentCorrectionRead,
    AssessmentResultRead,
    AssessorObservationRead,
    ChecklistResponse,
    CorrectionCreateRequest,
    ObservationCreateRequest,
    ResultFlagsRequest,
    ResultUpsertRequest,
    ScoringAnalysisResponse,
    ScoringFlagDismissRequest,
    ScoringFlagListResponse,
    ScoringFlagRead,
    StartAssessmentRequest,
    SubmitAssessmentRequest,
)
from app.modules.assessments.scoring_service import PracticalScoringService
from app.modules.assessments.scoring_support_service import ScoringSupportService
from app.modules.assessments.service import AssessmentService
from app.modules.assessments.suggestions import AssessorSuggestionService
from app.modules.workers.service import RequestContext

assessments_router = APIRouter(prefix="/assessments", tags=["Assessments"])
scoring_flags_router = APIRouter(prefix="/scoring-flags", tags=["Assessments"])
assessor_assignments_router = APIRouter(prefix="/assessor", tags=["Assessor Portal"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


@assessments_router.get("", response_model=Envelope[list[AssessmentAssignmentRead]])
def list_assessments(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    worker_id: Annotated[int | None, Query()] = None,
    assessor_id: Annotated[int | None, Query()] = None,
) -> dict[str, Any]:
    items = AssessmentService(db).list_assignments(
        status_filter=status_filter,
        worker_id=worker_id,
        assessor_id=assessor_id,
    )
    return success_response([item.model_dump() for item in items])


@assessments_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[AssessmentAssignmentRead],
)
def create_assessment(
    request: Request,
    payload: AssessmentCreateRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    created = AssessmentService(db).create_assignment(_ctx(request, admin_user), payload)
    return success_response(created.model_dump())


@assessments_router.get("/{assignment_id}", response_model=Envelope[AssessmentAssignmentRead])
def get_assessment_detail(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN", "ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    item = AssessmentService(db).get_assignment_for_actor(
        _ctx(request, current_user), assignment_id
    )
    return success_response(item.model_dump())


@assessments_router.get(
    "/{assignment_id}/assessor-suggestions",
    response_model=Envelope[AssessorSuggestionsResponse],
    dependencies=[Depends(enforce_assessor_suggestions_rate_limit)],
)
def get_assessor_suggestions(
    assignment_id: int,
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    scheduled_at: Annotated[datetime | None, Query()] = None,
    duration_minutes: Annotated[int | None, Query(ge=15, le=480)] = None,
) -> dict[str, Any]:
    suggestions = AssessorSuggestionService(db).suggest_for_assignment(
        assignment_id,
        candidate_scheduled_at=scheduled_at,
        candidate_duration_minutes=duration_minutes,
    )
    return success_response(suggestions.model_dump())


@assessments_router.post(
    "/{assignment_id}/assign",
    response_model=Envelope[AssessmentAssignmentRead],
)
def assign_assessor_to_assessment(
    request: Request,
    assignment_id: int,
    payload: AssessmentAssignRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    updated = AssessmentService(db).assign_assessor(
        _ctx(request, admin_user), assignment_id, payload
    )
    return success_response(updated.model_dump())


@assessments_router.put(
    "/{assignment_id}/schedule",
    response_model=Envelope[AssessmentAssignmentRead],
)
def schedule_assessment(
    request: Request,
    assignment_id: int,
    payload: AssessmentScheduleRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    updated = AssessmentService(db).schedule_assignment(
        _ctx(request, admin_user), assignment_id, payload
    )
    return success_response(updated.model_dump())


@assessments_router.post(
    "/{assignment_id}/cancel",
    response_model=Envelope[AssessmentAssignmentRead],
)
def cancel_assessment(
    request: Request,
    assignment_id: int,
    payload: AssessmentCancelRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    updated = AssessmentService(db).cancel_assignment(
        _ctx(request, admin_user), assignment_id, payload
    )
    return success_response(updated.model_dump())


@assessments_router.post(
    "/{assignment_id}/start",
    response_model=Envelope[ChecklistResponse],
)
def start_assessment(
    request: Request,
    assignment_id: int,
    payload: StartAssessmentRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = PracticalScoringService(db).start_assessment(
        _ctx(request, current_user), assignment_id, payload
    )
    return success_response(res.model_dump())


@assessments_router.get(
    "/{assignment_id}/checklist",
    response_model=Envelope[ChecklistResponse],
)
def get_assessment_checklist(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = PracticalScoringService(db).get_checklist(_ctx(request, current_user), assignment_id)
    return success_response(res.model_dump())


@assessments_router.get(
    "/{assignment_id}/offline-package",
    response_model=Envelope[OfflinePackageResponse],
    dependencies=[Depends(enforce_offline_package_rate_limit)],
)
def get_offline_assessment_package(
    request: Request,
    response: Response,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
) -> dict[str, Any] | Response:
    svc = OfflinePackageService(db)
    if if_none_match is not None:
        etag, gen_at, exp_at = svc.get_head_metadata(_ctx(request, current_user), assignment_id)
        if if_none_match.strip() == etag:
            return Response(
                status_code=status.HTTP_304_NOT_MODIFIED,
                headers={
                    "ETag": etag,
                    "Cache-Control": "no-store",
                    "X-Package-Generated-At": gen_at.isoformat(),
                    "X-Package-Expires-At": exp_at.isoformat(),
                },
            )
    pkg = svc.get_offline_package(_ctx(request, current_user), assignment_id)
    response.headers["ETag"] = pkg.etag
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Package-Generated-At"] = pkg.generated_at.isoformat()
    response.headers["X-Package-Expires-At"] = pkg.expires_at.isoformat()
    return success_response(pkg.model_dump())


@assessments_router.head(
    "/{assignment_id}/offline-package",
    dependencies=[Depends(enforce_offline_package_rate_limit)],
)
def head_offline_assessment_package(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
) -> Response:
    etag, gen_at, exp_at = OfflinePackageService(db).get_head_metadata(
        _ctx(request, current_user), assignment_id
    )
    status_code = (
        status.HTTP_304_NOT_MODIFIED
        if (if_none_match is not None and if_none_match.strip() == etag)
        else status.HTTP_200_OK
    )
    return Response(
        status_code=status_code,
        headers={
            "ETag": etag,
            "Cache-Control": "no-store",
            "X-Package-Generated-At": gen_at.isoformat(),
            "X-Package-Expires-At": exp_at.isoformat(),
        },
    )


@assessments_router.put(
    "/{assignment_id}/results/{criterion_id}",
    response_model=Envelope[AssessmentResultRead],
)
def upsert_assessment_result(
    request: Request,
    assignment_id: int,
    criterion_id: int,
    payload: ResultUpsertRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = PracticalScoringService(db).upsert_result(
        _ctx(request, current_user), assignment_id, criterion_id, payload
    )
    return success_response(res.model_dump())


@assessments_router.put(
    "/{assignment_id}/results/{criterion_id}/flags",
    response_model=Envelope[AssessmentResultRead],
)
def update_assessment_result_flags(
    request: Request,
    assignment_id: int,
    criterion_id: int,
    payload: ResultFlagsRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = PracticalScoringService(db).update_flags(
        _ctx(request, current_user), assignment_id, criterion_id, payload
    )
    return success_response(res.model_dump())


@assessments_router.post(
    "/{assignment_id}/observations",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[AssessorObservationRead],
)
def add_assessment_observation(
    request: Request,
    assignment_id: int,
    payload: ObservationCreateRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = PracticalScoringService(db).add_observation(
        _ctx(request, current_user), assignment_id, payload
    )
    return success_response(res.model_dump())


@assessments_router.post(
    "/{assignment_id}/submit",
    response_model=Envelope[ChecklistResponse],
)
def submit_assessment(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[SubmitAssessmentRequest | None, Body()] = None,
) -> dict[str, Any]:
    res = PracticalScoringService(db).submit_assessment(
        _ctx(request, current_user), assignment_id, payload
    )
    return success_response(res.model_dump())


@assessments_router.post(
    "/{assignment_id}/corrections",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[AssessmentCorrectionRead],
)
def request_assessment_correction(
    request: Request,
    assignment_id: int,
    payload: CorrectionCreateRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = PracticalScoringService(db).request_correction(
        _ctx(request, current_user), assignment_id, payload
    )
    return success_response(res.model_dump())


@assessor_assignments_router.get(
    "/assignments",
    response_model=Envelope[list[AssessmentAssignmentRead]],
)
def list_my_assessor_assignments(
    request: Request,
    assessor_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = AssessmentService(db).list_for_assessor(_ctx(request, assessor_user))
    return success_response([item.model_dump() for item in items])


@assessments_router.post(
    "/{assignment_id}/analyze-scoring",
    response_model=Envelope[ScoringAnalysisResponse],
    dependencies=[Depends(enforce_scoring_analyze_rate_limit)],
)
def analyze_assessment_scoring(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = ScoringSupportService(db).analyze_assignment(_ctx(request, current_user), assignment_id)
    return success_response(res.model_dump())


@assessments_router.get(
    "/{assignment_id}/scoring-flags",
    response_model=Envelope[ScoringFlagListResponse],
)
def list_assessment_scoring_flags(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    flag_status: Annotated[
        Literal["OPEN", "ACKNOWLEDGED", "DISMISSED", "RESOLVED"] | None,
        Query(alias="status"),
    ] = None,
    severity: Annotated[Literal["HIGH", "MEDIUM", "LOW"] | None, Query()] = None,
    criterion_id: Annotated[int | None, Query(gt=0)] = None,
) -> dict[str, Any]:
    res = ScoringSupportService(db).list_flags(
        _ctx(request, current_user),
        assignment_id,
        status=flag_status,
        severity=severity,
        criterion_id=criterion_id,
    )
    return success_response(res.model_dump())


@scoring_flags_router.post(
    "/{flag_id}/acknowledge",
    response_model=Envelope[ScoringFlagRead],
)
def acknowledge_scoring_flag(
    request: Request,
    flag_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = ScoringSupportService(db).acknowledge_flag(_ctx(request, current_user), flag_id)
    return success_response(res.model_dump())


@scoring_flags_router.post(
    "/{flag_id}/dismiss",
    response_model=Envelope[ScoringFlagRead],
)
def dismiss_scoring_flag(
    request: Request,
    flag_id: int,
    payload: ScoringFlagDismissRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = ScoringSupportService(db).dismiss_flag(_ctx(request, current_user), flag_id, payload)
    return success_response(res.model_dump())
