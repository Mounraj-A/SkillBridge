import asyncio
import hashlib
import json
import tempfile
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal, cast

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.auth import CurrentUser, get_current_user, require_roles
from app.core.config import settings
from app.core.exceptions import (
    AppError,
    PayloadTooLargeError,
    RateLimitError,
    UnauthorizedError,
)
from app.core.rate_limit import (
    enforce_evidence_list_rate_limit,
    enforce_evidence_part_rate_limit,
    enforce_evidence_stream_url_rate_limit,
)
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.evidence.schemas import (
    AdminEvidenceListResponse,
    AdminRejectedMissingResponse,
    EvidenceAccessLogRead,
    EvidenceCommentCreateRequest,
    EvidenceCommentRead,
    EvidenceCompletenessResponse,
    EvidenceHistoryResponse,
    EvidenceIntegrityFlagRead,
    EvidenceRead,
    EvidenceReplaceRequest,
    EvidenceRetentionSettingRead,
    EvidenceRetentionUpdateRequest,
    EvidenceSegmentCreateRequest,
    EvidenceSegmentRead,
    EvidenceStreamUrlResponse,
    EvidenceUploadInitRequest,
    EvidenceVerifyRequest,
    EvidenceVerifyResponse,
    PartUploadResponse,
    ProcessingFailureRead,
    ReprocessResponse,
    SSETicketResponse,
    UploadCompleteResponse,
    UploadInitResponse,
    UploadSessionRead,
)
from app.modules.evidence.service import EvidenceService
from app.modules.workers.service import RequestContext

evidence_router = APIRouter(prefix="/evidence", tags=["Evidence"])
assessments_evidence_router = APIRouter(prefix="/assessments", tags=["Evidence"])
admin_evidence_router = APIRouter(prefix="/admin/evidence", tags=["Admin Management"])


def _ctx(request: Request, user: CurrentUser) -> RequestContext:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return RequestContext(user=user, ip=ip, device=device)


@evidence_router.post(
    "/uploads",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[UploadInitResponse],
)
def init_evidence_upload(
    request: Request,
    payload: EvidenceUploadInitRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).init_upload(_ctx(request, current_user), payload)
    return success_response(res.model_dump())


@evidence_router.get(
    "/uploads/{sid}",
    response_model=Envelope[UploadSessionRead],
)
def get_upload_session_status(
    request: Request,
    sid: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).get_upload_session(_ctx(request, current_user), sid)
    return success_response(res.model_dump())


@evidence_router.put(
    "/uploads/{sid}/parts/{part_number}",
    response_model=Envelope[PartUploadResponse],
    dependencies=[Depends(enforce_evidence_part_rate_limit)],
)
async def upload_evidence_part(
    request: Request,
    sid: uuid.UUID,
    part_number: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    ctx = _ctx(request, current_user)
    service = EvidenceService(db)
    session_id, expected_size, staging_key = service.prepare_part_upload(
        ctx=ctx,
        sid=sid,
        part_number=part_number,
        raw_content_length=request.headers.get("content-length"),
    )

    expected_part_sha = request.headers.get("x-part-sha256")
    with tempfile.SpooledTemporaryFile(max_size=262144) as tmp_part:
        bytes_read = 0
        hasher = hashlib.sha256()
        async for chunk in request.stream():
            if not chunk:
                continue
            bytes_read += len(chunk)
            if bytes_read > expected_size:
                raise PayloadTooLargeError(
                    f"Streamed part body exceeds expected size ({expected_size} bytes)."
                )
            hasher.update(chunk)
            tmp_part.write(chunk)

        if bytes_read != expected_size:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Streamed part size ({bytes_read}) does not match expected size "
                f"({expected_size} bytes).",
            )

        actual_sha = hasher.hexdigest()
        if expected_part_sha is not None and expected_part_sha.strip().lower() != actual_sha:
            raise AppError(422, "CHECKSUM_MISMATCH", "Part X-Part-SHA256 checksum mismatch.")

        await run_in_threadpool(
            service.storage.upload_stream,
            key=staging_key,
            fileobj=tmp_part,
            size_bytes=bytes_read,
            content_type="application/octet-stream",
        )

    res = service.record_part_uploaded(
        ctx=ctx,
        sid=session_id,
        part_number=part_number,
        size_bytes=bytes_read,
        part_sha256=actual_sha,
    )
    return success_response(res.model_dump())


