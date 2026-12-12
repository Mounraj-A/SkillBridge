from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.auth import CurrentUser, require_roles
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.admin.schemas import (
    AdminDashboardKPIs,
    AdminRoleUpdateRequest,
    AdminUserRead,
)
from app.modules.admin.service import AdminService
from app.modules.workers.service import RequestContext

admin_router = APIRouter(prefix="/admin", tags=["Admin Management"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


@admin_router.get("/dashboard", response_model=Envelope[AdminDashboardKPIs])
def get_admin_dashboard(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    kpis = AdminService(db).get_dashboard_kpis()
    return success_response(kpis.model_dump())


@admin_router.get("/users", response_model=Envelope[list[AdminUserRead]])
def list_admin_users(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    search: Annotated[str | None, Query()] = None,
    role: Annotated[str | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> dict[str, Any]:
    users = AdminService(db).list_users(
        search=search, role=role, status_filter=status_filter
    )
    return success_response([u.model_dump() for u in users])


@admin_router.post("/users/{user_id}/activate", response_model=Envelope[AdminUserRead])
def activate_admin_user(
    request: Request,
    user_id: int,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AdminService(db).activate_user(_ctx(request, admin_user), user_id)
    return success_response(res.model_dump())


@admin_router.post("/users/{user_id}/deactivate", response_model=Envelope[AdminUserRead])
def deactivate_admin_user(
    request: Request,
    user_id: int,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AdminService(db).deactivate_user(_ctx(request, admin_user), user_id)
    return success_response(res.model_dump())


@admin_router.patch("/users/{user_id}/role", response_model=Envelope[AdminUserRead])
def change_admin_user_role(
    request: Request,
    user_id: int,
    payload: AdminRoleUpdateRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AdminService(db).change_user_role(
        _ctx(request, admin_user), user_id, payload.role
    )
    return success_response(res.model_dump())
