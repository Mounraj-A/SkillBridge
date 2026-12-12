"""FastAPI routes for P25 read-only Audit Log Viewer & Chain Verification (ADMIN only)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.rate_limit import enforce_analytics_rate_limit, enforce_audit_verify_rate_limit
from app.core.rbac import CurrentUser, require_roles
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.governance.audit_service import (
    AuditChainVerifyRequest,
    AuditChainVerifyResponse,
    AuditViewerPageResponse,
    AuditViewerService,
)
from app.modules.workers.service import RequestContext

router = APIRouter(prefix="/admin/audit", tags=["admin-audit"])


def _ctx(request: Request, current_user: CurrentUser) -> RequestContext:
    return RequestContext(
        user=current_user,
        ip=request.client.host if request.client else None,
        device=request.headers.get("User-Agent"),
    )


@router.get(
    "",
    response_model=Envelope[AuditViewerPageResponse],
    dependencies=[Depends(enforce_analytics_rate_limit)],
)
def get_admin_audit_logs(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    action: Annotated[str | None, Query(max_length=128)] = None,
    entity: Annotated[str | None, Query(max_length=128)] = None,
    actor_role: Annotated[str | None, Query(max_length=32)] = None,
    date_from: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    date_to: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    entity_id: Annotated[str | None, Query(max_length=128)] = None,
    cursor_id: Annotated[int | None, Query(ge=1)] = None,
    direction: Annotated[Literal["older", "newer"], Query()] = "older",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    res = AuditViewerService(db).list_audit_events(
        _ctx(request, current_user),
        action=action,
        entity=entity,
        actor_role=actor_role,
        date_from=date_from,
        date_to=date_to,
        entity_id=entity_id,
        cursor_id=cursor_id,
        direction=direction,
        limit=limit,
    )
    return success_response(res.model_dump(mode="json"))


@router.get(
    "/export",
    dependencies=[Depends(enforce_analytics_rate_limit)],
)
def export_admin_audit_logs(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    format: Annotated[str, Query(pattern="^(csv|json)$")] = "csv",
    action: Annotated[str | None, Query(max_length=128)] = None,
    entity: Annotated[str | None, Query(max_length=128)] = None,
    actor_role: Annotated[str | None, Query(max_length=32)] = None,
    date_from: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    date_to: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    entity_id: Annotated[str | None, Query(max_length=128)] = None,
) -> Response:
    body, media_type = AuditViewerService(db).export_audit_events(
        _ctx(request, current_user),
        fmt=format,
        action=action,
        entity=entity,
        actor_role=actor_role,
        date_from=date_from,
        date_to=date_to,
        entity_id=entity_id,
    )
    ext = "json" if format == "json" else "csv"
    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="skillbridge-audit.{ext}"',
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/verify-chain",
    response_model=Envelope[AuditChainVerifyResponse],
    dependencies=[Depends(enforce_audit_verify_rate_limit)],
)
def verify_audit_chain(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    payload: AuditChainVerifyRequest | None = None,
) -> dict[str, Any]:
    req = payload or AuditChainVerifyRequest()
    res = AuditViewerService(db).verify_chain_range(_ctx(request, current_user), req)
    return success_response(res.model_dump(mode="json"))
