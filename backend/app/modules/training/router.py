from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, File, Query, Request, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.core.auth import CurrentUser, require_roles
from app.core.rate_limit import (
    enforce_training_plan_generate_rate_limit,
    enforce_training_progress_rate_limit,
    enforce_training_proof_url_rate_limit,
)
from app.core.responses import Envelope, success_response
from app.core.storage import ObjectStorage, get_object_storage
from app.db.session import get_db
from app.modules.evidence.scanner import MalwareScanner
from app.modules.training.enrolment_service import (
    TrainingEnrolmentService,
    get_training_malware_scanner,
)
from app.modules.training.schemas import (
    ApproveTrainingPlanRequest,
    AssessmentTrainingPlanResponse,
    ClaimCompletionRequest,
    CompetencyMappingCreate,
    CompetencyMappingRead,
    CompetencyMappingUpdate,
    ConfirmCompletionRequest,
    ConfirmEnrolmentRequest,
    DecideRecommendationRequest,
    DeclineEnrolmentRequest,
    QualificationProgrammeHoursRead,
    QualificationProgrammeHoursUpdate,
    RejectCompletionClaimRequest,
    ReviewerEnrolmentRead,
    ReviewerEnrolOverrideRequest,
    ReviewProofRequest,
    SuggestAlternativeRequest,
    TrainingCompletionReportResponse,
    TrainingCoverageReport,
    TrainingModuleCreate,
    TrainingModuleRead,
    TrainingModuleUpdate,
    TrainingPlanRead,
    TrainingProofReviewerRead,
    TrainingProofUrlRead,
    TrainingProofWorkerRead,
    TrainingProviderCreate,
    TrainingProviderRead,
    TrainingProviderUpdate,
    TrainingRecommendationRead,
    WorkerEnrolmentActionRequest,
    WorkerEnrolmentRead,
    WorkerEnrolRequest,
    WorkerProgressUpdateRequest,
    WorkerTrainingPlanRead,
)
from app.modules.training.service import TrainingService
from app.modules.workers.service import RequestContext

