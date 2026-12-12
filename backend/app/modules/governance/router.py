"""FastAPI routers for P25 Corrections, Retention, Settings, and AI Monitoring."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.rbac import CurrentUser, require_roles
from app.core.responses import Envelope, success_response
from app.core.storage import get_object_storage
from app.db.session import get_db
from app.modules.governance.corrections_service import (
    CorrectionApplyBody,
    CorrectionCreateBody,
    CorrectionDecideBody,
    CorrectionRequestRead,
    CorrectionWorkflowService,
)
from app.modules.governance.retention_service import (
    RetentionApproveRequest,
    RetentionReportResponse,
    RetentionRunRead,
    RetentionRunRequest,
    RetentionService,
)
from app.modules.governance.settings_and_ai_service import (
    AIEvaluationCreateRequest,
    AIEvaluationRead,
    AIGovernanceService,
    AIMetricsResponse,
    AIModelListResponse,
    AIModelRead,
    SettingsService,
    SettingUpdateRequest,
    SystemSettingItem,
    SystemSettingsResponse,
)
from app.modules.workers.service import RequestContext

corrections_router = APIRouter(prefix="/corrections", tags=["corrections"])
retention_router = APIRouter(prefix="/admin/retention", tags=["admin-retention"])
settings_router = APIRouter(prefix="/admin/settings", tags=["admin-settings"])
ai_gov_router = APIRouter(prefix="/admin/ai", tags=["admin-ai-governance"])


def _ctx(request: Request, current_user: CurrentUser) -> RequestContext:
    return RequestContext(
        user=current_user,
        ip=request.client.host if request.client else None,
        device=request.headers.get("User-Agent"),
    )


@corrections_router.post(
    "", response_model=Envelope[CorrectionRequestRead], status_code=201
)
def create_correction_request(
    request: Request,
    payload: CorrectionCreateBody,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = CorrectionWorkflowService(db).create_request(
        _ctx(request, current_user), payload
    )
    return success_response(res.model_dump(mode="json"))


@corrections_router.get("", response_model=Envelope[list[CorrectionRequestRead]])
def list_correction_requests(
    request: Request,
    current_user: Annotated[
        CurrentUser,
        Depends(require_roles("ASSESSOR", "ADMIN", "AWARDING_REVIEWER")),
    ],
    db: Annotated[Session, Depends(get_db)],
    status: Annotated[str | None, Query(max_length=24)] = None,
    subject_type: Annotated[str | None, Query(max_length=32)] = None,
    assignment_id: Annotated[int | None, Query(ge=1)] = None,
) -> dict[str, Any]:
    items = CorrectionWorkflowService(db).list_requests(
        _ctx(request, current_user),
        status_filter=status,
        subject_type=subject_type,
        assignment_id=assignment_id,
    )
    return success_response([item.model_dump(mode="json") for item in items])


@corrections_router.post(
    "/{request_id}/decide", response_model=Envelope[CorrectionRequestRead]
)
def decide_correction_request(
    request: Request,
    request_id: int,
    payload: CorrectionDecideBody,
    current_user: Annotated[
        CurrentUser, Depends(require_roles("ADMIN", "AWARDING_REVIEWER"))
    ],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = CorrectionWorkflowService(db).decide_request(
        _ctx(request, current_user), request_id, payload
    )
    return success_response(res.model_dump(mode="json"))


@corrections_router.post(
    "/{request_id}/apply", response_model=Envelope[CorrectionRequestRead]
)
def apply_correction_request(
    request: Request,
    request_id: int,
    current_user: Annotated[
        CurrentUser,
        Depends(require_roles("ADMIN", "AWARDING_REVIEWER", "ASSESSOR")),
    ],
    db: Annotated[Session, Depends(get_db)],
    payload: CorrectionApplyBody | None = None,
) -> dict[str, Any]:
    res = CorrectionWorkflowService(db).apply_request(
        _ctx(request, current_user), request_id, payload
    )
    return success_response(res.model_dump(mode="json"))


@corrections_router.post(
    "/{request_id}/withdraw", response_model=Envelope[CorrectionRequestRead]
)
def withdraw_correction_request(
    request: Request,
    request_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = CorrectionWorkflowService(db).withdraw_request(
        _ctx(request, current_user), request_id
    )
    return success_response(res.model_dump(mode="json"))


@retention_router.post("/runs", response_model=Envelope[RetentionRunRead])
def run_retention(
    request: Request,
    payload: RetentionRunRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    storage = get_object_storage()
    res = RetentionService(db, storage=storage).run_retention(
        _ctx(request, current_user), payload
    )
    return success_response(res.model_dump(mode="json"))


@retention_router.post(
    "/runs/{run_id}/approve", response_model=Envelope[RetentionRunRead]
)
def approve_retention_dry_run(
    request: Request,
    run_id: int,
    payload: RetentionApproveRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = RetentionService(db).approve_dry_run(
        _ctx(request, current_user), run_id, payload
    )
    return success_response(res.model_dump(mode="json"))


@retention_router.get("/report", response_model=Envelope[RetentionReportResponse])
def get_retention_report(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = RetentionService(db).get_report(_ctx(request, current_user))
    return success_response(res.model_dump(mode="json"))


@settings_router.get("", response_model=Envelope[SystemSettingsResponse])
def get_system_settings(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = SettingsService(db).list_settings(_ctx(request, current_user))
    return success_response(res.model_dump(mode="json"))


@settings_router.put("/{key}", response_model=Envelope[SystemSettingItem])
def update_system_setting(
    request: Request,
    key: str,
    payload: SettingUpdateRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = SettingsService(db).update_setting(_ctx(request, current_user), key, payload)
    return success_response(res.model_dump(mode="json"))


@ai_gov_router.get("/models", response_model=Envelope[AIModelListResponse])
def list_ai_models(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AIGovernanceService(db).list_models(_ctx(request, current_user))
    return success_response(res.model_dump(mode="json"))


@ai_gov_router.post("/models/{model_id}/retire", response_model=Envelope[AIModelRead])
def retire_ai_model(
    request: Request,
    model_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AIGovernanceService(db).retire_model(_ctx(request, current_user), model_id)
    return success_response(res.model_dump(mode="json"))


@ai_gov_router.get("/metrics", response_model=Envelope[AIMetricsResponse])
def get_ai_metrics(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    period_days: Annotated[int, Query(ge=1, le=90)] = 7,
) -> dict[str, Any]:
    res = AIGovernanceService(db).get_metrics(
        _ctx(request, current_user), period_days=period_days
    )
    return success_response(res.model_dump(mode="json"))


@ai_gov_router.get("/evaluations", response_model=Envelope[list[AIEvaluationRead]])
def list_ai_evaluations(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    include_synthetic: Annotated[bool, Query()] = True,
) -> dict[str, Any]:
    items = AIGovernanceService(db).list_evaluations(
        _ctx(request, current_user), include_synthetic=include_synthetic
    )
    return success_response([item.model_dump(mode="json") for item in items])


@ai_gov_router.post(
    "/evaluations", response_model=Envelope[AIEvaluationRead], status_code=201
)
def create_ai_evaluation(
    request: Request,
    payload: AIEvaluationCreateRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AIGovernanceService(db).create_evaluation(_ctx(request, current_user), payload)
    return success_response(res.model_dump(mode="json"))
