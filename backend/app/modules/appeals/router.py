from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.rate_limit import enforce_appeal_create_rate_limit
from app.core.rbac import CurrentUser, get_current_user, require_roles
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.appeals.schemas import (
    AppealCloseRequest,
    AppealCreateRequest,
    AppealInternalNoteRequest,
    AppealRespondRequest,
    AppealStartReviewRequest,
    AppealWithdrawRequest,
    HandlerAppealRead,
    WorkerAppealRead,
)
from app.modules.appeals.service import AppealService
from app.modules.workers.service import RequestContext

worker_appeals_router = APIRouter(prefix="/workers/me/appeals", tags=["Worker Appeals"])
appeals_handler_router = APIRouter(prefix="/appeals", tags=["Appeals Management"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    return RequestContext(
        user=user,
        ip=request.client.host if request.client else None,
        device=request.headers.get("User-Agent"),
    )


@worker_appeals_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[WorkerAppealRead],
    dependencies=[Depends(enforce_appeal_create_rate_limit)],
)
def create_my_appeal(
    request: Request,
    payload: AppealCreateRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AppealService(db).create_appeal(_ctx(request, current_user), payload)
    return success_response(res.model_dump())


@worker_appeals_router.get("", response_model=Envelope[list[WorkerAppealRead]])
def list_my_appeals(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = AppealService(db).list_worker_appeals(_ctx(request, current_user))
    return success_response([i.model_dump() for i in items])


@worker_appeals_router.post(
    "/{appeal_id}/withdraw", response_model=Envelope[WorkerAppealRead]
)
def withdraw_my_appeal(
    request: Request,
    appeal_id: int,
    payload: AppealWithdrawRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AppealService(db).withdraw_worker_appeal(
        _ctx(request, current_user), appeal_id, payload
    )
    return success_response(res.model_dump())


@appeals_handler_router.get("", response_model=Envelope[list[HandlerAppealRead]])
def list_appeals_for_handlers(
    request: Request,
    current_user: Annotated[
        CurrentUser,
        Depends(require_roles("ADMIN", "AWARDING_REVIEWER", "ASSESSOR")),
    ],
    db: Annotated[Session, Depends(get_db)],
    status_filter: Annotated[str | None, Query()] = None,
    subject_type: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    items = AppealService(db).list_appeals_handler(
        _ctx(request, current_user),
        status_filter=status_filter,
        subject_type=subject_type,
    )
    return success_response([i.model_dump() for i in items])


@appeals_handler_router.get("/{appeal_id}", response_model=Envelope[HandlerAppealRead])
def get_appeal_for_handlers(
    request: Request,
    appeal_id: int,
    current_user: Annotated[
        CurrentUser,
        Depends(require_roles("ADMIN", "AWARDING_REVIEWER", "ASSESSOR")),
    ],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AppealService(db).get_appeal_handler(_ctx(request, current_user), appeal_id)
    return success_response(res.model_dump())


@appeals_handler_router.post(
    "/{appeal_id}/start-review", response_model=Envelope[HandlerAppealRead]
)
def start_appeal_review(
    request: Request,
    appeal_id: int,
    payload: AppealStartReviewRequest,
    current_user: Annotated[
        CurrentUser,
        Depends(require_roles("ADMIN", "AWARDING_REVIEWER", "ASSESSOR")),
    ],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AppealService(db).start_review(_ctx(request, current_user), appeal_id, payload)
    return success_response(res.model_dump())


@appeals_handler_router.post(
    "/{appeal_id}/internal-note", response_model=Envelope[HandlerAppealRead]
)
def add_appeal_internal_note(
    request: Request,
    appeal_id: int,
    payload: AppealInternalNoteRequest,
    current_user: Annotated[
        CurrentUser,
        Depends(require_roles("ADMIN", "AWARDING_REVIEWER", "ASSESSOR")),
    ],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AppealService(db).add_internal_note(
        _ctx(request, current_user), appeal_id, payload
    )
    return success_response(res.model_dump())


@appeals_handler_router.post(
    "/{appeal_id}/respond", response_model=Envelope[HandlerAppealRead]
)
def respond_to_appeal(
    request: Request,
    appeal_id: int,
    payload: AppealRespondRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AppealService(db).respond_to_appeal(
        _ctx(request, current_user), appeal_id, payload
    )
    return success_response(res.model_dump())


@appeals_handler_router.post(
    "/{appeal_id}/close", response_model=Envelope[HandlerAppealRead]
)
def close_appeal(
    request: Request,
    appeal_id: int,
    payload: AppealCloseRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AppealService(db).close_appeal(
        _ctx(request, current_user), appeal_id, payload
    )
    return success_response(res.model_dump())