training_router = APIRouter(prefix="/training", tags=["Training Plans"])
assessments_training_router = APIRouter(prefix="/assessments", tags=["Training Plans"])
admin_training_router = APIRouter(prefix="/admin/training", tags=["Admin Training"])
worker_training_router = APIRouter(prefix="/workers", tags=["Workers"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


# ----------------------------------------------------------------------
# Admin Training Catalogue Endpoints (ADMIN only)
# ----------------------------------------------------------------------


@admin_training_router.get("/providers", response_model=Envelope[dict[str, Any]])
def list_training_providers(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    q: Annotated[str | None, Query()] = None,
    active: Annotated[bool | None, Query()] = None,
    is_illustrative: Annotated[bool | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    items, total = TrainingService(db).list_providers(
        q=q,
        active=active,
        is_illustrative=is_illustrative,
        page=page,
        page_size=page_size,
    )
    return success_response(
        {
            "items": [i.model_dump() for i in items],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@admin_training_router.post(
    "/providers",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[TrainingProviderRead],
)
def create_training_provider(
    request: Request,
    payload: TrainingProviderCreate,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    prov = TrainingService(db).create_provider(_ctx(request, current_user), payload)
    return success_response(prov.model_dump())


@admin_training_router.put(
    "/providers/{provider_id}",
    response_model=Envelope[TrainingProviderRead],
)
def update_training_provider(
    request: Request,
    provider_id: int,
    payload: TrainingProviderUpdate,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    prov = TrainingService(db).update_provider(
        _ctx(request, current_user), provider_id, payload
    )
    return success_response(prov.model_dump())


@admin_training_router.get("/modules", response_model=Envelope[dict[str, Any]])
def list_training_modules(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    q: Annotated[str | None, Query()] = None,
    mode: Annotated[str | None, Query()] = None,
    active: Annotated[bool | None, Query()] = None,
    is_illustrative: Annotated[bool | None, Query()] = None,
    latest_only: Annotated[bool, Query()] = True,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    items, total = TrainingService(db).list_modules(
        q=q,
        mode=mode,
        active=active,
        is_illustrative=is_illustrative,
        latest_only=latest_only,
        page=page,
        page_size=page_size,
    )
    return success_response(
        {
            "items": [i.model_dump() for i in items],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@admin_training_router.post(
    "/modules",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[TrainingModuleRead],
)
def create_training_module(
    request: Request,
    payload: TrainingModuleCreate,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    mod = TrainingService(db).create_module(_ctx(request, current_user), payload)
    return success_response(mod.model_dump())


@admin_training_router.put(
    "/modules/{module_id}",
    response_model=Envelope[TrainingModuleRead],
)
def update_training_module(
    request: Request,
    module_id: int,
    payload: TrainingModuleUpdate,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    mod = TrainingService(db).update_module(_ctx(request, current_user), module_id, payload)
    return success_response(mod.model_dump())


@admin_training_router.get("/mappings", response_model=Envelope[dict[str, Any]])
def list_competency_mappings(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    qualification_code: Annotated[str | None, Query()] = None,
    module_code: Annotated[str | None, Query()] = None,
    active: Annotated[bool | None, Query()] = None,
    needs_attention_only: Annotated[bool, Query()] = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    items, total = TrainingService(db).list_mappings(
        qualification_code=qualification_code,
        module_code=module_code,
        active=active,
        needs_attention_only=needs_attention_only,
        page=page,
        page_size=page_size,
    )
    return success_response(
        {
            "items": [i.model_dump() for i in items],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@admin_training_router.get("/needs-attention", response_model=Envelope[list[CompetencyMappingRead]])
def list_mappings_needing_attention(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items, _total = TrainingService(db).list_mappings(
        active=True, needs_attention_only=True, page=1, page_size=500
    )
    return success_response([i.model_dump() for i in items])


@admin_training_router.post(
    "/mappings",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[CompetencyMappingRead],
)
def create_competency_mapping(
    request: Request,
    payload: CompetencyMappingCreate,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    mp = TrainingService(db).create_mapping(_ctx(request, current_user), payload)
    return success_response(mp.model_dump())


@admin_training_router.put(
    "/mappings/{mapping_id}",
    response_model=Envelope[CompetencyMappingRead],
)
def update_competency_mapping(
    request: Request,
    mapping_id: int,
    payload: CompetencyMappingUpdate,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    mp = TrainingService(db).update_mapping(_ctx(request, current_user), mapping_id, payload)
    return success_response(mp.model_dump())


@admin_training_router.get("/coverage", response_model=Envelope[TrainingCoverageReport])
def get_training_coverage_report(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    qualification_code: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    rep = TrainingService(db).get_coverage_report(qualification_code=qualification_code)
    return success_response(rep.model_dump())


@admin_training_router.put(
    "/qualifications/{qualification_id}/hours",
    response_model=Envelope[QualificationProgrammeHoursRead],
)
def update_qualification_programme_hours(
    request: Request,
    qualification_id: int,
    payload: QualificationProgrammeHoursUpdate,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = TrainingService(db).update_programme_hours(
        _ctx(request, current_user), qualification_id, payload
    )
    return success_response(res.model_dump())


# ----------------------------------------------------------------------
# Assessor Training Plan Review Endpoints (Admin read-only on GETs)
# ----------------------------------------------------------------------


@training_router.get(
    "/modules/eligible",
    response_model=Envelope[list[TrainingModuleRead]],
)
def list_eligible_modules_for_assessor(
    _actor: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    q: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    """List latest active training modules for assessor alternative selection."""
    items, _ = TrainingService(db).list_modules(
        q=q, active=True, latest_only=True, page=1, page_size=100
    )
    return success_response([i.model_dump() for i in items])


@training_router.post(
    "/plans/generate/{assignment_id}",
    response_model=Envelope[TrainingPlanRead],
    dependencies=[Depends(enforce_training_plan_generate_rate_limit)],
)
def generate_training_plan(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    plan = TrainingService(db).generate_plan(_ctx(request, current_user), assignment_id)
    return success_response(plan.model_dump())


@training_router.get(
    "/plans/{plan_id}",
    response_model=Envelope[TrainingPlanRead],
)
def get_training_plan(
    request: Request,
    plan_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    plan = TrainingService(db).get_plan(_ctx(request, current_user), plan_id)
    return success_response(plan.model_dump())


@assessments_training_router.get(
    "/{assignment_id}/training-plan",
    response_model=Envelope[AssessmentTrainingPlanResponse],
)
def get_assessment_training_plan(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = TrainingService(db).get_plan_for_assignment(
        _ctx(request, current_user), assignment_id
    )
    return success_response(res.model_dump())


@training_router.post(
    "/recommendations/{rec_id}/decide",
    response_model=Envelope[TrainingRecommendationRead],
)
def decide_training_recommendation(
    request: Request,
    rec_id: int,
    payload: DecideRecommendationRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    rec = TrainingService(db).decide_recommendation(
        _ctx(request, current_user), rec_id, payload
    )
    return success_response(rec.model_dump())


@training_router.post(
    "/plans/{plan_id}/suggest-alternative",
    response_model=Envelope[TrainingRecommendationRead],
)
def suggest_training_alternative(
    request: Request,
    plan_id: int,
    payload: SuggestAlternativeRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    rec = TrainingService(db).suggest_alternative(
        _ctx(request, current_user), plan_id, payload
    )
    return success_response(rec.model_dump())


@training_router.post(
    "/plans/{plan_id}/approve",
    response_model=Envelope[TrainingPlanRead],
)
def approve_training_plan(
    request: Request,
    plan_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[ApproveTrainingPlanRequest | None, Body()] = None,
) -> dict[str, Any]:
    req = payload or ApproveTrainingPlanRequest()
    plan = TrainingService(db).approve_plan(_ctx(request, current_user), plan_id, req)
    return success_response(plan.model_dump())


# ----------------------------------------------------------------------
# Worker Training Plan & Enrolment Endpoints
# ----------------------------------------------------------------------


@worker_training_router.get(
    "/me/training-plan",
    response_model=Envelope[WorkerTrainingPlanRead | None],
)
def get_worker_training_plan(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    plan = TrainingService(db).get_worker_training_plan(_ctx(request, current_user))
    return success_response(plan.model_dump() if plan is not None else None)


@worker_training_router.get(
    "/me/training/enrolments",
    response_model=Envelope[list[WorkerEnrolmentRead]],
)
def list_worker_enrolments(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = TrainingEnrolmentService(db).list_worker_enrolments(_ctx(request, current_user))
    return success_response([item.model_dump() for item in items])


@worker_training_router.post(
    "/me/training/enrolments",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[WorkerEnrolmentRead],
)
def request_worker_enrolment(
    request: Request,
    payload: WorkerEnrolRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    item = TrainingEnrolmentService(db).worker_enrol(_ctx(request, current_user), payload)
    return success_response(item.model_dump())


@worker_training_router.post(
    "/me/training/enrolments/{enrolment_id}/start",
    response_model=Envelope[WorkerEnrolmentRead],
)
def start_worker_enrolment(
    request: Request,
    enrolment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[WorkerEnrolmentActionRequest | None, Body()] = None,
) -> dict[str, Any]:
    req = payload or WorkerEnrolmentActionRequest()
    item = TrainingEnrolmentService(db).start_enrolment(
        _ctx(request, current_user), enrolment_id, req
    )
    return success_response(item.model_dump())


@worker_training_router.patch(
    "/me/training/enrolments/{enrolment_id}/progress",
    dependencies=[Depends(enforce_training_progress_rate_limit)],
    response_model=Envelope[WorkerEnrolmentRead],
)
def update_worker_training_progress(
    request: Request,
    enrolment_id: int,
    payload: WorkerProgressUpdateRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    item = TrainingEnrolmentService(db).update_progress(
        _ctx(request, current_user), enrolment_id, payload
    )
    return success_response(item.model_dump())


@worker_training_router.post(
    "/me/training/enrolments/{enrolment_id}/withdraw",
    response_model=Envelope[WorkerEnrolmentRead],
)
def withdraw_worker_enrolment(
    request: Request,
    enrolment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[WorkerEnrolmentActionRequest | None, Body()] = None,
) -> dict[str, Any]:
    req = payload or WorkerEnrolmentActionRequest()
    item = TrainingEnrolmentService(db).withdraw_enrolment(
        _ctx(request, current_user), enrolment_id, req
    )
    return success_response(item.model_dump())


@worker_training_router.post(
    "/me/training/enrolments/{enrolment_id}/proofs",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[TrainingProofWorkerRead],
)
async def upload_worker_training_proof(
    request: Request,
    enrolment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
    scanner: Annotated[MalwareScanner, Depends(get_training_malware_scanner)],
    file: Annotated[UploadFile, File(...)],
) -> dict[str, Any]:
    content = await file.read()
    proof = TrainingEnrolmentService(db, storage=storage, scanner=scanner).upload_completion_proof(
        _ctx(request, current_user),
        enrolment_id,
        filename=file.filename,
        declared_content_type=file.content_type,
        content=content,
    )
    return success_response(proof.model_dump())


@worker_training_router.post(
    "/me/training/enrolments/{enrolment_id}/claim-completion",
    response_model=Envelope[WorkerEnrolmentRead],
)
def claim_worker_training_completion(
    request: Request,
    enrolment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[ClaimCompletionRequest | None, Body()] = None,
) -> dict[str, Any]:
    req = payload or ClaimCompletionRequest()
    item = TrainingEnrolmentService(db).claim_completion(
        _ctx(request, current_user), enrolment_id, req
    )
    return success_response(item.model_dump())


# ----------------------------------------------------------------------
# Reviewer (Assigned Assessor / Admin) Training Enrolment Endpoints
# ----------------------------------------------------------------------


@training_router.get(
    "/enrolments",
    response_model=Envelope[dict[str, Any]],
)
def list_reviewer_enrolments(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    worker_id: Annotated[int | None, Query(ge=1)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    items, total = TrainingEnrolmentService(db).list_enrolments_for_reviewer(
        _ctx(request, current_user),
        status_filter=status_filter,
        worker_id=worker_id,
        page=page,
        page_size=page_size,
    )
    return success_response(
        {
            "items": [i.model_dump() for i in items],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@training_router.get(
    "/enrolments/{enrolment_id}",
    response_model=Envelope[ReviewerEnrolmentRead],
)
def get_reviewer_enrolment(
    request: Request,
    enrolment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    item = TrainingEnrolmentService(db).get_enrolment_for_reviewer(
        _ctx(request, current_user), enrolment_id
    )
    return success_response(item.model_dump())


@training_router.post(
    "/enrolments/override",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[ReviewerEnrolmentRead],
)
def reviewer_enrol_override(
    request: Request,
    payload: ReviewerEnrolOverrideRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    item = TrainingEnrolmentService(db).reviewer_enrol_with_override(
        _ctx(request, current_user), payload
    )
    return success_response(item.model_dump())


@training_router.post(
    "/enrolments/{enrolment_id}/confirm",
    response_model=Envelope[ReviewerEnrolmentRead],
)
def confirm_training_enrolment(
    request: Request,
    enrolment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[ConfirmEnrolmentRequest | None, Body()] = None,
) -> dict[str, Any]:
    req = payload or ConfirmEnrolmentRequest()
    item = TrainingEnrolmentService(db).confirm_enrolment(
        _ctx(request, current_user), enrolment_id, req
    )
    return success_response(item.model_dump())


@training_router.post(
    "/enrolments/{enrolment_id}/decline",
    response_model=Envelope[ReviewerEnrolmentRead],
)
def decline_training_enrolment(
    request: Request,
    enrolment_id: int,
    payload: DeclineEnrolmentRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    item = TrainingEnrolmentService(db).decline_enrolment(
        _ctx(request, current_user), enrolment_id, payload
    )
    return success_response(item.model_dump())


@training_router.post(
    "/enrolments/{enrolment_id}/start",
    response_model=Envelope[ReviewerEnrolmentRead],
)
def admin_start_training_enrolment(
    request: Request,
    enrolment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[WorkerEnrolmentActionRequest | None, Body()] = None,
) -> dict[str, Any]:
    req = payload or WorkerEnrolmentActionRequest()
    item = TrainingEnrolmentService(db).start_enrolment(
        _ctx(request, current_user), enrolment_id, req
    )
    return success_response(item.model_dump())


@training_router.post(
    "/enrolments/{enrolment_id}/proofs/{proof_id}/review",
    response_model=Envelope[TrainingProofReviewerRead],
)
def review_training_proof(
    request: Request,
    enrolment_id: int,
    proof_id: int,
    payload: ReviewProofRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    proof = TrainingEnrolmentService(db).review_proof(
        _ctx(request, current_user), enrolment_id, proof_id, payload
    )
    return success_response(proof.model_dump())


@training_router.get(
    "/enrolments/{enrolment_id}/proofs/{proof_id}/url",
    dependencies=[Depends(enforce_training_proof_url_rate_limit)],
    response_model=Envelope[TrainingProofUrlRead],
)
def get_training_proof_signed_url(
    request: Request,
    enrolment_id: int,
    proof_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
) -> dict[str, Any]:
    res = TrainingEnrolmentService(db, storage=storage).get_proof_signed_url(
        _ctx(request, current_user), enrolment_id, proof_id
    )
    return success_response(res.model_dump())


@training_router.post(
    "/enrolments/{enrolment_id}/confirm-completion",
    response_model=Envelope[ReviewerEnrolmentRead],
)
def confirm_training_completion(
    request: Request,
    enrolment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[ConfirmCompletionRequest | None, Body()] = None,
) -> dict[str, Any]:
    req = payload or ConfirmCompletionRequest()
    item = TrainingEnrolmentService(db).confirm_completion(
        _ctx(request, current_user), enrolment_id, req
    )
    return success_response(item.model_dump())


@training_router.post(
    "/enrolments/{enrolment_id}/reject-claim",
    response_model=Envelope[ReviewerEnrolmentRead],
)
def reject_training_completion_claim(
    request: Request,
    enrolment_id: int,
    payload: RejectCompletionClaimRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    item = TrainingEnrolmentService(db).reject_completion_claim(
        _ctx(request, current_user), enrolment_id, payload
    )
    return success_response(item.model_dump())


@training_router.get(
    "/reassessment-hints",
    response_model=Envelope[list[dict[str, Any]]],
)
def list_training_reassessment_hints(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = TrainingEnrolmentService(db).list_assessor_reassessment_hints(
        _ctx(request, current_user)
    )
    return success_response(items)


# ----------------------------------------------------------------------
# Admin Training Completion Reporting (ADMIN only, read-only)
# ----------------------------------------------------------------------


@admin_training_router.get(
    "/completion-report",
    response_model=Envelope[TrainingCompletionReportResponse],
)
def get_admin_training_completion_report(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    module_code: Annotated[str | None, Query()] = None,
    provider_id: Annotated[int | None, Query(ge=1)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    rep = TrainingEnrolmentService(db).get_admin_completion_report(
        module_code=module_code,
        provider_id=provider_id,
        page=page,
        page_size=page_size,
    )
    return success_response(rep.model_dump())


@admin_training_router.get("/completion-report.csv")
def download_admin_training_completion_csv(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    module_code: Annotated[str | None, Query()] = None,
    provider_id: Annotated[int | None, Query(ge=1)] = None,
) -> Response:
    csv_text = TrainingEnrolmentService(db).export_admin_completion_csv(
        module_code=module_code,
        provider_id=provider_id,
    )
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="training_completion_report.csv"'
        },
    )
