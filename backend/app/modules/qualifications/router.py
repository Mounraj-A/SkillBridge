from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.ai.embeddings import encode_normalized_texts
from app.core.auth import CurrentUser, get_current_user, require_roles
from app.core.rate_limit import (
    enforce_match_rate_limit,
    enforce_trade_pack_import_rate_limit,
)
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.qualifications.matching.schemas import QualificationMatchRunResponse
from app.modules.qualifications.matching.service import MatchingService, SkillEmbedder
from app.modules.qualifications.pack_schemas import (
    SkillTaxonomyRead,
    TradePackImportResponse,
    TradePackRead,
)
from app.modules.qualifications.pack_service import TradePackService
from app.modules.qualifications.schemas import (
    EmbeddingStatusRead,
    QualificationDetail,
    QualificationImportResponse,
    QualificationSummary,
    QualificationVersionDetail,
    QualificationVersionUpdate,
    WorkerQualificationRead,
)
from app.modules.qualifications.service import (
    EmbeddingTaskDispatcher,
    QualificationService,
    default_embedding_dispatcher,
)
from app.modules.workers.service import RequestContext

qualifications_router = APIRouter(prefix="/qualifications", tags=["Qualifications"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


def get_embedding_dispatcher_dep() -> EmbeddingTaskDispatcher:
    """FastAPI dependency returning the qualification embedding Celery task dispatcher."""
    return default_embedding_dispatcher


def get_skill_embedder_dep() -> SkillEmbedder:
    """FastAPI dependency returning the shared 384-d Sentence-BERT skill embedder."""
    return encode_normalized_texts


@qualifications_router.post(
    "/match",
    dependencies=[Depends(enforce_match_rate_limit)],
    response_model=Envelope[QualificationMatchRunResponse],
)
def run_qualification_match(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    db: Annotated[Session, Depends(get_db)],
    embedder: Annotated[SkillEmbedder, Depends(get_skill_embedder_dep)],
    top_n: Annotated[int, Query(ge=1, le=20)] = 5,
    force: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    service = MatchingService(db)
    res = service.run_match_for_worker(
        _ctx(request, current_user),
        top_n=top_n,
        force=force,
        embedder=embedder,
    )
    return success_response(res.model_dump())


@qualifications_router.get(
    "/match/latest",
    response_model=Envelope[QualificationMatchRunResponse],
)
def get_latest_qualification_match(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER", "ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    worker_id: Annotated[int | None, Query()] = None,
) -> dict[str, Any]:
    service = MatchingService(db)
    res = service.get_latest_matches(_ctx(request, current_user), worker_id=worker_id)
    return success_response(res.model_dump())


@qualifications_router.get(
    "",
    response_model=Envelope[list[QualificationSummary] | list[WorkerQualificationRead]],
)
def list_qualifications(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = QualificationService(db)
    items = service.list_for_user(_ctx(request, current_user))
    return success_response([item.model_dump() for item in items])


@qualifications_router.post(
    "/trade-packs/import",
    dependencies=[Depends(enforce_trade_pack_import_rate_limit)],
    response_model=Envelope[TradePackImportResponse],
)
async def import_trade_pack(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    dispatcher: Annotated[EmbeddingTaskDispatcher, Depends(get_embedding_dispatcher_dep)],
    file: Annotated[UploadFile, File(...)],
    dry_run: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    content = await file.read()
    service = TradePackService(db, embedding_dispatcher=dispatcher)
    res = service.import_pack(
        _ctx(request, current_user),
        filename=file.filename,
        content=content,
        dry_run=dry_run,
    )
    return success_response(res.model_dump())


@qualifications_router.get(
    "/trade-packs",
    response_model=Envelope[list[TradePackRead]],
)
def list_trade_packs(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = TradePackService(db).list_packs(_ctx(request, current_user))
    return success_response([item.model_dump() for item in items])


@qualifications_router.get(
    "/taxonomies",
    response_model=Envelope[list[SkillTaxonomyRead]],
)
def list_skill_taxonomies(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN", "ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    items = TradePackService(db).list_taxonomies(_ctx(request, current_user))
    return success_response([item.model_dump() for item in items])


@qualifications_router.post(
    "/taxonomies/{taxonomy_id}/activate",
    response_model=Envelope[SkillTaxonomyRead],
)
def activate_skill_taxonomy(
    request: Request,
    taxonomy_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = TradePackService(db).activate_taxonomy(_ctx(request, current_user), taxonomy_id)
    return success_response(res.model_dump())


@qualifications_router.get(
    "/{qualification_id}",
    response_model=Envelope[QualificationDetail | WorkerQualificationRead],
)
def get_qualification_detail(
    request: Request,
    qualification_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = QualificationService(db)
    item = service.get_detail_for_user(_ctx(request, current_user), qualification_id)
    return success_response(item.model_dump())


@qualifications_router.post(
    "/import",
    status_code=status.HTTP_200_OK,
    response_model=Envelope[QualificationImportResponse],
)
async def import_qualification(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    dispatcher: Annotated[EmbeddingTaskDispatcher, Depends(get_embedding_dispatcher_dep)],
    file: Annotated[UploadFile, File(...)],
    dry_run: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    content = await file.read()
    service = QualificationService(db, dispatcher=dispatcher)
    res = service.import_qualification(
        _ctx(request, current_user),
        filename=file.filename,
        content=content,
        dry_run=dry_run,
    )
    return success_response(res.model_dump())


@qualifications_router.put(
    "/{qualification_id}/versions/{version_id}",
    response_model=Envelope[QualificationVersionDetail],
)
def update_qualification_version(
    request: Request,
    qualification_id: int,
    version_id: int,
    payload: QualificationVersionUpdate,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    dispatcher: Annotated[EmbeddingTaskDispatcher, Depends(get_embedding_dispatcher_dep)],
) -> dict[str, Any]:
    service = QualificationService(db, dispatcher=dispatcher)
    res = service.update_version(
        _ctx(request, current_user),
        qualification_id,
        version_id,
        payload,
    )
    return success_response(res.model_dump())


@qualifications_router.post(
    "/{qualification_id}/versions/{version_id}/activate",
    response_model=Envelope[QualificationVersionDetail],
)
def activate_qualification_version(
    request: Request,
    qualification_id: int,
    version_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = QualificationService(db)
    res = service.activate_version(_ctx(request, current_user), qualification_id, version_id)
    return success_response(res.model_dump())


@qualifications_router.post(
    "/{qualification_id}/versions/{version_id}/retire",
    response_model=Envelope[QualificationVersionDetail],
)
def retire_qualification_version(
    request: Request,
    qualification_id: int,
    version_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = QualificationService(db)
    res = service.retire_version(_ctx(request, current_user), qualification_id, version_id)
    return success_response(res.model_dump())


@qualifications_router.get(
    "/{qualification_id}/versions/{version_id}/embedding-status",
    response_model=Envelope[EmbeddingStatusRead],
)
def get_version_embedding_status(
    qualification_id: int,
    version_id: int,
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN", "ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    service = QualificationService(db)
    res = service.get_embedding_status(qualification_id, version_id)
    return success_response(res.model_dump())


@qualifications_router.post(
    "/{qualification_id}/versions/{version_id}/embeddings/retry",
    response_model=Envelope[EmbeddingStatusRead],
)
def retry_version_embeddings(
    request: Request,
    qualification_id: int,
    version_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    dispatcher: Annotated[EmbeddingTaskDispatcher, Depends(get_embedding_dispatcher_dep)],
) -> dict[str, Any]:
    service = QualificationService(db, dispatcher=dispatcher)
    res = service.retry_embeddings(_ctx(request, current_user), qualification_id, version_id)
    return success_response(res.model_dump())
