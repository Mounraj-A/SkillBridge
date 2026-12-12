import hashlib
import logging
import math
import re
import tempfile
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any, cast

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.exceptions import (
    AppError,
    BadRequestError,
    ConflictError,
    ConsentRequiredError,
    ForbiddenError,
    NotFoundError,
    PayloadTooLargeError,
    UnsupportedMediaTypeError,
)
from app.core.file_validation import (
    normalize_evidence_mime,
    validate_evidence_magic_and_mime,
)
from app.core.rate_limit import get_redis_client
from app.core.rbac import ensure_worker_access
from app.core.storage import ObjectStorage, get_object_storage
from app.modules.assessments.models import AssessmentAssignment, AssessmentTask
from app.modules.assessments.repository import AssessmentRepository
from app.modules.assessors.repository import AssessorRepository
from app.modules.audit.service import AuditService
from app.modules.evidence.events import publish_evidence_status_event
from app.modules.evidence.integrity import (
    evaluate_repeated_rejection_on_verify,
    evaluate_upload_completion_integrity_flags,
)
from app.modules.evidence.models import (
    Evidence,
    EvidenceAccessLog,
    EvidenceComment,
    EvidenceIntegrityFlag,
    EvidenceRetentionSetting,
    EvidenceSegment,
    EvidenceVerification,
    UploadSession,
)
from app.modules.evidence.repository import EvidenceRepository
from app.modules.evidence.schemas import (
    AdminEvidenceListItem,
    AdminEvidenceListResponse,
    AdminRejectedMissingItem,
    AdminRejectedMissingResponse,
    CriterionEvidenceCompleteness,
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
    EvidenceVerificationRead,
    EvidenceVerifyRequest,
    EvidenceVerifyResponse,
    GeoInput,
    PartUploadResponse,
    ProcessingFailureRead,
    ReprocessResponse,
    SSETicketResponse,
    UploadCompleteResponse,
    UploadInitResponse,
    UploadSessionRead,
)
from app.modules.evidence.state_machine import (
    REPLACEABLE_EVIDENCE_STATUSES,
    assert_valid_evidence_transition,
    is_usable_evidence_status,
    is_verified_evidence_status,
    transition_evidence_status,
)
from app.modules.qualifications.models import PerformanceCriterion, QualificationNOS
from app.modules.users.models import User
from app.modules.workers.repository import WorkerRepository
from app.modules.workers.service import RequestContext
from app.workers.media_tasks import process_evidence

logger = logging.getLogger("skillbridge.evidence")

_FIXED_ORIGINAL_MIME: dict[str, str] = {
    "application/pdf": "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ),
    "image/jpeg": "image/jpeg",
    "image/png": "image/png",
    "image/heic": "image/heic",
    "video/mp4": "video/mp4",
    "video/quicktime": "video/quicktime",
    "video/webm": "video/webm",
    "video/3gpp": "video/3gpp",
    "audio/mpeg": "audio/mpeg",
    "audio/mp4": "audio/mp4",
    "audio/webm": "audio/webm",
}


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _sanitize_filename(raw_name: str) -> str:
    base = PurePosixPath(raw_name.replace("\\", "/")).name
    cleaned = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .")
    if not cleaned:
        return "evidence.bin"
    return cleaned[:255]


def _max_size_for_type(evidence_type: str) -> int:
    limits = {
        "VIDEO": settings.MAX_VIDEO_SIZE_BYTES,
        "PHOTO": settings.MAX_PHOTO_SIZE_BYTES,
        "AUDIO": settings.MAX_AUDIO_SIZE_BYTES,
        "DOC": settings.MAX_DOCUMENT_SIZE_BYTES,
    }
    limit = limits.get(evidence_type)
    if limit is None:
        raise UnsupportedMediaTypeError(f"Unsupported evidence type '{evidence_type}'.")
    return limit


def _staging_key(session_id: uuid.UUID, part_number: int) -> str:
    return f"{settings.EVIDENCE_STAGING_PREFIX}{session_id}/part-{part_number:06d}"


def _expected_part_size(
    *,
    evidence_size: int,
    chunk_size: int,
    total_parts: int,
    part_number: int,
) -> int:
    if part_number < total_parts:
        return chunk_size
    return evidence_size - (total_parts - 1) * chunk_size


def _default_enqueue_media(evidence_id: int) -> None:
    try:
        process_evidence.apply_async(args=[evidence_id], queue="media")
    except Exception as exc:  # pragma: no cover - defensive guard if broker transiently unreachable
        logger.warning(
            "Failed to enqueue media processing task after upload commit",
            extra={"evidence_id": evidence_id, "error": str(exc)},
        )


def _session_to_read(session: UploadSession) -> UploadSessionRead:
    received = sorted(int(k) for k in (session.received_parts or {}))
    received_set = set(received)
    missing = [n for n in range(1, session.total_parts + 1) if n not in received_set]
    return UploadSessionRead(
        session_id=session.id,
        evidence_id=session.evidence_id,
        status=session.status,
        chunk_size=session.chunk_size,
        total_parts=session.total_parts,
        received_parts=received,
        missing_parts=missing,
        expires_at=session.expires_at,
    )


def _evidence_to_read(row: Evidence) -> EvidenceRead:
    return EvidenceRead(
        id=row.id,
        assignment_id=row.assignment_id,
        worker_id=row.worker_id,
        task_id=row.task_id,
        criterion_id=row.criterion_id,
        type=row.type,
        original_filename=row.original_filename,
        sha256=row.sha256,
        size_bytes=row.size_bytes,
        duration_sec=row.duration_sec,
        mime=row.mime,
        captured_at=row.captured_at,
        captured_by=row.captured_by,
        device_id=row.device_id,
        geo=row.geo,
        status=row.status,
        version=row.version,
        supersedes_id=row.supersedes_id,
        failure_reason=row.failure_reason,
        probe=row.probe,
        quality_flags=row.quality_flags,
        processing_log=row.processing_log,
        processing_attempts=row.processing_attempts,
        processing_error=row.processing_error,
        processed_at=row.processed_at,
        scan_status=row.scan_status,
        has_playback=bool(row.playback_key),
        thumbnail_count=len(row.thumbnail_keys or []),
        is_superseded=row.status == "SUPERSEDED",
        created_at=row.created_at,
    )


