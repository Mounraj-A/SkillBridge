from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.core.auth import CurrentUser, require_roles
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.assessors.schemas import (
    AssessorAvailabilityRead,
    AssessorCreateRequest,
    AssessorCredentialRead,
    AssessorProfileRead,
    AssessorUpdateRequest,
    AvailabilityCreateRequest,
    CredentialCreateRequest,
    CredentialVerifyRequest,
)
from app.modules.assessors.service import AssessorService
from app.modules.workers.service import RequestContext

admin_assessors_router = APIRouter(prefix="/admin/assessors", tags=["Admin Assessors"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


@admin_assessors_router.get("", response_model=Envelope[list[AssessorProfileRead]])
def list_assessors(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = AssessorService(db).list_assessors()
    return success_response([item.model_dump() for item in items])


@admin_assessors_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[AssessorProfileRead],
)
def create_assessor(
    request: Request,
    payload: AssessorCreateRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    created = AssessorService(db).create_assessor(_ctx(request, admin_user), payload)
    return success_response(created.model_dump())


@admin_assessors_router.patch(
    "/{assessor_id}",
    response_model=Envelope[AssessorProfileRead],
)
def update_assessor(
    request: Request,
    assessor_id: int,
    payload: AssessorUpdateRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    updated = AssessorService(db).update_assessor(
        _ctx(request, admin_user), assessor_id, payload
    )
    return success_response(updated.model_dump())


@admin_assessors_router.post(
    "/{assessor_id}/credentials",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[AssessorCredentialRead],
)
def add_assessor_credential(
    request: Request,
    assessor_id: int,
    payload: CredentialCreateRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    cred = AssessorService(db).add_credential(_ctx(request, admin_user), assessor_id, payload)
    return success_response(cred.model_dump())


@admin_assessors_router.post(
    "/{assessor_id}/credentials/{cred_id}/verify",
    response_model=Envelope[AssessorCredentialRead],
)
def verify_assessor_credential(
    request: Request,
    assessor_id: int,
    cred_id: int,
    payload: CredentialVerifyRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    cred = AssessorService(db).verify_credential(
        _ctx(request, admin_user), assessor_id, cred_id, payload
    )
    return success_response(cred.model_dump())


@admin_assessors_router.get(
    "/{assessor_id}/availability",
    response_model=Envelope[list[AssessorAvailabilityRead]],
)
def list_assessor_availability(
    assessor_id: int,
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    slots = AssessorService(db).list_availability(assessor_id)
    return success_response([s.model_dump() for s in slots])


@admin_assessors_router.post(
    "/{assessor_id}/availability",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[AssessorAvailabilityRead],
)
def add_assessor_availability(
    request: Request,
    assessor_id: int,
    payload: AvailabilityCreateRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    slot = AssessorService(db).add_availability(_ctx(request, admin_user), assessor_id, payload)
    return success_response(slot.model_dump())