@evidence_router.post(
    "/uploads/{sid}/complete",
    response_model=Envelope[UploadCompleteResponse],
)
def complete_evidence_upload(
    request: Request,
    sid: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).complete_upload(_ctx(request, current_user), sid)
    return success_response(res.model_dump())


@evidence_router.post(
    "/events/ticket",
    response_model=Envelope[SSETicketResponse],
)
def issue_evidence_sse_ticket(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).create_sse_ticket(_ctx(request, current_user))
    return success_response(res.model_dump())


@evidence_router.get("/events")
async def stream_evidence_events(
    request: Request,
    ticket: Annotated[str, Query(min_length=8, max_length=256)],
) -> StreamingResponse:
    """
    Async SSE stream authenticated via a single-use short-lived Redis ticket.

    Holds NO database connection while streaming, caps concurrent streams per user,
    emits heartbeats, filters events by assessor ownership without PII, and enforces
    a bounded stream lifetime so clients reconnect with a fresh ticket.
    """
    async_redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    raw_ticket = await async_redis.getdel(f"sse:ticket:{ticket}")
    if raw_ticket is None:
        await async_redis.aclose()
        raise UnauthorizedError("Invalid or expired stream ticket.")

    try:
        ticket_data = json.loads(raw_ticket)
        user_id = int(ticket_data["user_id"])
        role = str(ticket_data["role"])
        assessor_id = ticket_data.get("assessor_id")
    except (ValueError, KeyError, TypeError) as exc:
        await async_redis.aclose()
        raise UnauthorizedError("Malformed stream ticket.") from exc

    active_key = f"sse:active_streams:{user_id}"
    active_count = await async_redis.incr(active_key)
    await async_redis.expire(active_key, int(settings.SSE_MAX_DURATION_SECONDS) + 30)
    if active_count > settings.SSE_MAX_STREAMS_PER_USER:
        await async_redis.decr(active_key)
        await async_redis.aclose()
        raise RateLimitError("Too many concurrent evidence status streams.")

    max_duration = float(settings.SSE_MAX_DURATION_SECONDS)
    heartbeat_interval = float(settings.SSE_HEARTBEAT_SECONDS)

    async def _event_stream() -> AsyncIterator[str]:
        pubsub = async_redis.pubsub()
        try:
            await pubsub.subscribe(settings.SSE_REDIS_CHANNEL)
            yield 'event: connected\ndata: {"status":"listening"}\n\n'
            loop = asyncio.get_running_loop()
            deadline = loop.time() + max_duration
            last_beat = loop.time()

            while True:
                now_t = loop.time()
                if now_t >= deadline:
                    yield 'event: reconnect\ndata: {"reason":"stream_lifetime_expired"}\n\n'
                    break
                if await request.is_disconnected():
                    break

                poll_timeout = min(1.0, max(0.05, deadline - now_t))
                msg = await pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=poll_timeout
                )
                if msg is not None and msg.get("type") == "message":
                    try:
                        event = json.loads(str(msg["data"]))
                    except (ValueError, TypeError):
                        continue
                    if role == "ASSESSOR" and event.get("assessor_id") != assessor_id:
                        continue
                    public_payload = {
                        "evidence_id": event.get("evidence_id"),
                        "assignment_id": event.get("assignment_id"),
                        "status": event.get("status"),
                        "reason_code": event.get("reason_code"),
                    }
                    yield f"event: evidence_status\ndata: {json.dumps(public_payload)}\n\n"
                    last_beat = loop.time()
                elif loop.time() - last_beat >= heartbeat_interval:
                    yield ": heartbeat\n\n"
                    last_beat = loop.time()
        finally:
            try:
                await pubsub.unsubscribe(settings.SSE_REDIS_CHANNEL)
                await cast(Any, pubsub).aclose()
            finally:
                try:
                    remaining = await async_redis.decr(active_key)
                    if remaining <= 0:
                        await async_redis.delete(active_key)
                finally:
                    await async_redis.aclose()

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@evidence_router.post(
    "/{evidence_id}/replace",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[UploadInitResponse],
)
def replace_evidence(
    request: Request,
    evidence_id: int,
    payload: EvidenceReplaceRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).replace_evidence(_ctx(request, current_user), evidence_id, payload)
    return success_response(res.model_dump())


