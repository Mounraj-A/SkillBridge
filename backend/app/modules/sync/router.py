"""FastAPI routes for P22 offline sync push, pull, conflict resolution, and admin oversight."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import PayloadTooLargeError
from app.core.rate_limit import (
    enforce_sync_pull_rate_limit,
    enforce_sync_push_rate_limit,
)
from app.core.rbac import CurrentUser, require_roles
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.sync.schemas import (
    SyncBatchAdminRead,
    SyncConflictAdminRead,
    SyncConflictAssessorRead,
    SyncConflictResolveRequest,
    SyncConflictResolveResponse,
    SyncPullResponse,
    SyncPushRequest,
    SyncPushResponse,
)
from app.modules.sync.service import SyncService
from app.modules.workers.service import RequestContext

sync_router = APIRouter(prefix="/sync", tags=["Sync"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    return RequestContext(
        user=user,
        ip=request.client.host if request.client else None,
        device=request.headers.get("User-Agent"),
    )


async def _enforce_sync_payload_size(request: Request) -> None:
    raw = await request.body()
    if len(raw) > settings.SYNC_MAX_BATCH_PAYLOAD_BYTES:
        raise PayloadTooLargeError(
            f"Sync push payload exceeds maximum of {settings.SYNC_MAX_BATCH_PAYLOAD_BYTES} bytes."
        )


@sync_router.post(
    "/push",
    response_model=Envelope[SyncPushResponse],
    dependencies=[
        Depends(_enforce_sync_payload_size),
        Depends(enforce_sync_push_rate_limit),
    ],
)
def push_sync_batch(
    request: Request,
    payload: SyncPushRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = SyncService(db).push_batch(_ctx(request, current_user), payload)
    return success_response(res.model_dump())


@sync_router.get(
    "/pull/{assignment_id}",
    response_model=Envelope[SyncPullResponse],
    dependencies=[Depends(enforce_sync_pull_rate_limit)],
)
def pull_sync_assignment(
    request: Request,
    response: Response,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
) -> dict[str, Any] | Response:
    pulled = SyncService(db).pull_assignment(_ctx(request, current_user), assignment_id)
    if if_none_match is not None and if_none_match.strip() == pulled.etag:
        return Response(
            status_code=status.HTTP_304_NOT_MODIFIED,
            headers={
                "ETag": pulled.etag,
                "Cache-Control": "no-store",
            },
        )
    response.headers["ETag"] = pulled.etag
    response.headers["Cache-Control"] = "no-store"
    return success_response(pulled.model_dump())


@sync_router.get(
    "/conflicts",
    response_model=Envelope[list[SyncConflictAssessorRead] | list[SyncConflictAdminRead]],
)
def list_sync_conflicts(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    assignment_id: int | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
) -> dict[str, Any]:
    items = SyncService(db).list_conflicts(
        _ctx(request, current_user),
        assignment_id=assignment_id,
        status_filter=status_filter,
    )
    return success_response([item.model_dump() for item in items])


@sync_router.post(
    "/conflicts/{conflict_id}/resolve",
    response_model=Envelope[SyncConflictResolveResponse],
)
def resolve_sync_conflict(
    request: Request,
    conflict_id: int,
    payload: SyncConflictResolveRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = SyncService(db).resolve_conflict(_ctx(request, current_user), conflict_id, payload)
    return success_response(res.model_dump())


@sync_router.get(
    "/admin/batches",
    response_model=Envelope[list[SyncBatchAdminRead]],
)
def list_admin_sync_batches(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    assignment_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    items = SyncService(db).list_admin_batches(
        _ctx(request, current_user),
        assignment_id=assignment_id,
        limit=limit,
    )
    return success_response([item.model_dump() for item in items])
