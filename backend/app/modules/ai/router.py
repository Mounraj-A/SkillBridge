from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.ai.skill_extraction.base import SkillExtractionProvider
from app.ai.skill_extraction.sbert_extractor import get_skill_extractor
from app.core.auth import CurrentUser, get_current_user, require_roles
from app.core.responses import Envelope, success_response
from app.core.storage import ObjectStorage, get_object_storage
from app.db.session import get_db
from app.modules.ai.schemas import (
    AITaskRead,
    ExtractSkillsRequest,
    ExtractSkillsResponse,
    TranscribeEnqueueResponse,
)
from app.modules.ai.service import AIService
from app.modules.workers.service import RequestContext

ai_router = APIRouter(prefix="/ai", tags=["AI"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


def get_extractor_dep() -> SkillExtractionProvider:
    """FastAPI dependency returning the active skill extraction provider."""
    return get_skill_extractor()


@ai_router.post("/extract-skills", response_model=Envelope[ExtractSkillsResponse])
def extract_skills(
    request: Request,
    payload: ExtractSkillsRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER", "ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    extractor: Annotated[SkillExtractionProvider, Depends(get_extractor_dep)],
) -> dict[str, Any]:
    service = AIService(db, extractor=extractor)
    result = service.extract_skills(_ctx(request, current_user), payload)
    return success_response(result.model_dump())


@ai_router.post(
    "/transcribe",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Envelope[TranscribeEnqueueResponse],
)
async def transcribe_audio(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER", "ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
    file: Annotated[UploadFile, File(...)],
    language: Annotated[str | None, Form()] = None,
) -> dict[str, Any]:
    content = await file.read()
    service = AIService(db, storage=storage)
    queued = service.enqueue_transcription(
        _ctx(request, current_user),
        filename=file.filename,
        declared_content_type=file.content_type,
        content=content,
        language=language,
    )
    return success_response(queued.model_dump())


@ai_router.get("/tasks/{task_id}", response_model=Envelope[AITaskRead])
def get_ai_task(
    request: Request,
    task_id: str,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = AIService(db)
    task = service.get_task_status(_ctx(request, current_user), task_id)
    return success_response(task.model_dump())