@evidence_router.get(
    "/{evidence_id}",
    response_model=Envelope[EvidenceRead],
)
def get_evidence_metadata(
    request: Request,
    evidence_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).get_evidence(_ctx(request, current_user), evidence_id)
    return success_response(res.model_dump())


@evidence_router.get(
    "/{evidence_id}/stream-url",
    response_model=Envelope[EvidenceStreamUrlResponse],
    dependencies=[Depends(enforce_evidence_stream_url_rate_limit)],
)
def get_evidence_stream_url(
    request: Request,
    evidence_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    variant: Annotated[Literal["playback", "original", "thumbnail"], Query()] = "playback",
    index: Annotated[int, Query(ge=0, le=10)] = 0,
) -> dict[str, Any]:
    res = EvidenceService(db).get_stream_url(
        _ctx(request, current_user),
        evidence_id,
        variant=variant,
        thumb_index=index,
    )
    return success_response(res.model_dump())


@evidence_router.get(
    "/{evidence_id}/access-log",
    response_model=Envelope[list[EvidenceAccessLogRead]],
)
def get_evidence_access_log(
    request: Request,
    evidence_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    rows = EvidenceService(db).get_access_log(_ctx(request, current_user), evidence_id)
    return success_response([row.model_dump() for row in rows])


@assessments_evidence_router.get(
    "/{assignment_id}/evidence",
    response_model=Envelope[list[EvidenceRead]],
    dependencies=[Depends(enforce_evidence_list_rate_limit)],
)
def list_assessment_evidence(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    criterion_id: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    rows = EvidenceService(db).list_assignment_evidence(
        _ctx(request, current_user),
        assignment_id,
        criterion_id=criterion_id,
        limit=limit,
        offset=offset,
    )
    return success_response([row.model_dump() for row in rows])


@assessments_evidence_router.get(
    "/{assignment_id}/evidence-completeness",
    response_model=Envelope[EvidenceCompletenessResponse],
)
def get_assessment_evidence_completeness(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).get_assessment_completeness(
        _ctx(request, current_user), assignment_id
    )
    return success_response(res.model_dump())


@admin_evidence_router.get(
    "/processing-failures",
    response_model=Envelope[list[ProcessingFailureRead]],
)
def list_evidence_processing_failures(
    request: Request,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    rows = EvidenceService(db).list_processing_failures(
        _ctx(request, admin_user), limit=limit, offset=offset
    )
    return success_response([r.model_dump() for r in rows])


@admin_evidence_router.post(
    "/{evidence_id}/reprocess",
    response_model=Envelope[ReprocessResponse],
)
def reprocess_failed_evidence(
    request: Request,
    evidence_id: int,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).reprocess_evidence(_ctx(request, admin_user), evidence_id)
    return success_response(res.model_dump())


@evidence_router.post(
    "/{evidence_id}/verify",
    response_model=Envelope[EvidenceVerifyResponse],
)
def verify_evidence_item(
    request: Request,
    evidence_id: int,
    payload: EvidenceVerifyRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).verify_evidence(_ctx(request, current_user), evidence_id, payload)
    return success_response(res.model_dump())


@evidence_router.get(
    "/{evidence_id}/segments",
    response_model=Envelope[list[EvidenceSegmentRead]],
    dependencies=[Depends(enforce_evidence_list_rate_limit)],
)
def list_evidence_segments(
    request: Request,
    evidence_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    include_deleted: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    rows = EvidenceService(db).list_segments(
        _ctx(request, current_user), evidence_id, include_deleted=include_deleted
    )
    return success_response([r.model_dump() for r in rows])


@evidence_router.post(
    "/{evidence_id}/segments",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[EvidenceSegmentRead],
)
def create_evidence_segment(
    request: Request,
    evidence_id: int,
    payload: EvidenceSegmentCreateRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).create_segment(_ctx(request, current_user), evidence_id, payload)
    return success_response(res.model_dump())


@evidence_router.delete(
    "/{evidence_id}/segments/{segment_id}",
    response_model=Envelope[dict[str, Any]],
)
def delete_evidence_segment(
    request: Request,
    evidence_id: int,
    segment_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    EvidenceService(db).delete_segment(_ctx(request, current_user), evidence_id, segment_id)
    return success_response({"deleted": True, "segment_id": segment_id})


@evidence_router.get(
    "/{evidence_id}/comments",
    response_model=Envelope[list[EvidenceCommentRead]],
    dependencies=[Depends(enforce_evidence_list_rate_limit)],
)
def list_evidence_comments(
    request: Request,
    evidence_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    rows = EvidenceService(db).list_comments(_ctx(request, current_user), evidence_id)
    return success_response([r.model_dump() for r in rows])


@evidence_router.post(
    "/{evidence_id}/comments",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[EvidenceCommentRead],
)
def create_evidence_comment(
    request: Request,
    evidence_id: int,
    payload: EvidenceCommentCreateRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).create_comment(_ctx(request, current_user), evidence_id, payload)
    return success_response(res.model_dump())


@evidence_router.get(
    "/{evidence_id}/history",
    response_model=Envelope[EvidenceHistoryResponse],
    dependencies=[Depends(enforce_evidence_list_rate_limit)],
)
def get_evidence_history(
    request: Request,
    evidence_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = EvidenceService(db).get_evidence_history(_ctx(request, current_user), evidence_id)
    return success_response(res.model_dump())


@admin_evidence_router.get(
    "",
    response_model=Envelope[AdminEvidenceListResponse],
)
def list_admin_evidence_items(
    request: Request,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    evidence_status: Annotated[str | None, Query(alias="status")] = None,
    evidence_type: Annotated[
        Literal["VIDEO", "PHOTO", "AUDIO", "DOC"] | None, Query(alias="type")
    ] = None,
    assignment_id: Annotated[int | None, Query(gt=0)] = None,
    worker_id: Annotated[int | None, Query(gt=0)] = None,
    assessor_id: Annotated[int | None, Query(gt=0)] = None,
    possible_duplicate: Annotated[bool | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    res = EvidenceService(db).list_admin_evidence(
        _ctx(request, admin_user),
        status=evidence_status,
        evidence_type=evidence_type,
        assignment_id=assignment_id,
        worker_id=worker_id,
        assessor_id=assessor_id,
        possible_duplicate=possible_duplicate,
        limit=limit,
        offset=offset,
    )
    return success_response(res.model_dump())


@admin_evidence_router.get(
    "/rejected-missing",
    response_model=Envelope[AdminRejectedMissingResponse],
)
def list_admin_rejected_missing_evidence(
    request: Request,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    assignment_status: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    res = EvidenceService(db).list_admin_rejected_missing(
        _ctx(request, admin_user),
        assignment_status=assignment_status,
        limit=limit,
        offset=offset,
    )
    return success_response(res.model_dump())


@admin_evidence_router.get(
    "/retention",
    response_model=Envelope[list[EvidenceRetentionSettingRead]],
)
def get_admin_evidence_retention(
    request: Request,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    rows = EvidenceService(db).get_retention_settings(_ctx(request, admin_user))
    return success_response([r.model_dump() for r in rows])


@admin_evidence_router.put(
    "/retention",
    response_model=Envelope[list[EvidenceRetentionSettingRead]],
)
def update_admin_evidence_retention(
    request: Request,
    payload: EvidenceRetentionUpdateRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    rows = EvidenceService(db).update_retention_settings(_ctx(request, admin_user), payload)
    return success_response([r.model_dump() for r in rows])


@evidence_router.get(
    "/{evidence_id}/integrity-flags",
    response_model=Envelope[list[EvidenceIntegrityFlagRead]],
)
def get_evidence_integrity_flags(
    request: Request,
    evidence_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    flags = EvidenceService(db).list_evidence_integrity_flags(
        _ctx(request, current_user), evidence_id
    )
    return success_response([f.model_dump() for f in flags])


@assessments_evidence_router.get(
    "/{assignment_id}/integrity-flags",
    response_model=Envelope[list[EvidenceIntegrityFlagRead]],
)
def get_assessment_integrity_flags(
    request: Request,
    assignment_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    flags = EvidenceService(db).list_assignment_integrity_flags(
        _ctx(request, current_user), assignment_id
    )
    return success_response([f.model_dump() for f in flags])