class EvidenceService:
    """Service layer for resumable evidence uploads, integrity checks, versioning, and access."""

    def __init__(
        self,
        db: Session,
        *,
        storage: ObjectStorage | None = None,
        enqueue_media: Callable[[int], None] | None = None,
    ) -> None:
        self.db = db
        self.repo = EvidenceRepository(db)
        self.assessment_repo = AssessmentRepository(db)
        self.assessor_repo = AssessorRepository(db)
        self.worker_repo = WorkerRepository(db)
        self.audit = AuditService(db)
        self.storage = storage or get_object_storage()
        self._enqueue_media = enqueue_media or _default_enqueue_media

    def _require_assigned_assessor_in_progress(
        self, ctx: RequestContext, assignment: AssessmentAssignment
    ) -> None:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can upload or replace evidence.")
        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
            raise ForbiddenError("You are not the assigned assessor for this assessment.")
        if assignment.status != "IN_PROGRESS":
            raise ConflictError(
                "Evidence uploads are only permitted while the assessment is IN_PROGRESS "
                f"(current status: {assignment.status})."
            )
        ensure_worker_access(
            self.db,
            actor=ctx.user,
            worker_user_id=assignment.worker.user_id,
            worker_id=assignment.worker_id,
        )

    def _require_viewer_access(
        self, ctx: RequestContext, assignment: AssessmentAssignment
    ) -> None:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot access evidence endpoints directly.")
        if ctx.user.role == "ADMIN":
            return
        if ctx.user.role == "ASSESSOR":
            assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
            if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
                raise ForbiddenError("You are not the assigned assessor for this assessment.")
            if assignment.status == "CANCELLED":
                raise ForbiddenError("Cancelled assessment evidence cannot be accessed.")
            if assignment.status in {"APPROVED", "REJECTED"}:
                cutoff = datetime.now(UTC) - timedelta(
                    days=settings.ASSESSOR_POST_COMPLETION_READ_DAYS
                )
                if _to_utc(assignment.updated_at) < cutoff:
                    raise ForbiddenError(
                        "Post-completion read-only window for this assessment has expired."
                    )
            ensure_worker_access(
                self.db,
                actor=ctx.user,
                worker_user_id=assignment.worker.user_id,
                worker_id=assignment.worker_id,
            )
            return
        raise ForbiddenError("Insufficient permissions to view evidence.")

    def _resolve_pinned_criterion_and_task(
        self,
        assignment: AssessmentAssignment,
        *,
        criterion_id: int,
        task_id: int | None,
    ) -> tuple[PerformanceCriterion, AssessmentTask]:
        nos_rows = list(
            self.db.scalars(
                select(QualificationNOS)
                .where(QualificationNOS.version_id == assignment.qualification_version_id)
                .options(selectinload(QualificationNOS.criteria))
            ).all()
        )
        criterion_map: dict[int, PerformanceCriterion] = {}
        for nos in nos_rows:
            for crit in nos.criteria:
                criterion_map[crit.id] = crit

        criterion = criterion_map.get(criterion_id)
        if criterion is None:
            raise NotFoundError(
                "Criterion does not belong to this assignment's pinned qualification version."
            )

        task_by_nos = {t.nos_id: t for t in assignment.tasks}
        resolved_task = task_by_nos.get(criterion.nos_id)
        if resolved_task is None:
            raise NotFoundError("Assessment task for criterion not found on assignment.")
        if task_id is not None and task_id != resolved_task.id:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "task_id does not match the pinned NOS task for this criterion.",
            )
        return criterion, resolved_task

    def _expire_session_if_needed(self, session: UploadSession, now: datetime) -> bool:
        if session.status != "ACTIVE" or _to_utc(session.expires_at) > now:
            return False

        self.storage.delete_prefix(f"{settings.EVIDENCE_STAGING_PREFIX}{session.id}/")
        evidence = self.repo.get_evidence_for_update(session.evidence_id)
        if session.provider_upload_id and evidence and evidence.storage_key:
            self.storage.abort_multipart_if_present(
                evidence.storage_key, session.provider_upload_id
            )

        session.status = "EXPIRED"
        session.updated_at = now
        if evidence is not None and evidence.status == "UPLOADING":
            transition_evidence_status(
                evidence,
                to_status="UPLOAD_FAILED",
                reason="Upload session expired before completion.",
                now=now,
            )

        self.audit.log(
            actor_id=session.created_by,
            action="EVIDENCE_UPLOAD_SESSION_EXPIRED",
            entity="evidence",
            entity_id=session.evidence_id,
            old={"session_status": "ACTIVE", "evidence_status": "UPLOADING"},
            new={"session_status": "EXPIRED", "evidence_status": "UPLOAD_FAILED"},
        )
        self.db.commit()
        return True

    def _init_upload_common(
        self,
        *,
        ctx: RequestContext,
        assignment: AssessmentAssignment,
        criterion: PerformanceCriterion,
        task: AssessmentTask,
        evidence_type: str,
        filename: str,
        mime: str,
        size_bytes: int,
        sha256: str,
        chunk_size: int,
        total_parts: int | None,
        device_id: str,
        captured_at: datetime,
        duration_sec: int | None,
        geo: GeoInput | None,
        supersedes: Evidence | None = None,
    ) -> UploadInitResponse:
        now = datetime.now(UTC)
        captured_utc = _to_utc(captured_at)
        if captured_utc > now + timedelta(seconds=settings.EVIDENCE_MAX_FUTURE_SKEW_SECONDS):
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "captured_at cannot be in the far future.",
            )

        canonical_mime = normalize_evidence_mime(
            evidence_type=evidence_type,
            declared_mime=mime,
        )
        max_bytes = _max_size_for_type(evidence_type)
        if size_bytes > max_bytes:
            raise PayloadTooLargeError(
                f"File size {size_bytes} bytes exceeds maximum allowed "
                f"{max_bytes} bytes for type '{evidence_type}'."
            )

        if (
            chunk_size < settings.EVIDENCE_MIN_CHUNK_BYTES
            or chunk_size > settings.EVIDENCE_MAX_CHUNK_BYTES
        ):
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"chunk_size must be between {settings.EVIDENCE_MIN_CHUNK_BYTES} "
                f"and {settings.EVIDENCE_MAX_CHUNK_BYTES} bytes.",
            )

        expected_parts = math.ceil(size_bytes / chunk_size)
        if expected_parts < 1 or expected_parts > settings.EVIDENCE_MAX_TOTAL_PARTS:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"total_parts ({expected_parts}) exceeds allowed cap "
                f"({settings.EVIDENCE_MAX_TOTAL_PARTS}).",
            )
        if total_parts is not None and total_parts != expected_parts:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Declared total_parts ({total_parts}) does not match "
                f"ceil(size_bytes / chunk_size) = {expected_parts}.",
            )

        if not self.worker_repo.has_active_consent(assignment.worker.user_id, "MEDIA"):
            raise ConsentRequiredError(
                "Worker MEDIA consent must be active before uploading evidence."
            )

        # Serialize per-assignment cap and duplicate checks against the locked assignment row.
        locked_assignment = self.assessment_repo.get_by_id_for_update(assignment.id)
        if locked_assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        if locked_assignment.status != "IN_PROGRESS":
            raise ConflictError(
                "Evidence uploads are only permitted while the assessment is IN_PROGRESS."
            )

        exclude_id = supersedes.id if supersedes is not None else None
        active_count, active_bytes = self.repo.get_assignment_active_totals(
            assignment.id, exclude_evidence_id=exclude_id
        )
        if active_count + 1 > settings.EVIDENCE_MAX_ITEMS_PER_ASSIGNMENT:
            raise AppError(
                422,
                "ASSESSMENT_EVIDENCE_CAP_EXCEEDED",
                f"Maximum evidence item cap ({settings.EVIDENCE_MAX_ITEMS_PER_ASSIGNMENT}) "
                "reached for this assessment.",
            )
        if active_bytes + size_bytes > settings.EVIDENCE_MAX_TOTAL_BYTES_PER_ASSIGNMENT:
            raise AppError(
                422,
                "ASSESSMENT_EVIDENCE_CAP_EXCEEDED",
                "Total evidence storage cap exceeded for this assessment.",
            )

        dup = self.repo.find_same_worker_assignment_duplicate(
            assignment_id=assignment.id,
            worker_id=assignment.worker_id,
            sha256=sha256,
            exclude_supersedes_id=exclude_id,
        )
        if dup is not None:
            raise ConflictError(
                "Duplicate evidence file with the same SHA-256 already exists for this assessment."
            )

        stored_geo: dict[str, Any] | None = None
        geo_ignored = False
        warnings: list[str] = []
        if geo is not None:
            if self.worker_repo.has_active_consent(assignment.worker.user_id, "GPS"):
                stored_geo = {
                    "lat": geo.lat,
                    "lng": geo.lng,
                    "consented": True,
                }
                if geo.accuracy_m is not None:
                    stored_geo["accuracy_m"] = geo.accuracy_m
            else:
                geo_ignored = True
                warnings.append("geo_ignored_no_gps_consent")

        safe_filename = _sanitize_filename(filename)
        next_version = (supersedes.version + 1) if supersedes is not None else 1

        evidence = self.repo.add_evidence(
            Evidence(
                assignment_id=assignment.id,
                worker_id=assignment.worker_id,
                task_id=task.id,
                criterion_id=criterion.id,
                type=evidence_type,
                storage_key=None,
                original_filename=safe_filename,
                sha256=sha256,
                size_bytes=size_bytes,
                duration_sec=duration_sec,
                mime=canonical_mime,
                captured_at=captured_utc,
                captured_by=ctx.user.id,
                device_id=device_id,
                geo=stored_geo,
                status="UPLOADING",
                version=next_version,
                supersedes_id=supersedes.id if supersedes is not None else None,
                flags={},
            )
        )

        expires_at = now + timedelta(seconds=settings.EVIDENCE_UPLOAD_SESSION_TTL_SECONDS)
        session = self.repo.add_session(
            UploadSession(
                evidence_id=evidence.id,
                provider_upload_id=None,
                chunk_size=chunk_size,
                total_parts=expected_parts,
                received_parts={},
                status="ACTIVE",
                expires_at=expires_at,
                created_by=ctx.user.id,
            )
        )

        audit_action = (
            "EVIDENCE_REPLACE_INITIALIZED"
            if supersedes is not None
            else "EVIDENCE_UPLOAD_INITIALIZED"
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action=audit_action,
            entity="evidence",
            entity_id=evidence.id,
            old={"supersedes_id": supersedes.id} if supersedes is not None else None,
            new={
                "assignment_id": assignment.id,
                "criterion_id": criterion.id,
                "task_id": task.id,
                "type": evidence.type,
                "size_bytes": evidence.size_bytes,
                "version": evidence.version,
                "session_id": str(session.id),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        if geo_ignored:
            self.audit.log(
                actor_id=ctx.user.id,
                action="EVIDENCE_GEO_DROPPED_NO_CONSENT",
                entity="evidence",
                entity_id=evidence.id,
                new={
                    "assignment_id": assignment.id,
                    "reason": "NO_ACTIVE_GPS_CONSENT",
                },
                ip=ctx.ip,
                device=ctx.device,
            )

        self.db.commit()
        self.db.refresh(evidence)
        self.db.refresh(session)

        return UploadInitResponse(
            session=_session_to_read(session),
            evidence=_evidence_to_read(evidence),
            geo_ignored_no_gps_consent=geo_ignored,
            warnings=warnings,
        )

    def init_upload(
        self, ctx: RequestContext, payload: EvidenceUploadInitRequest
    ) -> UploadInitResponse:
        assignment = self.assessment_repo.get_by_id(payload.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_in_progress(ctx, assignment)
        criterion, task = self._resolve_pinned_criterion_and_task(
            assignment,
            criterion_id=payload.criterion_id,
            task_id=payload.task_id,
        )
        return self._init_upload_common(
            ctx=ctx,
            assignment=assignment,
            criterion=criterion,
            task=task,
            evidence_type=payload.type,
            filename=payload.filename,
            mime=payload.mime,
            size_bytes=payload.size_bytes,
            sha256=payload.sha256,
            chunk_size=payload.chunk_size,
            total_parts=payload.total_parts,
            device_id=payload.device_id,
            captured_at=payload.captured_at,
            duration_sec=payload.duration_sec,
            geo=payload.geo,
            supersedes=None,
        )

    def replace_evidence(
        self, ctx: RequestContext, evidence_id: int, payload: EvidenceReplaceRequest
    ) -> UploadInitResponse:
        old_evidence = self.repo.get_evidence_by_id(evidence_id)
        if old_evidence is None:
            raise NotFoundError("Evidence record not found.")

        assignment = self.assessment_repo.get_by_id(old_evidence.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_in_progress(ctx, assignment)

        if old_evidence.status not in REPLACEABLE_EVIDENCE_STATUSES:
            if old_evidence.status == "VERIFIED":
                raise ConflictError(
                    "Verified evidence cannot be replaced directly; "
                    "a future correction flow is required."
                )
            raise ConflictError(
                f"Cannot replace evidence in status '{old_evidence.status}'. "
                "Replacement is only permitted for PENDING_VERIFICATION, REJECTED, "
                "or ADDITIONAL_EVIDENCE_REQUIRED items."
            )

        criterion, task = self._resolve_pinned_criterion_and_task(
            assignment,
            criterion_id=old_evidence.criterion_id,
            task_id=old_evidence.task_id,
        )
        target_type = payload.type or old_evidence.type
        return self._init_upload_common(
            ctx=ctx,
            assignment=assignment,
            criterion=criterion,
            task=task,
            evidence_type=target_type,
            filename=payload.filename,
            mime=payload.mime,
            size_bytes=payload.size_bytes,
            sha256=payload.sha256,
            chunk_size=payload.chunk_size,
            total_parts=payload.total_parts,
            device_id=payload.device_id,
            captured_at=payload.captured_at,
            duration_sec=payload.duration_sec,
            geo=payload.geo,
            supersedes=old_evidence,
        )

    def get_upload_session(self, ctx: RequestContext, sid: uuid.UUID) -> UploadSessionRead:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot access upload sessions.")
        session = self.repo.get_session_by_id(sid)
        if session is None:
            raise NotFoundError("Upload session not found.")

        assignment = self.assessment_repo.get_by_id(session.evidence.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_viewer_access(ctx, assignment)

        now = datetime.now(UTC)
        self._expire_session_if_needed(session, now)
        self.db.refresh(session)
        return _session_to_read(session)

    def prepare_part_upload(
        self,
        *,
        ctx: RequestContext,
        sid: uuid.UUID,
        part_number: int,
        raw_content_length: str | None,
    ) -> tuple[uuid.UUID, int, str]:
        """Validate session, part index, and Content-Length BEFORE reading request body."""
        session = self.repo.get_session_by_id(sid)
        if session is None:
            raise NotFoundError("Upload session not found.")

        assignment = self.assessment_repo.get_by_id(session.evidence.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_in_progress(ctx, assignment)

        now = datetime.now(UTC)
        if self._expire_session_if_needed(session, now):
            raise AppError(410, "UPLOAD_SESSION_EXPIRED", "Upload session has expired.")
        if session.status != "ACTIVE":
            raise ConflictError(
                f"Upload session is '{session.status}' and cannot accept parts."
            )

        if part_number < 1 or part_number > session.total_parts:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"part_number must be between 1 and {session.total_parts}.",
            )

        if raw_content_length is None:
            raise BadRequestError("Content-Length header is required for chunk uploads.")
        try:
            content_length = int(raw_content_length.strip())
        except ValueError as exc:
            raise BadRequestError("Invalid Content-Length header.") from exc

        expected_size = _expected_part_size(
            evidence_size=session.evidence.size_bytes,
            chunk_size=session.chunk_size,
            total_parts=session.total_parts,
            part_number=part_number,
        )
        if content_length > settings.EVIDENCE_MAX_CHUNK_BYTES or content_length > expected_size:
            raise PayloadTooLargeError(
                f"Part size {content_length} exceeds expected chunk limit {expected_size} bytes."
            )
        if content_length != expected_size:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Part {part_number} Content-Length ({content_length}) must equal "
                f"expected size ({expected_size} bytes).",
            )

        return session.id, expected_size, _staging_key(session.id, part_number)

    def record_part_uploaded(
        self,
        *,
        ctx: RequestContext,
        sid: uuid.UUID,
        part_number: int,
        size_bytes: int,
        part_sha256: str,
    ) -> PartUploadResponse:
        locked_session = self.repo.get_session_for_update(sid)
        if locked_session is None:
            raise NotFoundError("Upload session not found.")

        assignment = self.assessment_repo.get_by_id(locked_session.evidence.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_in_progress(ctx, assignment)

        now = datetime.now(UTC)
        if self._expire_session_if_needed(locked_session, now):
            raise AppError(410, "UPLOAD_SESSION_EXPIRED", "Upload session has expired.")
        if locked_session.status != "ACTIVE":
            raise ConflictError(
                f"Upload session is '{locked_session.status}' and cannot accept parts."
            )

        updated_parts = dict(locked_session.received_parts or {})
        updated_parts[str(part_number)] = {
            "size_bytes": size_bytes,
            "sha256": part_sha256,
            "received_at": now.isoformat(),
        }
        locked_session.received_parts = updated_parts
        locked_session.updated_at = now
        self.db.commit()
        self.db.refresh(locked_session)

        read_snap = _session_to_read(locked_session)
        return PartUploadResponse(
            session_id=locked_session.id,
            part_number=part_number,
            size_bytes=size_bytes,
            sha256=part_sha256,
            received_parts=read_snap.received_parts,
            missing_parts=read_snap.missing_parts,
        )

    def complete_upload(self, ctx: RequestContext, sid: uuid.UUID) -> UploadCompleteResponse:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can complete an evidence upload.")

        # Acquire row lock on UploadSession so concurrent completes serialize cleanly.
        locked_session = self.repo.get_session_for_update(sid)
        if locked_session is None:
            raise NotFoundError("Upload session not found.")

        locked_evidence = self.repo.get_evidence_for_update(locked_session.evidence_id)
        if locked_evidence is None:
            raise NotFoundError("Evidence record not found.")

        assignment = self.assessment_repo.get_by_id(locked_evidence.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")

        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
            raise ForbiddenError("You are not the assigned assessor for this assessment.")
        ensure_worker_access(
            self.db,
            actor=ctx.user,
            worker_user_id=assignment.worker.user_id,
            worker_id=assignment.worker_id,
        )

        # Idempotent replay once COMPLETED: return existing outcome without re-enqueueing.
        if locked_session.status == "COMPLETED":
            return UploadCompleteResponse(
                session=_session_to_read(locked_session),
                evidence=_evidence_to_read(locked_evidence),
            )

        now = datetime.now(UTC)
        if _to_utc(locked_session.expires_at) <= now:
            self._fail_session_and_cleanup(
                ctx=ctx,
                session=locked_session,
                evidence=locked_evidence,
                session_status="EXPIRED",
                failure_reason="Upload session expired before completion.",
                audit_action="EVIDENCE_UPLOAD_SESSION_EXPIRED",
                now=now,
            )
            raise AppError(410, "UPLOAD_SESSION_EXPIRED", "Upload session has expired.")

        if locked_session.status != "ACTIVE":
            raise ConflictError(
                f"Upload session is '{locked_session.status}' and cannot be completed."
            )

        if assignment.status != "IN_PROGRESS":
            raise ConflictError(
                "Evidence uploads can only be completed while the assessment is IN_PROGRESS "
                f"(current status: {assignment.status})."
            )

        # Re-check MEDIA consent at completion time.
        if not self.worker_repo.has_active_consent(assignment.worker.user_id, "MEDIA"):
            self._fail_session_and_cleanup(
                ctx=ctx,
                session=locked_session,
                evidence=locked_evidence,
                session_status="ABORTED",
                failure_reason="Worker MEDIA consent revoked before upload completion.",
                audit_action="EVIDENCE_UPLOAD_ABORTED_CONSENT_REVOKED",
                now=now,
            )
            raise ConsentRequiredError(
                "Worker MEDIA consent has been revoked; upload aborted."
            )

        session_snap = _session_to_read(locked_session)
        if session_snap.missing_parts:
            raise BadRequestError(
                f"Upload incomplete; missing parts: {session_snap.missing_parts}"
            )

        # Verify each part object exists in MinIO staging with expected size, then stream-assemble.
        staging_keys: list[str] = []
        for part_num in range(1, locked_session.total_parts + 1):
            key = _staging_key(locked_session.id, part_num)
            expected_len = _expected_part_size(
                evidence_size=locked_evidence.size_bytes,
                chunk_size=locked_session.chunk_size,
                total_parts=locked_session.total_parts,
                part_number=part_num,
            )
            actual_part_len = self.storage.head_object_size(key)
            if actual_part_len is None or actual_part_len != expected_len:
                raise BadRequestError(
                    f"Missing or mismatched staging data for part {part_num}."
                )
            staging_keys.append(key)

        with tempfile.SpooledTemporaryFile(max_size=1024 * 1024) as assembled_tmp:
            hasher = hashlib.sha256()
            header_chunks: list[bytes] = []
            header_len = 0
            actual_bytes = 0

            for key in staging_keys:
                for chunk in self.storage.iter_object_chunks(key):
                    assembled_tmp.write(chunk)
                    hasher.update(chunk)
                    actual_bytes += len(chunk)
                    if header_len < 4096:
                        need = 4096 - header_len
                        header_chunks.append(chunk[:need])
                        header_len += min(len(chunk), need)

            actual_sha256 = hasher.hexdigest()
            header = b"".join(header_chunks)

            if (
                actual_bytes != locked_evidence.size_bytes
                or actual_sha256 != locked_evidence.sha256
            ):
                self._fail_session_and_cleanup(
                    ctx=ctx,
                    session=locked_session,
                    evidence=locked_evidence,
                    session_status="FAILED",
                    failure_reason="Uploaded file SHA-256 checksum or size verification failed.",
                    audit_action="EVIDENCE_UPLOAD_HASH_MISMATCH",
                    now=now,
                    extra_audit={
                        "declared_sha256": locked_evidence.sha256,
                        "actual_sha256": actual_sha256,
                        "declared_size": locked_evidence.size_bytes,
                        "actual_size": actual_bytes,
                    },
                )
                raise AppError(
                    422,
                    "CHECKSUM_MISMATCH",
                    "Server SHA-256 verification failed; upload marked UPLOAD_FAILED.",
                )

            try:
                canonical_mime, canonical_ext = validate_evidence_magic_and_mime(
                    header=header,
                    evidence_type=locked_evidence.type,
                    declared_mime=locked_evidence.mime,
                    fileobj=assembled_tmp,
                )
            except UnsupportedMediaTypeError as exc:
                self._fail_session_and_cleanup(
                    ctx=ctx,
                    session=locked_session,
                    evidence=locked_evidence,
                    session_status="FAILED",
                    failure_reason=exc.message,
                    audit_action="EVIDENCE_UPLOAD_MIME_MISMATCH",
                    now=now,
                    extra_audit={"declared_mime": locked_evidence.mime},
                )
                raise

            # Re-run duplicate checks using server-verified SHA-256.
            same_worker_dup = self.repo.find_same_worker_assignment_duplicate(
                assignment_id=locked_evidence.assignment_id,
                worker_id=locked_evidence.worker_id,
                sha256=actual_sha256,
                exclude_evidence_id=locked_evidence.id,
                exclude_supersedes_id=locked_evidence.supersedes_id,
            )
            if same_worker_dup is not None:
                self._fail_session_and_cleanup(
                    ctx=ctx,
                    session=locked_session,
                    evidence=locked_evidence,
                    session_status="FAILED",
                    failure_reason="Duplicate evidence file already stored for this assessment.",
                    audit_action="EVIDENCE_UPLOAD_DUPLICATE_REJECTED",
                    now=now,
                )
                raise ConflictError(
                    "Duplicate evidence file with the same SHA-256 already exists "
                    "for this assessment."
                )

            cross_dup = self.repo.find_cross_worker_duplicate(
                worker_id=locked_evidence.worker_id,
                sha256=actual_sha256,
            )

            # Random immutable storage key; extension strictly from verified magic bytes.
            final_key = (
                f"evidence/{now.year:04d}/{now.month:02d}/"
                f"{uuid.uuid4().hex}{canonical_ext}"
            )
            self.storage.upload_stream(
                key=final_key,
                fileobj=assembled_tmp,
                size_bytes=actual_bytes,
                content_type=canonical_mime,
            )

        try:
            if cross_dup is not None:
                locked_evidence.duplicate_of = cross_dup.id
                existing_flags = dict(locked_evidence.flags or {})
                signals = list(existing_flags.get("fraud_signals", []))
                signals.append(
                    {
                        "code": "FRAUD_SIGNAL",
                        "reason": "CROSS_WORKER_DUPLICATE_HASH",
                        "detected_at": now.isoformat(),
                    }
                )
                existing_flags["fraud_signals"] = signals
                locked_evidence.flags = existing_flags
                self.audit.log(
                    actor_id=ctx.user.id,
                    action="EVIDENCE_CROSS_WORKER_DUPLICATE_FLAGGED",
                    entity="evidence",
                    entity_id=locked_evidence.id,
                    new={
                        "flag": "FRAUD_SIGNAL",
                        "reason": "CROSS_WORKER_DUPLICATE_HASH",
                        "duplicate_of_evidence_id": cross_dup.id,
                    },
                    ip=ctx.ip,
                    device=ctx.device,
                )

            if locked_evidence.supersedes_id is not None:
                old_ev = self.repo.get_evidence_for_update(locked_evidence.supersedes_id)
                if old_ev is not None:
                    if old_ev.status not in REPLACEABLE_EVIDENCE_STATUSES:
                        raise ConflictError(
                            f"Cannot supersede evidence in status '{old_ev.status}'."
                        )
                    old_status = transition_evidence_status(
                        old_ev, to_status="SUPERSEDED", now=now
                    )
                    self.audit.log(
                        actor_id=ctx.user.id,
                        action="EVIDENCE_SUPERSEDED",
                        entity="evidence",
                        entity_id=old_ev.id,
                        old={"status": old_status},
                        new={"status": "SUPERSEDED", "replaced_by": locked_evidence.id},
                        ip=ctx.ip,
                        device=ctx.device,
                    )

            locked_evidence.storage_key = final_key
            locked_evidence.mime = canonical_mime
            transition_evidence_status(locked_evidence, to_status="UPLOADED", now=now)
            locked_session.status = "COMPLETED"
            locked_session.updated_at = now

            self.audit.log(
                actor_id=ctx.user.id,
                action="EVIDENCE_UPLOAD_COMPLETED",
                entity="evidence",
                entity_id=locked_evidence.id,
                old={"status": "UPLOADING"},
                new={
                    "status": "UPLOADED",
                    "mime": canonical_mime,
                    "size_bytes": actual_bytes,
                    "sha256": actual_sha256,
                },
                ip=ctx.ip,
                device=ctx.device,
            )
            evaluate_upload_completion_integrity_flags(
                self.db,
                evidence=locked_evidence,
                assignment=assignment,
                has_cross_worker_duplicate=cross_dup is not None,
                now=now,
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            self.storage.delete_object(final_key)
            raise

        # Clean up staged chunks after DB transaction commits safely, then enqueue Celery media job.
        self.storage.delete_prefix(f"{settings.EVIDENCE_STAGING_PREFIX}{locked_session.id}/")
        publish_evidence_status_event(
            evidence_id=locked_evidence.id,
            assignment_id=locked_evidence.assignment_id,
            assessor_id=assignment.assessor_id,
            status="UPLOADED",
        )
        self._enqueue_media(locked_evidence.id)

        self.db.refresh(locked_session)
        self.db.refresh(locked_evidence)
        return UploadCompleteResponse(
            session=_session_to_read(locked_session),
            evidence=_evidence_to_read(locked_evidence),
        )

    def _fail_session_and_cleanup(
        self,
        *,
        ctx: RequestContext,
        session: UploadSession,
        evidence: Evidence,
        session_status: str,
        failure_reason: str,
        audit_action: str,
        now: datetime,
        extra_audit: dict[str, Any] | None = None,
    ) -> None:
        self.storage.delete_prefix(f"{settings.EVIDENCE_STAGING_PREFIX}{session.id}/")
        if evidence.storage_key:
            self.storage.delete_object(evidence.storage_key)
            evidence.storage_key = None

        old_session_status = session.status
        old_ev_status = evidence.status
        session.status = session_status
        session.updated_at = now
        if evidence.status != "UPLOAD_FAILED":
            transition_evidence_status(
                evidence, to_status="UPLOAD_FAILED", reason=failure_reason, now=now
            )
        else:
            evidence.failure_reason = failure_reason

        new_payload: dict[str, Any] = {
            "session_status": session_status,
            "evidence_status": "UPLOAD_FAILED",
            "reason": failure_reason,
        }
        if extra_audit:
            new_payload.update(extra_audit)

        self.audit.log(
            actor_id=ctx.user.id,
            action=audit_action,
            entity="evidence",
            entity_id=evidence.id,
            old={"session_status": old_session_status, "evidence_status": old_ev_status},
            new=new_payload,
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

    def get_evidence(self, ctx: RequestContext, evidence_id: int) -> EvidenceRead:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot access evidence endpoints.")
        row = self.repo.get_evidence_by_id(evidence_id)
        if row is None:
            raise NotFoundError("Evidence record not found.")

        assignment = self.assessment_repo.get_by_id(row.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_viewer_access(ctx, assignment)
        return _evidence_to_read(row)

    def get_stream_url(
        self,
        ctx: RequestContext,
        evidence_id: int,
        *,
        variant: str = "playback",
        thumb_index: int = 0,
    ) -> EvidenceStreamUrlResponse:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot access evidence stream URLs.")
        row = self.repo.get_evidence_by_id(evidence_id)
        if row is None:
            raise NotFoundError("Evidence record not found.")

        assignment = self.assessment_repo.get_by_id(row.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_viewer_access(ctx, assignment)

        if (
            row.scan_status == "INFECTED"
            or (row.storage_key or "").startswith(settings.EVIDENCE_QUARANTINE_PREFIX)
            or row.status in ("UPLOADING", "UPLOAD_FAILED", "PROCESSING_FAILED")
        ):
            raise ConflictError(
                f"Evidence is not available for streaming (status: {row.status})."
            )

        target_key: str | None = None
        serve_mime: str
        force_attachment = False
        log_action = "STREAM_URL_ISSUED"
        audit_action = "EVIDENCE_STREAM_URL_ISSUED"

        if variant == "thumbnail":
            thumbs = list(row.thumbnail_keys or [])
            if not thumbs or thumb_index < 0 or thumb_index >= len(thumbs):
                raise NotFoundError("Requested thumbnail is not available.")
            target_key = thumbs[thumb_index]
            serve_mime = "image/jpeg"
            log_action = "THUMBNAIL_URL_ISSUED"
            audit_action = "EVIDENCE_THUMBNAIL_URL_ISSUED"
        elif variant == "original":
            if not row.storage_key:
                raise ConflictError("Original evidence file is not available.")
            target_key = row.storage_key
            serve_mime = _FIXED_ORIGINAL_MIME.get(row.mime, "application/octet-stream")
            force_attachment = row.type in ("DOC", "AUDIO")
            log_action = "ORIGINAL_URL_ISSUED"
            audit_action = "EVIDENCE_ORIGINAL_URL_ISSUED"
        elif variant == "playback":
            if row.type in ("VIDEO", "PHOTO") and row.playback_key:
                target_key = row.playback_key
                serve_mime = "video/mp4" if row.type == "VIDEO" else "image/jpeg"
            elif row.type in ("DOC", "AUDIO") or (
                row.status in ("UPLOADED", "PROCESSING") and row.storage_key
            ):
                target_key = row.storage_key
                serve_mime = _FIXED_ORIGINAL_MIME.get(row.mime, "application/octet-stream")
                force_attachment = row.type in ("DOC", "AUDIO")
            else:
                raise ConflictError(
                    f"Playback derivative is not available (status: {row.status})."
                )
        else:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "variant must be one of playback, original, thumbnail.",
            )

        if not target_key or target_key.startswith(settings.EVIDENCE_QUARANTINE_PREFIX):
            raise ConflictError("Requested evidence object cannot be served.")

        expires_in = settings.EVIDENCE_STREAM_URL_EXPIRY_SECONDS
        signed_url = self.storage.generate_presigned_get_url(
            key=target_key,
            mime_type=serve_mime,
            original_filename=row.original_filename,
            expires_in_seconds=expires_in,
            force_attachment=force_attachment,
        )
        disposition = (
            "attachment"
            if force_attachment
            else (
                "inline"
                if serve_mime == "application/pdf"
                or serve_mime.startswith(("image/", "video/", "audio/"))
                else "attachment"
            )
        )

        # Log both access log and audit trail without ever storing or logging the signed URL.
        self.repo.add_access_log(
            EvidenceAccessLog(
                evidence_id=row.id,
                actor_id=ctx.user.id,
                action=log_action,
                ip=ctx.ip,
                device=ctx.device[:256] if ctx.device else None,
            )
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action=audit_action,
            entity="evidence",
            entity_id=row.id,
            new={
                "evidence_id": row.id,
                "assignment_id": row.assignment_id,
                "variant": variant,
                "expires_in_seconds": expires_in,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return EvidenceStreamUrlResponse(
            evidence_id=row.id,
            url=signed_url,
            expires_in_seconds=expires_in,
            mime=serve_mime,
            disposition=disposition,
        )

    def list_processing_failures(
        self, ctx: RequestContext, *, limit: int = 100, offset: int = 0
    ) -> list[ProcessingFailureRead]:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only ADMIN users may view evidence processing failures.")
        rows = self.repo.list_processing_failures(limit=limit, offset=offset)
        return [
            ProcessingFailureRead(
                evidence_id=r.id,
                assignment_id=r.assignment_id,
                worker_id=r.worker_id,
                type=r.type,
                status=r.status,
                scan_status=r.scan_status,
                processing_attempts=r.processing_attempts,
                processing_error=r.processing_error,
                processing_started_at=r.processing_started_at,
                created_at=r.created_at,
            )
            for r in rows
        ]

    def reprocess_evidence(
        self, ctx: RequestContext, evidence_id: int
    ) -> ReprocessResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only ADMIN users may reprocess failed evidence.")

        locked = self.repo.get_evidence_for_update(evidence_id)
        if locked is None:
            raise NotFoundError("Evidence record not found.")

        if locked.status != "PROCESSING_FAILED":
            raise ConflictError(
                f"Cannot reprocess evidence in status '{locked.status}'. "
                "Only PROCESSING_FAILED items are retryable; UPLOAD_FAILED items must be "
                "re-uploaded."
            )

        assignment = self.assessment_repo.get_by_id(locked.assignment_id)
        assessor_id = assignment.assessor_id if assignment is not None else None
        now = datetime.now(UTC)
        reprocess_token = uuid.uuid4()
        prev_attempts = locked.processing_attempts
        prev_error = locked.processing_error

        locked.processing_attempts = 0
        locked.processing_started_at = now
        transition_evidence_status(locked, to_status="PROCESSING", now=now)
        locked.processing_token = reprocess_token

        log_copy = list(locked.processing_log or [])
        log_copy.append(
            {
                "step": "admin_reprocess",
                "result": "QUEUED",
                "detail": f"Reset from attempt {prev_attempts}",
            }
        )
        locked.processing_log = log_copy

        self.audit.log(
            actor_id=ctx.user.id,
            action="EVIDENCE_ADMIN_REPROCESS_QUEUED",
            entity="evidence",
            entity_id=locked.id,
            old={
                "status": "PROCESSING_FAILED",
                "attempts": prev_attempts,
                "error": prev_error,
            },
            new={"status": "PROCESSING", "token": str(reprocess_token)},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(locked)

        publish_evidence_status_event(
            evidence_id=locked.id,
            assignment_id=locked.assignment_id,
            assessor_id=assessor_id,
            status="PROCESSING",
        )
        try:
            process_evidence.apply_async(
                args=[locked.id, str(reprocess_token)], queue="media"
            )
            queued = True
        except Exception as exc:  # pragma: no cover - defensive broker check
            logger.warning(
                "Admin reprocess failed to push message to broker",
                extra={"evidence_id": locked.id, "error": str(exc)},
            )
            queued = False

        return ReprocessResponse(evidence=_evidence_to_read(locked), queued=queued)

    def create_sse_ticket(self, ctx: RequestContext) -> SSETicketResponse:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot subscribe to evidence status streams.")
        assessor_id: int | None = None
        if ctx.user.role == "ASSESSOR":
            assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
            if assessor is None or not assessor.active:
                raise ForbiddenError("Active assessor profile required.")
            assessor_id = assessor.id

        import json
        import secrets

        ticket = secrets.token_urlsafe(32)
        payload = json.dumps(
            {
                "user_id": ctx.user.id,
                "role": ctx.user.role,
                "assessor_id": assessor_id,
            }
        )
        redis_client = get_redis_client()
        redis_client.set(
            f"sse:ticket:{ticket}",
            payload,
            ex=settings.SSE_TICKET_TTL_SECONDS,
        )
        return SSETicketResponse(
            ticket=ticket,
            expires_in_seconds=settings.SSE_TICKET_TTL_SECONDS,
        )

    def get_access_log(
        self, ctx: RequestContext, evidence_id: int
    ) -> list[EvidenceAccessLogRead]:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only ADMIN users may view evidence access logs.")
        row = self.repo.get_evidence_by_id(evidence_id)
        if row is None:
            raise NotFoundError("Evidence record not found.")
        entries = self.repo.list_access_logs(evidence_id)
        return [EvidenceAccessLogRead.model_validate(entry) for entry in entries]

    def get_assessment_completeness(
        self, ctx: RequestContext, assignment_id: int
    ) -> EvidenceCompletenessResponse:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot view assessment evidence completeness.")
        assignment = self.assessment_repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_viewer_access(ctx, assignment)

        nos_rows = list(
            self.db.scalars(
                select(QualificationNOS)
                .where(QualificationNOS.version_id == assignment.qualification_version_id)
                .options(selectinload(QualificationNOS.criteria))
                .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
            ).all()
        )
        evidence_rows = self.repo.list_by_assignment(assignment.id)

        active_by_criterion: dict[int, list[Evidence]] = {}
        uploading_by_criterion: dict[int, int] = {}
        for item in evidence_rows:
            if item.status == "UPLOADING":
                uploading_by_criterion[item.criterion_id] = (
                    uploading_by_criterion.get(item.criterion_id, 0) + 1
                )
                continue
            if not is_usable_evidence_status(item.status):
                continue
            active_by_criterion.setdefault(item.criterion_id, []).append(item)

        criteria_summary: list[CriterionEvidenceCompleteness] = []
        criteria_with_evidence = 0
        criteria_with_verified_evidence = 0

        for nos in nos_rows:
            sorted_criteria = sorted(
                nos.criteria, key=lambda c: (c.sort_order, c.id)
            )
            for crit in sorted_criteria:
                items = active_by_criterion.get(crit.id, [])
                status_counts: dict[str, int] = {}
                verified_count = 0
                for item in items:
                    status_counts[item.status] = status_counts.get(item.status, 0) + 1
                    if is_verified_evidence_status(item.status):
                        verified_count += 1
                has_ev = len(items) > 0
                has_verified = verified_count > 0
                if has_ev:
                    criteria_with_evidence += 1
                if has_verified:
                    criteria_with_verified_evidence += 1
                criteria_summary.append(
                    CriterionEvidenceCompleteness(
                        criterion_id=crit.id,
                        criterion_code=crit.criterion_code,
                        criterion_description=crit.description,
                        nos_code=nos.nos_code,
                        mandatory=crit.mandatory,
                        evidence_count=len(items),
                        verified_count=verified_count,
                        uploading_count=uploading_by_criterion.get(crit.id, 0),
                        has_evidence=has_ev,
                        has_verified_evidence=has_verified,
                        status_counts=status_counts,
                    )
                )

        media_consent_granted = self.worker_repo.has_active_consent(
            assignment.worker.user_id, "MEDIA"
        )
        gps_consent_granted = self.worker_repo.has_active_consent(
            assignment.worker.user_id, "GPS"
        )
        total_criteria = len(criteria_summary)
        ratio = round(criteria_with_evidence / total_criteria, 4) if total_criteria > 0 else 0.0
        verified_ratio = (
            round(criteria_with_verified_evidence / total_criteria, 4)
            if total_criteria > 0
            else 0.0
        )
        return EvidenceCompletenessResponse(
            assignment_id=assignment.id,
            qualification_version_id=assignment.qualification_version_id,
            media_consent_granted=media_consent_granted,
            gps_consent_granted=gps_consent_granted,
            criteria_with_evidence=criteria_with_evidence,
            criteria_with_verified_evidence=criteria_with_verified_evidence,
            total_criteria=total_criteria,
            completeness_ratio=ratio,
            verified_completeness_ratio=verified_ratio,
            criteria=criteria_summary,
        )

    def list_assignment_evidence(
        self,
        ctx: RequestContext,
        assignment_id: int,
        *,
        criterion_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EvidenceRead]:
        """
        Read-only paginated list of evidence items for an assignment (newest first).

        Enforces viewer access (assigned assessor within open/post-completion window or
        admin; workers rejected with 403). Intentionally writes no audit log per list view
        and omits storage keys, signed URLs, duplicate_of references, and other workers.
        """
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot list assessment evidence directly.")
        assignment = self.assessment_repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_viewer_access(ctx, assignment)

        rows = self.repo.list_by_assignment_paginated(
            assignment.id,
            criterion_id=criterion_id,
            limit=limit,
            offset=offset,
        )
        return [_evidence_to_read(row) for row in rows]

    # ------------------------------------------------------------------
    # P16: Evidence verification, timestamped segments, comments & admin
    # ------------------------------------------------------------------

    def _require_assigned_assessor_review_write(
        self,
        ctx: RequestContext,
        assignment: AssessmentAssignment,
        *,
        allow_under_review: bool = False,
    ) -> None:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can perform this action.")
        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
            raise ForbiddenError("You are not the assigned assessor for this assessment.")
        allowed_statuses = (
            ("IN_PROGRESS", "SUBMITTED_BY_ASSESSOR", "UNDER_REVIEW")
            if allow_under_review
            else ("IN_PROGRESS", "SUBMITTED_BY_ASSESSOR")
        )
        if assignment.status not in allowed_statuses:
            allowed_label = ", ".join(allowed_statuses)
            raise ConflictError(
                "Evidence review actions are only allowed while the assessment is "
                f"in {allowed_label} (current status: {assignment.status})."
            )
        ensure_worker_access(
            self.db,
            actor=ctx.user,
            worker_user_id=assignment.worker.user_id,
            worker_id=assignment.worker_id,
        )

    def _user_names_by_id(self, user_ids: set[int]) -> dict[int, str]:
        if not user_ids:
            return {}
        rows = self.db.execute(
            select(User.id, User.name).where(User.id.in_(list(user_ids)))
        ).all()
        return {int(r[0]): str(r[1]) for r in rows}

    def _known_media_duration_sec(self, evidence: Evidence) -> float | None:
        probe_dur = (evidence.probe or {}).get("duration_sec")
        if isinstance(probe_dur, (int, float)) and probe_dur > 0:
            return float(probe_dur)
        if evidence.duration_sec is not None and evidence.duration_sec > 0:
            return float(evidence.duration_sec)
        return None

    def _segment_to_read(
        self,
        seg: EvidenceSegment,
        *,
        primary_criterion_id: int,
        criterion: PerformanceCriterion | None,
        author_name: str | None,
    ) -> EvidenceSegmentRead:
        return EvidenceSegmentRead(
            id=seg.id,
            evidence_id=seg.evidence_id,
            criterion_id=seg.criterion_id,
            criterion_code=criterion.criterion_code if criterion is not None else None,
            criterion_description=criterion.description if criterion is not None else None,
            is_primary_criterion=(seg.criterion_id == primary_criterion_id),
            start_sec=seg.start_sec,
            end_sec=seg.end_sec,
            label=seg.label,
            range_unverified=seg.range_unverified,
            created_by=seg.created_by,
            created_by_name=author_name,
            created_at=seg.created_at,
            deleted_at=seg.deleted_at,
            deleted_by=seg.deleted_by,
        )

    def _verification_to_read(
        self,
        ver: EvidenceVerification,
        *,
        verifier_name: str | None,
    ) -> EvidenceVerificationRead:
        return EvidenceVerificationRead(
            id=ver.id,
            evidence_id=ver.evidence_id,
            verifier_id=ver.verifier_id,
            verifier_name=verifier_name,
            decision=ver.decision,
            comment=ver.comment,
            decided_after_submission=ver.decided_after_submission,
            created_at=ver.created_at,
        )

    def verify_evidence(
        self,
        ctx: RequestContext,
        evidence_id: int,
        payload: EvidenceVerifyRequest,
    ) -> EvidenceVerifyResponse:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can verify evidence.")

        max_comment_len = settings.EVIDENCE_VERIFICATION_COMMENT_MAX_LENGTH
        if payload.comment and len(payload.comment) > max_comment_len:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Comment cannot exceed {max_comment_len} characters.",
            )

        locked = self.repo.get_evidence_for_update(evidence_id)
        if locked is None:
            raise NotFoundError("Evidence record not found.")

        assignment = self.assessment_repo.get_by_id(locked.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_review_write(ctx, assignment, allow_under_review=True)

        # Compare-and-set + safe idempotence check while holding row lock.
        decided_statuses = {"VERIFIED", "REJECTED", "ADDITIONAL_EVIDENCE_REQUIRED"}
        if locked.status in decided_statuses:
            latest = self.repo.get_latest_verification(locked.id)
            if (
                latest is not None
                and latest.decision == payload.decision
                and (latest.comment or None) == payload.comment
            ):
                names = self._user_names_by_id({latest.verifier_id})
                return EvidenceVerifyResponse(
                    evidence=_evidence_to_read(locked),
                    verification=self._verification_to_read(
                        latest, verifier_name=names.get(latest.verifier_id)
                    ),
                    replayed=True,
                )
            raise ConflictError(
                f"Evidence already decided as '{locked.status}'.",
                details={
                    "stored_decision": latest.decision if latest is not None else locked.status,
                    "stored_comment": latest.comment if latest is not None else None,
                },
            )

        if locked.status != "PENDING_VERIFICATION":
            raise ConflictError(
                f"Evidence cannot be verified from status '{locked.status}' "
                "(must be PENDING_VERIFICATION)."
            )

        now = datetime.now(UTC)
        old_status = locked.status
        assert_valid_evidence_transition(old_status, payload.decision)

        # Explicit compare-and-set update so concurrent writers cannot decide twice.
        cas_res = cast(
            CursorResult[Any],
            self.db.execute(
                update(Evidence)
                .where(
                    Evidence.id == locked.id,
                    Evidence.status == "PENDING_VERIFICATION",
                )
                .values(
                    status=payload.decision,
                    failure_reason=None,
                    processing_error=None,
                    processing_token=None,
                )
            ),
        )
        if cas_res.rowcount != 1:  # pragma: no cover - defensive CAS guard under FOR UPDATE
            raise ConflictError("Evidence status changed concurrently; please reload.")
        self.db.refresh(locked)

        decided_after_submission = assignment.status in ("SUBMITTED_BY_ASSESSOR", "UNDER_REVIEW")
        ver_row = self.repo.add_verification(
            EvidenceVerification(
                evidence_id=locked.id,
                verifier_id=ctx.user.id,
                decision=payload.decision,
                comment=payload.comment,
                decided_after_submission=decided_after_submission,
                created_at=now,
            )
        )

        self.audit.log(
            actor_id=ctx.user.id,
            action="EVIDENCE_VERIFICATION_DECIDED",
            entity="evidence",
            entity_id=locked.id,
            old={"status": old_status},
            new={
                "status": payload.decision,
                "decided_after_submission": decided_after_submission,
                "note": "decided after submission" if decided_after_submission else None,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        evaluate_repeated_rejection_on_verify(
            self.db,
            evidence=locked,
            now=now,
        )
        self.db.commit()
        self.db.refresh(locked)
        self.db.refresh(ver_row)

        publish_evidence_status_event(
            evidence_id=locked.id,
            assignment_id=locked.assignment_id,
            assessor_id=assignment.assessor_id,
            status=locked.status,
        )

        return EvidenceVerifyResponse(
            evidence=_evidence_to_read(locked),
            verification=self._verification_to_read(ver_row, verifier_name=ctx.user.name),
            replayed=False,
        )

    def list_segments(
        self,
        ctx: RequestContext,
        evidence_id: int,
        *,
        include_deleted: bool = False,
    ) -> list[EvidenceSegmentRead]:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot view evidence segments.")
        row = self.repo.get_evidence_by_id(evidence_id)
        if row is None:
            raise NotFoundError("Evidence record not found.")
        assignment = self.assessment_repo.get_by_id(row.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_viewer_access(ctx, assignment)

        segs = self.repo.list_segments(row.id, include_deleted=include_deleted)
        crit_ids = {s.criterion_id for s in segs}
        crit_map: dict[int, PerformanceCriterion] = {}
        if crit_ids:
            crit_rows = self.db.scalars(
                select(PerformanceCriterion).where(PerformanceCriterion.id.in_(list(crit_ids)))
            ).all()
            crit_map = {c.id: c for c in crit_rows}
        names = self._user_names_by_id({s.created_by for s in segs})
        return [
            self._segment_to_read(
                seg,
                primary_criterion_id=row.criterion_id,
                criterion=crit_map.get(seg.criterion_id),
                author_name=names.get(seg.created_by),
            )
            for seg in segs
        ]

    def create_segment(
        self,
        ctx: RequestContext,
        evidence_id: int,
        payload: EvidenceSegmentCreateRequest,
    ) -> EvidenceSegmentRead:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can create evidence segments.")

        locked = self.repo.get_evidence_for_update(evidence_id)
        if locked is None:
            raise NotFoundError("Evidence record not found.")
        assignment = self.assessment_repo.get_by_id(locked.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_review_write(ctx, assignment, allow_under_review=True)

        if locked.status != "PENDING_VERIFICATION":
            raise ConflictError(
                "Segments can only be created while evidence is PENDING_VERIFICATION "
                f"(current status: {locked.status})."
            )
        if locked.type not in ("VIDEO", "AUDIO"):
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "Timestamped segments are only supported for VIDEO and AUDIO evidence "
                f"(got {locked.type}).",
            )
        max_label_len = settings.EVIDENCE_SEGMENT_LABEL_MAX_LENGTH
        if payload.label and len(payload.label) > max_label_len:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Segment label cannot exceed {max_label_len} characters.",
            )

        criterion, _task = self._resolve_pinned_criterion_and_task(
            assignment,
            criterion_id=payload.criterion_id,
            task_id=None,
        )

        active_count = self.repo.count_active_segments(locked.id)
        max_segs = settings.EVIDENCE_SEGMENT_MAX_PER_EVIDENCE
        if active_count >= max_segs:
            raise ConflictError(
                f"Maximum of {max_segs} segments per evidence reached."
            )

        known_dur = self._known_media_duration_sec(locked)
        range_unverified = False
        if known_dur is not None:
            max_end = int(math.ceil(known_dur))
            if payload.end_sec > max_end:
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    f"Segment end_sec ({payload.end_sec}s) exceeds media duration ({max_end}s).",
                )
        else:
            range_unverified = True

        now = datetime.now(UTC)
        seg = self.repo.add_segment(
            EvidenceSegment(
                evidence_id=locked.id,
                criterion_id=criterion.id,
                start_sec=payload.start_sec,
                end_sec=payload.end_sec,
                label=payload.label,
                range_unverified=range_unverified,
                created_by=ctx.user.id,
                created_at=now,
            )
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="EVIDENCE_SEGMENT_CREATED",
            entity="evidence",
            entity_id=locked.id,
            new={
                "segment_id": seg.id,
                "criterion_id": seg.criterion_id,
                "start_sec": seg.start_sec,
                "end_sec": seg.end_sec,
                "range_unverified": range_unverified,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(seg)
        return self._segment_to_read(
            seg,
            primary_criterion_id=locked.criterion_id,
            criterion=criterion,
            author_name=ctx.user.name,
        )

    def delete_segment(
        self,
        ctx: RequestContext,
        evidence_id: int,
        segment_id: int,
    ) -> None:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can delete evidence segments.")

        locked = self.repo.get_evidence_for_update(evidence_id)
        if locked is None:
            raise NotFoundError("Evidence record not found.")
        assignment = self.assessment_repo.get_by_id(locked.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_review_write(ctx, assignment, allow_under_review=True)

        if locked.status != "PENDING_VERIFICATION":
            raise ConflictError(
                "Segments are read-only once evidence has left PENDING_VERIFICATION "
                f"(current status: {locked.status})."
            )

        seg = self.repo.get_segment_for_update(locked.id, segment_id)
        if seg is None:
            raise NotFoundError("Evidence segment not found.")
        if seg.created_by != ctx.user.id:
            raise ForbiddenError("You can only delete segments you created.")

        now = datetime.now(UTC)
        seg.deleted_at = now
        seg.deleted_by = ctx.user.id
        self.audit.log(
            actor_id=ctx.user.id,
            action="EVIDENCE_SEGMENT_DELETED",
            entity="evidence",
            entity_id=locked.id,
            old={
                "segment_id": seg.id,
                "criterion_id": seg.criterion_id,
                "start_sec": seg.start_sec,
                "end_sec": seg.end_sec,
            },
            new={"deleted_at": now.isoformat()},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

    def list_comments(
        self, ctx: RequestContext, evidence_id: int
    ) -> list[EvidenceCommentRead]:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot view evidence comments.")
        row = self.repo.get_evidence_by_id(evidence_id)
        if row is None:
            raise NotFoundError("Evidence record not found.")
        assignment = self.assessment_repo.get_by_id(row.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_viewer_access(ctx, assignment)

        comments = self.repo.list_comments(row.id)
        names = self._user_names_by_id({c.author_id for c in comments})
        return [
            EvidenceCommentRead(
                id=c.id,
                evidence_id=c.evidence_id,
                author_id=c.author_id,
                author_name=names.get(c.author_id),
                at_sec=c.at_sec,
                body=c.body,
                created_at=c.created_at,
            )
            for c in comments
        ]

    def create_comment(
        self,
        ctx: RequestContext,
        evidence_id: int,
        payload: EvidenceCommentCreateRequest,
    ) -> EvidenceCommentRead:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can post evidence comments.")
        if len(payload.body) > settings.EVIDENCE_COMMENT_MAX_LENGTH:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Comment body cannot exceed {settings.EVIDENCE_COMMENT_MAX_LENGTH} characters.",
            )

        locked = self.repo.get_evidence_for_update(evidence_id)
        if locked is None:
            raise NotFoundError("Evidence record not found.")
        assignment = self.assessment_repo.get_by_id(locked.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_review_write(ctx, assignment, allow_under_review=True)

        if locked.status in ("UPLOADING", "UPLOAD_FAILED", "PROCESSING_FAILED", "SUPERSEDED"):
            raise ConflictError(
                f"Comments cannot be added to evidence in status '{locked.status}'."
            )

        if payload.at_sec is not None:
            if locked.type not in ("VIDEO", "AUDIO"):
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    "Timestamp anchor (at_sec) is only valid for VIDEO and AUDIO evidence.",
                )
            known_dur = self._known_media_duration_sec(locked)
            if known_dur is not None:
                max_sec = int(math.ceil(known_dur))
                if payload.at_sec > max_sec:
                    raise AppError(
                        422,
                        "VALIDATION_ERROR",
                        f"Timestamp at_sec ({payload.at_sec}s) exceeds duration ({max_sec}s).",
                    )

        max_comments = settings.EVIDENCE_COMMENT_MAX_PER_EVIDENCE
        if self.repo.count_comments(locked.id) >= max_comments:
            raise ConflictError(
                f"Maximum of {max_comments} comments per evidence reached."
            )

        now = datetime.now(UTC)
        comment = self.repo.add_comment(
            EvidenceComment(
                evidence_id=locked.id,
                author_id=ctx.user.id,
                at_sec=payload.at_sec,
                body=payload.body,
                created_at=now,
            )
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="EVIDENCE_COMMENT_ADDED",
            entity="evidence",
            entity_id=locked.id,
            new={"comment_id": comment.id, "at_sec": comment.at_sec},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(comment)
        return EvidenceCommentRead(
            id=comment.id,
            evidence_id=comment.evidence_id,
            author_id=comment.author_id,
            author_name=ctx.user.name,
            at_sec=comment.at_sec,
            body=comment.body,
            created_at=comment.created_at,
        )

    def get_evidence_history(
        self, ctx: RequestContext, evidence_id: int
    ) -> EvidenceHistoryResponse:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot view evidence verification history.")
        row = self.repo.get_evidence_by_id(evidence_id)
        if row is None:
            raise NotFoundError("Evidence record not found.")
        assignment = self.assessment_repo.get_by_id(row.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_viewer_access(ctx, assignment)

        verifications = self.repo.list_verifications(row.id)
        segments = self.repo.list_segments(row.id, include_deleted=True)
        comments = self.repo.list_comments(row.id)

        user_ids: set[int] = (
            {v.verifier_id for v in verifications}
            | {s.created_by for s in segments}
            | {c.author_id for c in comments}
        )
        names = self._user_names_by_id(user_ids)

        crit_ids = {s.criterion_id for s in segments}
        crit_map: dict[int, PerformanceCriterion] = {}
        if crit_ids:
            crit_rows = self.db.scalars(
                select(PerformanceCriterion).where(PerformanceCriterion.id.in_(list(crit_ids)))
            ).all()
            crit_map = {c.id: c for c in crit_rows}

        flags_rows = self.db.scalars(
            select(EvidenceIntegrityFlag)
            .where(EvidenceIntegrityFlag.evidence_id == row.id)
            .order_by(EvidenceIntegrityFlag.created_at.asc(), EvidenceIntegrityFlag.id.asc())
        ).all()

        return EvidenceHistoryResponse(
            evidence=_evidence_to_read(row),
            # Boolean only; never leaks FRAUD_SIGNAL tag, duplicate_of id, or other worker identity.
            possible_duplicate=bool(row.duplicate_of is not None),
            verifications=[
                self._verification_to_read(v, verifier_name=names.get(v.verifier_id))
                for v in verifications
            ],
            segments=[
                self._segment_to_read(
                    s,
                    primary_criterion_id=row.criterion_id,
                    criterion=crit_map.get(s.criterion_id),
                    author_name=names.get(s.created_by),
                )
                for s in segments
            ],
            comments=[
                EvidenceCommentRead(
                    id=c.id,
                    evidence_id=c.evidence_id,
                    author_id=c.author_id,
                    author_name=names.get(c.author_id),
                    at_sec=c.at_sec,
                    body=c.body,
                    created_at=c.created_at,
                )
                for c in comments
            ],
            integrity_flags=[
                EvidenceIntegrityFlagRead(
                    id=f.id,
                    evidence_id=f.evidence_id,
                    assignment_id=f.assignment_id,
                    flag_type=f.flag_type,
                    severity="ADVISORY",
                    explanation=f.explanation,
                    thresholds_json=dict(f.thresholds_json or {}),
                    details_json=dict(f.details_json or {}),
                    created_at=f.created_at,
                )
                for f in flags_rows
            ],
        )

    def list_evidence_integrity_flags(
        self, ctx: RequestContext, evidence_id: int
    ) -> list[EvidenceIntegrityFlagRead]:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot view evidence integrity flags.")
        row = self.repo.get_evidence_by_id(evidence_id)
        if row is None:
            raise NotFoundError("Evidence record not found.")
        assignment = self.assessment_repo.get_by_id(row.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_viewer_access(ctx, assignment)
        flags = self.db.scalars(
            select(EvidenceIntegrityFlag)
            .where(EvidenceIntegrityFlag.evidence_id == row.id)
            .order_by(EvidenceIntegrityFlag.created_at.asc(), EvidenceIntegrityFlag.id.asc())
        ).all()
        return [
            EvidenceIntegrityFlagRead(
                id=f.id,
                evidence_id=f.evidence_id,
                assignment_id=f.assignment_id,
                flag_type=f.flag_type,
                severity="ADVISORY",
                explanation=f.explanation,
                thresholds_json=dict(f.thresholds_json or {}),
                details_json=dict(f.details_json or {}),
                created_at=f.created_at,
            )
            for f in flags
        ]

    def list_assignment_integrity_flags(
        self, ctx: RequestContext, assignment_id: int
    ) -> list[EvidenceIntegrityFlagRead]:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot view assessment integrity flags.")
        assignment = self.assessment_repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_viewer_access(ctx, assignment)
        flags = self.db.scalars(
            select(EvidenceIntegrityFlag)
            .where(EvidenceIntegrityFlag.assignment_id == assignment.id)
            .order_by(EvidenceIntegrityFlag.created_at.asc(), EvidenceIntegrityFlag.id.asc())
        ).all()
        return [
            EvidenceIntegrityFlagRead(
                id=f.id,
                evidence_id=f.evidence_id,
                assignment_id=f.assignment_id,
                flag_type=f.flag_type,
                severity="ADVISORY",
                explanation=f.explanation,
                thresholds_json=dict(f.thresholds_json or {}),
                details_json=dict(f.details_json or {}),
                created_at=f.created_at,
            )
            for f in flags
        ]

    def list_admin_evidence(
        self,
        ctx: RequestContext,
        *,
        status: str | None = None,
        evidence_type: str | None = None,
        assignment_id: int | None = None,
        worker_id: int | None = None,
        assessor_id: int | None = None,
        possible_duplicate: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AdminEvidenceListResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only ADMIN users may view admin evidence listings.")

        rows, total = self.repo.list_admin_evidence(
            status=status,
            evidence_type=evidence_type,
            assignment_id=assignment_id,
            worker_id=worker_id,
            assessor_id=assessor_id,
            possible_duplicate=possible_duplicate,
            limit=limit,
            offset=offset,
        )
        if not rows:
            return AdminEvidenceListResponse(items=[], total=total, limit=limit, offset=offset)

        assn_ids = {r.assignment_id for r in rows}
        crit_ids = {r.criterion_id for r in rows}
        ev_ids = [r.id for r in rows]

        assignments = {
            a.id: a
            for a in self.db.scalars(
                select(AssessmentAssignment)
                .where(AssessmentAssignment.id.in_(list(assn_ids)))
                .options(
                    selectinload(AssessmentAssignment.worker),
                    selectinload(AssessmentAssignment.assessor),
                    selectinload(AssessmentAssignment.qualification),
                )
            ).all()
        }
        criteria = {
            c.id: c
            for c in self.db.scalars(
                select(PerformanceCriterion).where(PerformanceCriterion.id.in_(list(crit_ids)))
            ).all()
        }

        vers = list(
            self.db.scalars(
                select(EvidenceVerification)
                .where(EvidenceVerification.evidence_id.in_(ev_ids))
                .order_by(EvidenceVerification.created_at.desc(), EvidenceVerification.id.desc())
            ).all()
        )
        latest_ver_by_ev: dict[int, EvidenceVerification] = {}
        for v in vers:
            latest_ver_by_ev.setdefault(v.evidence_id, v)

        user_ids: set[int] = {v.verifier_id for v in latest_ver_by_ev.values()}
        for a in assignments.values():
            if a.worker is not None:
                user_ids.add(a.worker.user_id)
            if a.assessor is not None:
                user_ids.add(a.assessor.user_id)
        names = self._user_names_by_id(user_ids)

        items: list[AdminEvidenceListItem] = []
        for row in rows:
            assn = assignments.get(row.assignment_id)
            crit = criteria.get(row.criterion_id)
            worker_name = (
                names.get(assn.worker.user_id, f"Worker #{row.worker_id}")
                if assn is not None and assn.worker is not None
                else f"Worker #{row.worker_id}"
            )
            assessor_name = (
                names.get(assn.assessor.user_id)
                if assn is not None and assn.assessor is not None
                else None
            )
            latest_ver = latest_ver_by_ev.get(row.id)
            items.append(
                AdminEvidenceListItem(
                    evidence=_evidence_to_read(row),
                    worker_name=worker_name,
                    assessor_id=assn.assessor_id if assn is not None else None,
                    assessor_name=assessor_name,
                    assignment_status=assn.status if assn is not None else "UNKNOWN",
                    qualification_code=(
                        assn.qualification.code
                        if assn is not None and assn.qualification is not None
                        else ""
                    ),
                    criterion_code=(
                        crit.criterion_code if crit is not None else str(row.criterion_id)
                    ),
                    possible_duplicate=bool(row.duplicate_of is not None),
                    latest_verification=(
                        self._verification_to_read(
                            latest_ver, verifier_name=names.get(latest_ver.verifier_id)
                        )
                        if latest_ver is not None
                        else None
                    ),
                )
            )
        return AdminEvidenceListResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    def list_admin_rejected_missing(
        self,
        ctx: RequestContext,
        *,
        assignment_status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AdminRejectedMissingResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only ADMIN users may view rejected or missing evidence gaps.")

        pairs, total = self.repo.list_admin_rejected_missing_pairs(
            assignment_status=assignment_status,
            limit=limit,
            offset=offset,
        )
        if not pairs:
            return AdminRejectedMissingResponse(items=[], total=total, limit=limit, offset=offset)

        assn_ids = {a.id for a, _ in pairs}
        crit_ids = {c.id for _, c in pairs}

        ev_rows = list(
            self.db.scalars(
                select(Evidence).where(
                    Evidence.assignment_id.in_(list(assn_ids)),
                    Evidence.criterion_id.in_(list(crit_ids)),
                )
            ).all()
        )
        ev_by_pair: dict[tuple[int, int], list[Evidence]] = {}
        rejected_ev_ids: list[int] = []
        for ev in ev_rows:
            ev_by_pair.setdefault((ev.assignment_id, ev.criterion_id), []).append(ev)
            if ev.status in ("REJECTED", "ADDITIONAL_EVIDENCE_REQUIRED"):
                rejected_ev_ids.append(ev.id)

        latest_comment_by_ev: dict[int, str | None] = {}
        if rejected_ev_ids:
            ver_rows = list(
                self.db.scalars(
                    select(EvidenceVerification)
                    .where(EvidenceVerification.evidence_id.in_(rejected_ev_ids))
                    .order_by(
                        EvidenceVerification.created_at.desc(),
                        EvidenceVerification.id.desc(),
                    )
                ).all()
            )
            for v in ver_rows:
                latest_comment_by_ev.setdefault(v.evidence_id, v.comment)

        assns_loaded = {
            a.id: a
            for a in self.db.scalars(
                select(AssessmentAssignment)
                .where(AssessmentAssignment.id.in_(list(assn_ids)))
                .options(
                    selectinload(AssessmentAssignment.worker),
                    selectinload(AssessmentAssignment.assessor),
                    selectinload(AssessmentAssignment.qualification),
                )
            ).all()
        }
        user_ids: set[int] = set()
        for a in assns_loaded.values():
            if a.worker is not None:
                user_ids.add(a.worker.user_id)
            if a.assessor is not None:
                user_ids.add(a.assessor.user_id)
        names = self._user_names_by_id(user_ids)

        items: list[AdminRejectedMissingItem] = []
        for assn_ref, crit in pairs:
            assn = assns_loaded.get(assn_ref.id, assn_ref)
            pair_evs = ev_by_pair.get((assn.id, crit.id), [])
            usable_count = sum(1 for e in pair_evs if is_usable_evidence_status(e.status))
            rejected_evs = [e for e in pair_evs if e.status == "REJECTED"]
            add_req_evs = [e for e in pair_evs if e.status == "ADDITIONAL_EVIDENCE_REQUIRED"]

            latest_comment: str | None = None
            for ev in sorted(rejected_evs + add_req_evs, key=lambda x: x.id, reverse=True):
                c = latest_comment_by_ev.get(ev.id)
                if c:
                    latest_comment = c
                    break

            worker_name = (
                names.get(assn.worker.user_id, f"Worker #{assn.worker_id}")
                if getattr(assn, "worker", None) is not None
                else f"Worker #{assn.worker_id}"
            )
            assessor_name = (
                names.get(assn.assessor.user_id)
                if getattr(assn, "assessor", None) is not None
                else None
            )
            qual_code = (
                assn.qualification.code
                if getattr(assn, "qualification", None) is not None
                else ""
            )

            items.append(
                AdminRejectedMissingItem(
                    assignment_id=assn.id,
                    assignment_status=assn.status,
                    worker_id=assn.worker_id,
                    worker_name=worker_name,
                    assessor_name=assessor_name,
                    qualification_code=qual_code,
                    criterion_id=crit.id,
                    criterion_code=crit.criterion_code,
                    criterion_description=crit.description,
                    mandatory=crit.mandatory,
                    safety_critical=crit.safety_critical,
                    missing_usable_evidence=(usable_count == 0),
                    rejected_count=len(rejected_evs),
                    additional_evidence_required_count=len(add_req_evs),
                    latest_rejection_comment=latest_comment,
                )
            )
        return AdminRejectedMissingResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    def _ensure_retention_defaults(self) -> list[EvidenceRetentionSetting]:
        rows = self.repo.list_retention_settings()
        existing_types = {r.evidence_type for r in rows}
        defaults = {
            "VIDEO": 1825,
            "PHOTO": 1825,
            "AUDIO": 1825,
            "DOC": 2555,
        }
        missing = [t for t in defaults if t not in existing_types]
        if missing:
            now = datetime.now(UTC)
            note = (
                "Default policy baseline; confirm legal and statutory retention requirements "
                "before enabling automated deletion."
            )
            for et in missing:
                self.db.add(
                    EvidenceRetentionSetting(
                        evidence_type=et,
                        retention_days=defaults[et],
                        notes=note,
                        updated_at=now,
                    )
                )
            self.db.commit()
            rows = self.repo.list_retention_settings()
        return rows

    def get_retention_settings(
        self, ctx: RequestContext
    ) -> list[EvidenceRetentionSettingRead]:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only ADMIN users may view evidence retention settings.")
        rows = self._ensure_retention_defaults()
        return [EvidenceRetentionSettingRead.model_validate(r) for r in rows]

    def update_retention_settings(
        self,
        ctx: RequestContext,
        payload: EvidenceRetentionUpdateRequest,
    ) -> list[EvidenceRetentionSettingRead]:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only ADMIN users may update evidence retention settings.")

        self._ensure_retention_defaults()

        seen_types: set[str] = set()
        for item in payload.items:
            if item.evidence_type in seen_types:
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    f"Duplicate evidence_type '{item.evidence_type}' in request.",
                )
            seen_types.add(item.evidence_type)
            if (
                item.retention_days < settings.EVIDENCE_RETENTION_MIN_DAYS
                or item.retention_days > settings.EVIDENCE_RETENTION_MAX_DAYS
            ):
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    f"retention_days must be between {settings.EVIDENCE_RETENTION_MIN_DAYS} "
                    f"and {settings.EVIDENCE_RETENTION_MAX_DAYS}.",
                )

        now = datetime.now(UTC)
        old_state: dict[str, Any] = {}
        new_state: dict[str, Any] = {"reason": payload.reason, "changes": {}}
        for item in payload.items:
            row = self.repo.get_retention_setting_for_update(item.evidence_type)
            if row is None:
                raise NotFoundError(
                    f"Retention setting for '{item.evidence_type}' was not found."
                )
            old_state[item.evidence_type] = {
                "retention_days": row.retention_days,
                "notes": row.notes,
            }
            row.retention_days = item.retention_days
            if item.notes is not None:
                row.notes = item.notes
            row.updated_by = ctx.user.id
            row.updated_at = now
            new_state["changes"][item.evidence_type] = {
                "retention_days": row.retention_days,
                "notes": row.notes,
            }

        self.audit.log(
            actor_id=ctx.user.id,
            action="EVIDENCE_RETENTION_POLICY_UPDATED",
            entity="evidence_retention_settings",
            entity_id="policy",
            old=old_state,
            new=new_state,
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return [
            EvidenceRetentionSettingRead.model_validate(r)
            for r in self.repo.list_retention_settings()
        ]
