from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, File, Form, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.core.auth import CurrentUser, get_current_user, require_roles
from app.core.responses import Envelope, success_response
from app.core.storage import ObjectStorage, get_object_storage
from app.db.session import get_db
from app.modules.assessments.schemas import NotificationRead, WorkerAssessmentRead
from app.modules.assessments.service import AssessmentService
from app.modules.qualifications.matching.schemas import (
    WorkerChoiceCreateRequest,
    WorkerQualificationChoiceRead,
    WorkerReviewRequestBody,
)
from app.modules.qualifications.matching.service import MatchingService
from app.modules.workers.schemas import (
    ConsentCreate,
    ConsentRead,
    ConsentsOverview,
    DeletionRequestCreate,
    DeletionRequestRead,
    WorkerDataExport,
    WorkerDocumentRead,
    WorkerProfileRead,
    WorkerProfileUpdate,
    WorkerSkillRead,
    WorkerSkillsPutRequest,
    WorkExperienceCreate,
    WorkExperienceRead,
    WorkExperienceUpdate,
)
from app.modules.workers.service import RequestContext, WorkerService

workers_router = APIRouter(prefix="/workers", tags=["Workers"])
consents_router = APIRouter(prefix="/consents", tags=["Consents"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


@workers_router.get("/me", response_model=Envelope[WorkerProfileRead])
def get_my_profile(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    profile = service.get_my_profile(_ctx(request, current_user))
    return success_response(profile.model_dump())


@workers_router.put("/me", response_model=Envelope[WorkerProfileRead])
def update_my_profile(
    request: Request,
    payload: WorkerProfileUpdate,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    profile = service.update_my_profile(_ctx(request, current_user), payload)
    return success_response(profile.model_dump())


@workers_router.get("/me/experience", response_model=Envelope[list[WorkExperienceRead]])
def list_my_experiences(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    items = service.list_my_experiences(_ctx(request, current_user))
    return success_response([item.model_dump() for item in items])


@workers_router.post(
    "/me/experience",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[WorkExperienceRead],
)
def create_my_experience(
    request: Request,
    payload: WorkExperienceCreate,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    created = service.create_my_experience(_ctx(request, current_user), payload)
    return success_response(created.model_dump())


@workers_router.put("/me/experience/{exp_id}", response_model=Envelope[WorkExperienceRead])
def update_my_experience(
    request: Request,
    exp_id: int,
    payload: WorkExperienceUpdate,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    updated = service.update_my_experience(_ctx(request, current_user), exp_id, payload)
    return success_response(updated.model_dump())


@workers_router.get("/me/documents", response_model=Envelope[list[WorkerDocumentRead]])
def list_my_documents(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    docs = service.list_my_documents(_ctx(request, current_user))
    return success_response([doc.model_dump() for doc in docs])


@workers_router.post(
    "/me/documents",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[WorkerDocumentRead],
)
async def upload_my_document(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
    file: Annotated[UploadFile, File(...)],
    doc_type: Annotated[str, Form()] = "OTHER",
) -> dict[str, Any]:
    content = await file.read()
    service = WorkerService(db, storage=storage)
    doc = service.upload_my_document(
        _ctx(request, current_user),
        doc_type=doc_type,
        filename=file.filename,
        declared_content_type=file.content_type,
        content=content,
    )
    return success_response(doc.model_dump())


@workers_router.get("/me/skills", response_model=Envelope[list[WorkerSkillRead]])
def list_my_skills(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    skills = service.list_my_skills(_ctx(request, current_user))
    return success_response([s.model_dump() for s in skills])


@workers_router.put("/me/skills", response_model=Envelope[list[WorkerSkillRead]])
def put_my_skills(
    request: Request,
    payload: WorkerSkillsPutRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    skills = service.put_my_skills(_ctx(request, current_user), payload.skills)
    return success_response([s.model_dump() for s in skills])


@workers_router.get("/me/export", response_model=Envelope[WorkerDataExport])
def export_my_data(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    exported = service.export_my_data(_ctx(request, current_user))
    return success_response(exported.model_dump())


@workers_router.delete(
    "/me",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Envelope[DeletionRequestRead],
)
def request_my_deletion(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[DeletionRequestCreate | None, Body()] = None,
) -> dict[str, Any]:
    service = WorkerService(db)
    req = service.request_deletion(
        _ctx(request, current_user),
        reason=payload.reason if payload else None,
    )
    return success_response(req.model_dump())


@workers_router.get(
    "/me/qualification-choice",
    response_model=Envelope[WorkerQualificationChoiceRead | None],
)
def get_my_qualification_choice(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = MatchingService(db)
    choice = service.get_my_choice(_ctx(request, current_user))
    return success_response(choice.model_dump() if choice is not None else None)


@workers_router.post(
    "/me/qualification-choice",
    response_model=Envelope[WorkerQualificationChoiceRead],
)
def choose_qualification(
    request: Request,
    payload: WorkerChoiceCreateRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = MatchingService(db)
    choice = service.choose_qualification(_ctx(request, current_user), payload)
    return success_response(choice.model_dump())


@workers_router.post(
    "/me/qualification-choice/request-review",
    response_model=Envelope[WorkerQualificationChoiceRead],
)
def request_qualification_review(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[WorkerReviewRequestBody | None, Body()] = None,
) -> dict[str, Any]:
    service = MatchingService(db)
    choice = service.request_review(_ctx(request, current_user), payload)
    return success_response(choice.model_dump())


@workers_router.get(
    "/me/assessments",
    response_model=Envelope[list[WorkerAssessmentRead]],
)
def list_my_assessments(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = AssessmentService(db).list_for_worker(_ctx(request, current_user))
    return success_response([item.model_dump() for item in items])


@workers_router.get(
    "/me/notifications",
    response_model=Envelope[list[NotificationRead]],
)
def list_my_notifications(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = AssessmentService(db).list_notifications_for_user(_ctx(request, current_user))
    return success_response([item.model_dump() for item in items])


@workers_router.post(
    "/me/notifications/{notification_id}/read",
    response_model=Envelope[NotificationRead],
)
def mark_my_notification_read(
    request: Request,
    notification_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    notif = AssessmentService(db).mark_notification_read(
        _ctx(request, current_user), notification_id
    )
    return success_response(notif.model_dump())


@workers_router.get("/{worker_id}", response_model=Envelope[WorkerProfileRead])
def get_worker_profile(
    request: Request,
    worker_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER", "ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    profile = service.get_worker_profile_for_actor(_ctx(request, current_user), worker_id)
    return success_response(profile.model_dump())


@consents_router.get("", response_model=Envelope[ConsentsOverview])
def get_my_consents(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    overview = service.get_my_consents(_ctx(request, current_user))
    return success_response(overview.model_dump())


@consents_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[ConsentRead],
)
def post_my_consent(
    request: Request,
    payload: ConsentCreate,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = WorkerService(db)
    record = service.record_consent(_ctx(request, current_user), payload)
    return success_response(record.model_dump())
