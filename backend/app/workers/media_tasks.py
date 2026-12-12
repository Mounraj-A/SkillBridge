import hashlib
import logging
import os
import tempfile
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from botocore.exceptions import ClientError
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.file_validation import validate_evidence_magic_and_mime
from app.core.storage import ObjectStorage, get_object_storage
from app.db.session import SessionLocal
from app.modules.assessments import models as _assessment_models  # noqa: F401
from app.modules.assessments.models import AssessmentAssignment
from app.modules.assessors import models as _assessor_models  # noqa: F401
from app.modules.audit.service import AuditService
from app.modules.evidence.events import publish_evidence_status_event
from app.modules.evidence.integrity import evaluate_probe_metadata_integrity_flag
from app.modules.evidence.media_processor import (
    MediaDefectError,
    MediaTechnicalError,
    check_free_disk,
    process_audio_file,
    process_document_file,
    process_photo_file,
    process_video_file,
)
from app.modules.evidence.models import Evidence, UploadSession
from app.modules.evidence.repository import EvidenceRepository
from app.modules.evidence.scanner import (
    ClamdScanner,
    MalwareScanner,
    ScannerTechnicalError,
    ScannerUnreachableError,
    ScanResult,
)
from app.modules.evidence.state_machine import transition_evidence_status
from app.modules.governance.ai_logging import track_ai_call
from app.modules.qualifications import models as _qualification_models  # noqa: F401
from app.modules.users import models as _user_models  # noqa: F401
from app.modules.users.models import Role, User
from app.modules.workers import models as _worker_models  # noqa: F401
from app.workers.celery_app import celery_app

logger = logging.getLogger("skillbridge.workers.media_tasks")


def _compute_file_sha256(file_path: str) -> str:
    hasher = hashlib.sha256()
    with open(file_path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _active_admin_user_ids(session: Session) -> list[int]:
    stmt = (
        select(User.id)
        .join(Role, User.role_id == Role.id)
        .where(Role.name == "ADMIN", User.status == "ACTIVE")
    )
    return [int(uid) for uid in session.scalars(stmt).all()]


def _record_step(
    log_entries: list[dict[str, Any]],
    *,
    step: str,
    result: str,
    started_monotonic: float,
    detail: str | None = None,
    duration_source: str | None = None,
) -> None:
    duration_ms = round((time.perf_counter() - started_monotonic) * 1000.0, 2)
    entry: dict[str, Any] = {
        "step": step,
        "result": result,
        "duration_ms": duration_ms,
    }
    if detail is not None:
        entry["detail"] = detail
    if duration_source is not None:
        entry["duration_source"] = duration_source
    log_entries.append(entry)


def _handle_quarantine(
    *,
    session: Session,
    repo: EvidenceRepository,
    audit: AuditService,
    storage: ObjectStorage,
    evidence_id: int,
    attempt_token: uuid.UUID,
    storage_key: str,
    signature: str | None,
    step_log: list[dict[str, Any]],
    assessor_id: int | None,
    assignment_id: int,
    now: datetime,
) -> dict[str, Any]:
    """Move infected file to quarantine/ prefix, notify admins (id only), and fail permanently."""
    ext = Path(storage_key).suffix or ".bin"
    quarantine_key = (
        f"{settings.EVIDENCE_QUARANTINE_PREFIX}"
        f"{now.year:04d}/{now.month:02d}/{uuid.uuid4().hex}{ext}"
    )

    locked = repo.get_evidence_for_update(evidence_id)
    if locked is None or locked.processing_token != attempt_token or locked.status != "PROCESSING":
        return {"evidence_id": evidence_id, "status": "STALE_ATTEMPT_ABORTED"}

    storage.copy_object(source_key=storage_key, dest_key=quarantine_key)
    storage.delete_object(storage_key)
    storage.delete_prefix(f"derivatives/{evidence_id}/")

    locked.storage_key = None
    locked.playback_key = None
    locked.thumbnail_keys = None
    locked.scan_status = "INFECTED"
    existing_flags = dict(locked.flags or {})
    existing_flags["malware_detected"] = True
    locked.flags = existing_flags
    locked.processing_log = list(locked.processing_log or []) + step_log

    transition_evidence_status(
        locked, to_status="UPLOAD_FAILED", reason="MALWARE_DETECTED", now=now
    )

    audit.log(
        actor_id=locked.captured_by,
        action="EVIDENCE_MALWARE_DETECTED",
        entity="evidence",
        entity_id=locked.id,
        old={"status": "PROCESSING"},
        new={
            "status": "UPLOAD_FAILED",
            "reason": "MALWARE_DETECTED",
            "signature": signature,
            "quarantine_key": quarantine_key,
        },
    )

    admin_ids = _active_admin_user_ids(session)
    if admin_ids:
        from app.modules.notifications.service import NotificationService

        nsvc = NotificationService(session)
        for uid in admin_ids:
            nsvc.create_notification(
                user_id=uid,
                notification_type="EVIDENCE_MALWARE_QUARANTINED",
                title="Malware detected in evidence upload",
                body=f"Evidence #{locked.id} failed malware scanning and was quarantined.",
                entity_type="evidence",
                entity_id=str(locked.id),
            )

    session.commit()
    publish_evidence_status_event(
        evidence_id=evidence_id,
        assignment_id=assignment_id,
        assessor_id=assessor_id,
        status="UPLOAD_FAILED",
        reason_code="MALWARE_DETECTED",
    )
    return {
        "evidence_id": evidence_id,
        "status": "UPLOAD_FAILED",
        "reason": "MALWARE_DETECTED",
    }


def _persist_failure(
    *,
    session: Session,
    repo: EvidenceRepository,
    audit: AuditService,
    storage: ObjectStorage,
    evidence_id: int,
    attempt_token: uuid.UUID,
    to_status: str,
    reason_code: str,
    message: str,
    step_log: list[dict[str, Any]],
    assessor_id: int | None,
    assignment_id: int,
) -> bool:
    locked = repo.get_evidence_for_update(evidence_id)
    if locked is None or locked.processing_token != attempt_token:
        return False

    storage.delete_prefix(f"derivatives/{evidence_id}/")
    locked.processing_log = list(locked.processing_log or []) + step_log
    old_status = locked.status

    if to_status == "UPLOAD_FAILED":
        transition_evidence_status(locked, to_status="UPLOAD_FAILED", reason=reason_code)
    else:
        transition_evidence_status(
            locked,
            to_status="PROCESSING_FAILED",
            error=f"{reason_code}: {message}",
        )

    audit.log(
        actor_id=locked.captured_by,
        action="EVIDENCE_PROCESSING_FAILED",
        entity="evidence",
        entity_id=locked.id,
        old={"status": old_status},
        new={
            "status": to_status,
            "reason_code": reason_code,
            "attempt": locked.processing_attempts,
            "error": message[:500],
        },
    )
    session.commit()
    publish_evidence_status_event(
        evidence_id=evidence_id,
        assignment_id=assignment_id,
        assessor_id=assessor_id,
        status=to_status,
        reason_code=reason_code,
    )
    return True


class RetryableMediaError(RuntimeError):
    """Internal wrapper telling Celery to schedule exponential retry."""

    def __init__(self, reason_code: str, message: str, attempt: int) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message
        self.attempt = attempt


def run_process_evidence_task(
    evidence_id: int,
    *,
    expected_token: str | None = None,
    db: Session | None = None,
    storage: ObjectStorage | None = None,
    scanner: MalwareScanner | None = None,
    raise_on_retryable: bool = False,
) -> dict[str, Any]:
    """
    Execute the full idempotent evidence security & media transcoding pipeline.

    Uses a per-attempt ``processing_token`` stored on the locked row before heavy
    subprocess work begins; final derivative writes and status updates abort cleanly
    if a newer attempt has rotated the token.
    """
    owns_session = db is None
    session = db or SessionLocal()
    active_storage = storage or get_object_storage()
    active_scanner: MalwareScanner = scanner or ClamdScanner(
        host=settings.CLAMAV_HOST,
        port=settings.CLAMAV_PORT,
        timeout_seconds=settings.CLAMAV_TIMEOUT_SECONDS,
    )

    attempt_token: uuid.UUID | None = None
    attempt_num = 0
    assignment_id = 0
    assessor_id: int | None = None
    step_log: list[dict[str, Any]] = []

    try:
        repo = EvidenceRepository(session)
        audit = AuditService(session)

        # Phase 1: Acquire ownership cleanly under row lock without holding lock during FFmpeg.
        row = repo.get_evidence_for_update(evidence_id)
        if row is None:
            return {"evidence_id": evidence_id, "status": "NOT_FOUND"}

        assignment = session.scalar(
            select(AssessmentAssignment).where(AssessmentAssignment.id == row.assignment_id)
        )
        assignment_id = row.assignment_id
        assessor_id = assignment.assessor_id if assignment is not None else None

        if row.status in (
            "PENDING_VERIFICATION",
            "VERIFIED",
            "REJECTED",
            "ADDITIONAL_EVIDENCE_REQUIRED",
            "SUPERSEDED",
            "UPLOAD_FAILED",
        ):
            return {
                "evidence_id": evidence_id,
                "status": row.status,
                "idempotent_skip": True,
            }

        if row.status == "PROCESSING" and (
            expected_token is None or str(row.processing_token or "") != expected_token
        ):
            return {"evidence_id": evidence_id, "status": "ALREADY_PROCESSING"}

        if not row.storage_key:
            transition_evidence_status(
                row, to_status="UPLOAD_FAILED", reason="MISSING_STORAGE_KEY"
            )
            audit.log(
                actor_id=row.captured_by,
                action="EVIDENCE_PROCESSING_FAILED",
                entity="evidence",
                entity_id=row.id,
                old={"status": "UPLOADED"},
                new={"status": "UPLOAD_FAILED", "reason_code": "MISSING_STORAGE_KEY"},
            )
            session.commit()
            publish_evidence_status_event(
                evidence_id=evidence_id,
                assignment_id=assignment_id,
                assessor_id=assessor_id,
                status="UPLOAD_FAILED",
                reason_code="MISSING_STORAGE_KEY",
            )
            return {"evidence_id": evidence_id, "status": "UPLOAD_FAILED"}

        now = datetime.now(UTC)
        attempt_token = uuid.uuid4()
        row.processing_attempts += 1
        attempt_num = row.processing_attempts
        row.processing_started_at = now
        row.processing_error = None
        if row.status != "PROCESSING":
            transition_evidence_status(row, to_status="PROCESSING", now=now)
        row.processing_token = attempt_token

        storage_key = row.storage_key
        evidence_type = row.type
        declared_mime = row.mime
        expected_sha256 = row.sha256
        expected_size = row.size_bytes
        captured_at = row.captured_at
        client_duration_sec = row.duration_sec

        audit.log(
            actor_id=row.captured_by,
            action="EVIDENCE_PROCESSING_STARTED",
            entity="evidence",
            entity_id=row.id,
            new={"status": "PROCESSING", "attempt": attempt_num, "token": str(attempt_token)},
        )
        session.commit()
        publish_evidence_status_event(
            evidence_id=evidence_id,
            assignment_id=assignment_id,
            assessor_id=assessor_id,
            status="PROCESSING",
        )

        # Phase 2: Isolated temp directory processing (non-blocking DB, strict resource caps).
        with tempfile.TemporaryDirectory(prefix="sb_media_") as tmp_dir:
            check_free_disk(tmp_dir, expected_size)
            local_orig = os.path.join(tmp_dir, f"source_{evidence_id}")

            t0 = time.perf_counter()
            try:
                downloaded_size = active_storage.download_to_file(storage_key, local_orig)
            except ClientError as exc:
                raise MediaTechnicalError("STORAGE_ERROR", f"MinIO download failed: {exc}") from exc

            if downloaded_size != expected_size:
                _record_step(
                    step_log,
                    step="validate_object",
                    result="FAILED",
                    started_monotonic=t0,
                    detail="SIZE_MISMATCH",
                )
                raise MediaDefectError(
                    "SIZE_MISMATCH",
                    f"Stored object size {downloaded_size} != expected {expected_size}.",
                )

            with open(local_orig, "rb") as fh:
                header = fh.read(4096)
                fh.seek(0)
                try:
                    validate_evidence_magic_and_mime(
                        header=header,
                        evidence_type=evidence_type,
                        declared_mime=declared_mime,
                        fileobj=fh,
                    )
                except Exception as exc:
                    _record_step(
                        step_log,
                        step="validate_object",
                        result="FAILED",
                        started_monotonic=t0,
                        detail="MAGIC_MISMATCH",
                    )
                    raise MediaDefectError("MAGIC_MISMATCH", str(exc)) from exc
            _record_step(step_log, step="validate_object", result="OK", started_monotonic=t0)

            # Step B: ClamAV malware scan
            t_scan = time.perf_counter()
            try:
                scan_res = active_scanner.scan_file(local_orig)
            except ScannerUnreachableError as exc:
                if (
                    settings.ENVIRONMENT.strip().lower() != "production"
                    and settings.CLAMAV_DEV_ALLOW_SKIP
                ):
                    logger.warning(
                        "ClamAV daemon unreachable in non-production; skipping malware scan "
                        "per CLAMAV_DEV_ALLOW_SKIP=True",
                        extra={"evidence_id": evidence_id, "error": str(exc)},
                    )
                    scan_res = ScanResult(status="SKIPPED_DEV")
                else:
                    _record_step(
                        step_log,
                        step="malware_scan",
                        result="FAILED",
                        started_monotonic=t_scan,
                        detail="CLAMAV_UNREACHABLE",
                    )
                    raise MediaTechnicalError("CLAMAV_UNREACHABLE", str(exc)) from exc
            except ScannerTechnicalError as exc:
                _record_step(
                    step_log,
                    step="malware_scan",
                    result="FAILED",
                    started_monotonic=t_scan,
                    detail="SCANNER_ERROR",
                )
                raise MediaTechnicalError("SCANNER_ERROR", str(exc)) from exc

            if scan_res.status == "INFECTED":
                _record_step(
                    step_log,
                    step="malware_scan",
                    result="INFECTED",
                    started_monotonic=t_scan,
                    detail=scan_res.signature,
                )
                return _handle_quarantine(
                    session=session,
                    repo=repo,
                    audit=audit,
                    storage=active_storage,
                    evidence_id=evidence_id,
                    attempt_token=attempt_token,
                    storage_key=storage_key,
                    signature=scan_res.signature,
                    step_log=step_log,
                    assessor_id=assessor_id,
                    assignment_id=assignment_id,
                    now=datetime.now(UTC),
                )

            _record_step(
                step_log,
                step="malware_scan",
                result=scan_res.status,
                started_monotonic=t_scan,
            )

            # Step C: Re-verify SHA-256
            t_sha = time.perf_counter()
            actual_sha256 = _compute_file_sha256(local_orig)
            if actual_sha256 != expected_sha256:
                _record_step(
                    step_log,
                    step="verify_sha256",
                    result="FAILED",
                    started_monotonic=t_sha,
                    detail="CHECKSUM_MISMATCH",
                )
                raise MediaDefectError(
                    "CHECKSUM_MISMATCH",
                    "Stored object SHA-256 checksum no longer matches evidence record.",
                )
            _record_step(step_log, step="verify_sha256", result="OK", started_monotonic=t_sha)

            # Step D/E/F/G: Probe, transcode derivatives, strip EXIF, optional quality check
            t_media = time.perf_counter()
            if evidence_type == "VIDEO":
                with track_ai_call("media_quality", db=session):
                    proc_res = process_video_file(
                        local_orig,
                        work_dir=tmp_dir,
                        assignment_id=assignment_id,
                        captured_at=captured_at,
                        client_duration_sec=client_duration_sec,
                    )
            elif evidence_type == "PHOTO":
                proc_res = process_photo_file(local_orig, work_dir=tmp_dir)
            elif evidence_type == "AUDIO":
                proc_res = process_audio_file(local_orig, client_duration_sec=client_duration_sec)
            elif evidence_type == "DOC":
                proc_res = process_document_file(
                    local_orig, mime=declared_mime, size_bytes=expected_size
                )
            else:
                raise MediaDefectError(
                    "UNSUPPORTED_TYPE", f"Unsupported evidence type '{evidence_type}'."
                )

            dur_source_raw = proc_res.probe.get("duration_source")
            dur_source = str(dur_source_raw) if dur_source_raw is not None else None
            _record_step(
                step_log,
                step="probe_and_derivatives",
                result="OK",
                started_monotonic=t_media,
                detail=(
                    f"thumbs={len(proc_res.thumbnail_paths)};duration_source={dur_source}"
                    if dur_source
                    else f"thumbs={len(proc_res.thumbnail_paths)}"
                ),
                duration_source=dur_source,
            )

            # Phase 3: Lock row cleanly and fence on attempt_token before writing derivatives.
            locked = repo.get_evidence_for_update(evidence_id)
            if (
                locked is None
                or locked.processing_token != attempt_token
                or locked.status != "PROCESSING"
            ):
                return {"evidence_id": evidence_id, "status": "STALE_ATTEMPT_ABORTED"}

            t_up = time.perf_counter()
            playback_key: str | None = None
            thumb_keys: list[str] = []
            try:
                if proc_res.playback_path and proc_res.playback_mime and proc_res.playback_ext:
                    playback_key = f"derivatives/{evidence_id}/playback{proc_res.playback_ext}"
                    pb_size = Path(proc_res.playback_path).stat().st_size
                    with open(proc_res.playback_path, "rb") as pb_fh:
                        active_storage.upload_stream(
                            key=playback_key,
                            fileobj=pb_fh,
                            size_bytes=pb_size,
                            content_type=proc_res.playback_mime,
                        )
                for idx, thumb_path in enumerate(proc_res.thumbnail_paths):
                    t_key = f"derivatives/{evidence_id}/thumb_{idx}.jpg"
                    t_size = Path(thumb_path).stat().st_size
                    with open(thumb_path, "rb") as t_fh:
                        active_storage.upload_stream(
                            key=t_key,
                            fileobj=t_fh,
                            size_bytes=t_size,
                            content_type="image/jpeg",
                        )
                    thumb_keys.append(t_key)
            except ClientError as exc:
                raise MediaTechnicalError(
                    "STORAGE_ERROR", f"Derivative upload failed: {exc}"
                ) from exc

            _record_step(step_log, step="upload_derivatives", result="OK", started_monotonic=t_up)

            done_now = datetime.now(UTC)
            locked.scan_status = scan_res.status
            if scan_res.status == "SKIPPED_DEV":
                flags_copy = dict(locked.flags or {})
                flags_copy["scan_skipped_dev"] = True
                locked.flags = flags_copy

            locked.probe = proc_res.probe
            locked.playback_key = playback_key
            locked.thumbnail_keys = thumb_keys
            locked.quality_flags = proc_res.quality_flags
            locked.processing_log = list(locked.processing_log or []) + step_log

            dur = proc_res.probe.get("duration_sec")
            if dur is not None:
                # Server-probed duration is always authoritative; client field is a hint.
                locked.duration_sec = max(1, int(round(float(dur))))

            transition_evidence_status(locked, to_status="PENDING_VERIFICATION", now=done_now)
            audit.log(
                actor_id=locked.captured_by,
                action="EVIDENCE_PROCESSING_COMPLETED",
                entity="evidence",
                entity_id=locked.id,
                old={"status": "PROCESSING"},
                new={
                    "status": "PENDING_VERIFICATION",
                    "scan_status": scan_res.status,
                    "quality_flags": proc_res.quality_flags,
                    "attempt": attempt_num,
                },
            )
            evaluate_probe_metadata_integrity_flag(
                session,
                evidence=locked,
                probe=proc_res.probe,
                quality_flags=proc_res.quality_flags,
                now=done_now,
            )
            session.commit()
            publish_evidence_status_event(
                evidence_id=evidence_id,
                assignment_id=assignment_id,
                assessor_id=assessor_id,
                status="PENDING_VERIFICATION",
            )
            return {
                "evidence_id": evidence_id,
                "status": "PENDING_VERIFICATION",
                "quality_flags": proc_res.quality_flags,
            }

    except MediaDefectError as exc:
        session.rollback()
        if attempt_token is not None:
            _persist_failure(
                session=session,
                repo=EvidenceRepository(session),
                audit=AuditService(session),
                storage=active_storage,
                evidence_id=evidence_id,
                attempt_token=attempt_token,
                to_status="UPLOAD_FAILED",
                reason_code=exc.reason_code,
                message=exc.message,
                step_log=step_log,
                assessor_id=assessor_id,
                assignment_id=assignment_id,
            )
        return {"evidence_id": evidence_id, "status": "UPLOAD_FAILED", "reason": exc.reason_code}

    except (MediaTechnicalError, SoftTimeLimitExceeded, Exception) as exc:
        session.rollback()
        reason_code = (
            exc.reason_code
            if isinstance(exc, MediaTechnicalError)
            else "SOFT_TIME_LIMIT"
            if isinstance(exc, SoftTimeLimitExceeded)
            else "WORKER_ERROR"
        )
        msg = str(exc)
        logger.warning(
            "Technical failure processing evidence",
            extra={
                "evidence_id": evidence_id,
                "attempt": attempt_num,
                "reason_code": reason_code,
                "error": msg,
            },
        )
        persisted = False
        if attempt_token is not None:
            persisted = _persist_failure(
                session=session,
                repo=EvidenceRepository(session),
                audit=AuditService(session),
                storage=active_storage,
                evidence_id=evidence_id,
                attempt_token=attempt_token,
                to_status="PROCESSING_FAILED",
                reason_code=reason_code,
                message=msg,
                step_log=step_log,
                assessor_id=assessor_id,
                assignment_id=assignment_id,
            )

        if (
            persisted
            and raise_on_retryable
            and attempt_num < settings.MEDIA_MAX_PROCESSING_ATTEMPTS
        ):
            raise RetryableMediaError(reason_code, msg, attempt_num) from exc

        return {
            "evidence_id": evidence_id,
            "status": "PROCESSING_FAILED" if persisted else "STALE_ATTEMPT_ABORTED",
            "reason": reason_code,
        }
    finally:
        if owns_session:
            session.close()


@celery_app.task(
    bind=True,
    name="media.process_evidence",
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=settings.MEDIA_TASK_SOFT_TIME_LIMIT_SECONDS,
    time_limit=settings.MEDIA_TASK_TIME_LIMIT_SECONDS,
    max_retries=settings.MEDIA_MAX_PROCESSING_ATTEMPTS,
)
def process_evidence(
    self: Any, evidence_id: int, expected_token: str | None = None
) -> dict[str, Any]:
    """Celery task executing media validation, scanning, transcode, and derivative upload."""
    try:
        return run_process_evidence_task(
            evidence_id,
            expected_token=expected_token,
            raise_on_retryable=True,
        )
    except RetryableMediaError as exc:
        countdown = min(300, 15 * (2 ** max(0, exc.attempt - 1)))
        raise self.retry(exc=exc, countdown=countdown) from exc


def run_sweep_stuck_processing_evidence(
    *,
    db: Session | None = None,
    now: datetime | None = None,
    dispatch_enqueue: bool = True,
) -> dict[str, int]:
    """
    Recover evidence stuck in ``PROCESSING`` (> stuck threshold > hard limit) OR
    stuck in ``UPLOADED`` (> lost-enqueue threshold) with attempt counting.
    """
    owns_session = db is None
    session = db or SessionLocal()
    current_now = now or datetime.now(UTC)

    stuck_cutoff = current_now - timedelta(seconds=settings.MEDIA_STUCK_THRESHOLD_SECONDS)
    lost_cutoff = current_now - timedelta(seconds=settings.MEDIA_UPLOADED_LOST_ENQUEUE_SECONDS)

    requeue_ids: list[int] = []
    failed_events: list[tuple[int, int, int | None, str]] = []
    requeued_processing = 0
    requeued_uploaded = 0
    marked_failed = 0

    try:
        audit = AuditService(session)

        # 1. Recover items stuck in PROCESSING beyond threshold.
        stuck_stmt = (
            select(Evidence)
            .where(
                Evidence.status == "PROCESSING",
                Evidence.processing_started_at.is_not(None),
                Evidence.processing_started_at <= stuck_cutoff,
            )
            .options(selectinload(Evidence.assignment))
            .order_by(Evidence.processing_started_at.asc())
            .limit(100)
            .with_for_update(of=Evidence, skip_locked=True)
        )
        for ev in session.scalars(stuck_stmt).all():
            assessor_id = ev.assignment.assessor_id if ev.assignment else None
            log_copy = list(ev.processing_log or [])
            if ev.processing_attempts < settings.MEDIA_MAX_PROCESSING_ATTEMPTS:
                transition_evidence_status(ev, to_status="UPLOADED", now=current_now)
                log_copy.append(
                    {
                        "step": "stuck_sweeper",
                        "result": "REQUEUED",
                        "detail": "Recovered from PROCESSING timeout",
                    }
                )
                ev.processing_log = log_copy
                audit.log(
                    actor_id=ev.captured_by,
                    action="EVIDENCE_STUCK_REQUEUED",
                    entity="evidence",
                    entity_id=ev.id,
                    old={"status": "PROCESSING"},
                    new={"status": "UPLOADED", "attempts": ev.processing_attempts},
                )
                requeue_ids.append(ev.id)
                requeued_processing += 1
            else:
                transition_evidence_status(
                    ev,
                    to_status="PROCESSING_FAILED",
                    error="STUCK_TIMEOUT: Exceeded max attempts while stuck in PROCESSING.",
                    now=current_now,
                )
                log_copy.append(
                    {
                        "step": "stuck_sweeper",
                        "result": "FAILED",
                        "detail": "STUCK_TIMEOUT",
                    }
                )
                ev.processing_log = log_copy
                audit.log(
                    actor_id=ev.captured_by,
                    action="EVIDENCE_STUCK_FAILED",
                    entity="evidence",
                    entity_id=ev.id,
                    old={"status": "PROCESSING"},
                    new={"status": "PROCESSING_FAILED", "reason": "STUCK_TIMEOUT"},
                )
                failed_events.append((ev.id, ev.assignment_id, assessor_id, "STUCK_TIMEOUT"))
                marked_failed += 1

        # 2. Recover items stuck in UPLOADED (lost enqueue after commit).
        ref_time = func.coalesce(
            Evidence.processing_started_at, UploadSession.updated_at, Evidence.created_at
        )
        lost_stmt = (
            select(Evidence)
            .outerjoin(UploadSession, UploadSession.evidence_id == Evidence.id)
            .where(Evidence.status == "UPLOADED", ref_time <= lost_cutoff)
            .options(selectinload(Evidence.assignment))
            .order_by(ref_time.asc())
            .limit(100)
            .with_for_update(of=Evidence, skip_locked=True)
        )
        for ev in session.scalars(lost_stmt).all():
            assessor_id = ev.assignment.assessor_id if ev.assignment else None
            log_copy = list(ev.processing_log or [])
            if ev.processing_attempts < settings.MEDIA_MAX_PROCESSING_ATTEMPTS:
                ev.processing_attempts += 1
                ev.processing_started_at = current_now
                ev.processing_token = None
                log_copy.append(
                    {
                        "step": "lost_enqueue_sweeper",
                        "result": "REQUEUED",
                        "detail": f"Lost enqueue recovery (attempt {ev.processing_attempts})",
                    }
                )
                ev.processing_log = log_copy
                audit.log(
                    actor_id=ev.captured_by,
                    action="EVIDENCE_LOST_ENQUEUE_REQUEUED",
                    entity="evidence",
                    entity_id=ev.id,
                    new={"status": "UPLOADED", "attempts": ev.processing_attempts},
                )
                requeue_ids.append(ev.id)
                requeued_uploaded += 1
            else:
                transition_evidence_status(
                    ev,
                    to_status="PROCESSING_FAILED",
                    error="LOST_ENQUEUE_MAX_ATTEMPTS",
                    now=current_now,
                )
                log_copy.append(
                    {
                        "step": "lost_enqueue_sweeper",
                        "result": "FAILED",
                        "detail": "LOST_ENQUEUE_MAX_ATTEMPTS",
                    }
                )
                ev.processing_log = log_copy
                audit.log(
                    actor_id=ev.captured_by,
                    action="EVIDENCE_LOST_ENQUEUE_FAILED",
                    entity="evidence",
                    entity_id=ev.id,
                    old={"status": "UPLOADED"},
                    new={"status": "PROCESSING_FAILED", "reason": "LOST_ENQUEUE_MAX_ATTEMPTS"},
                )
                failed_events.append(
                    (ev.id, ev.assignment_id, assessor_id, "LOST_ENQUEUE_MAX_ATTEMPTS")
                )
                marked_failed += 1

        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        if owns_session:
            session.close()

    if dispatch_enqueue:
        for ev_id in requeue_ids:
            try:
                process_evidence.apply_async(args=[ev_id], queue="media")
            except Exception as exc:  # pragma: no cover - defensive broker check
                logger.warning(
                    "Sweeper failed to enqueue recovered evidence",
                    extra={"evidence_id": ev_id, "error": str(exc)},
                )

    for ev_id, assign_id, a_id, code in failed_events:
        publish_evidence_status_event(
            evidence_id=ev_id,
            assignment_id=assign_id,
            assessor_id=a_id,
            status="PROCESSING_FAILED",
            reason_code=code,
        )

    return {
        "requeued_processing": requeued_processing,
        "requeued_uploaded": requeued_uploaded,
        "marked_failed": marked_failed,
    }


@celery_app.task(name="media.sweep_stuck_processing_evidence")
def sweep_stuck_processing_evidence() -> dict[str, int]:
    """Celery beat periodic sweeper recovering stuck PROCESSING and lost UPLOADED items."""
    return run_sweep_stuck_processing_evidence()


def run_cleanup_expired_upload_sessions(
    *,
    db: Session | None = None,
    storage: ObjectStorage | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """
    Abort expired active upload sessions, purge staged parts from MinIO, and mark
    uncompleted evidence items as ``UPLOAD_FAILED``. Safe to invoke repeatedly.
    """
    owns_session = db is None
    session = db or SessionLocal()
    active_storage = storage or get_object_storage()
    current_now = now or datetime.now(UTC)

    expired_count = 0
    deleted_parts_count = 0

    try:
        repo = EvidenceRepository(session)
        audit = AuditService(session)

        expired_sessions = repo.list_expired_active_sessions_for_update(now=current_now)
        for upload_sess in expired_sessions:
            evidence = repo.get_evidence_for_update(upload_sess.evidence_id)
            staging_prefix = f"{settings.EVIDENCE_STAGING_PREFIX}{upload_sess.id}/"
            deleted_parts_count += active_storage.delete_prefix(staging_prefix)
            if upload_sess.provider_upload_id and evidence and evidence.storage_key:
                active_storage.abort_multipart_if_present(
                    evidence.storage_key, upload_sess.provider_upload_id
                )

            old_session_status = upload_sess.status
            upload_sess.status = "EXPIRED"
            upload_sess.updated_at = current_now

            if evidence is not None and evidence.status == "UPLOADING":
                transition_evidence_status(
                    evidence,
                    to_status="UPLOAD_FAILED",
                    reason="Upload session expired before completion.",
                    now=current_now,
                )

            audit.log(
                actor_id=upload_sess.created_by,
                action="EVIDENCE_UPLOAD_SESSION_EXPIRED",
                entity="evidence",
                entity_id=upload_sess.evidence_id,
                old={"session_status": old_session_status, "evidence_status": "UPLOADING"},
                new={"session_status": "EXPIRED", "evidence_status": "UPLOAD_FAILED"},
            )
            expired_count += 1

        session.commit()
        return {
            "expired_sessions": expired_count,
            "deleted_staged_objects": deleted_parts_count,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        if owns_session:
            session.close()


@celery_app.task(name="media.cleanup_expired_upload_sessions")
def cleanup_expired_upload_sessions() -> dict[str, int]:
    """Celery beat periodic task cleaning up abandoned/expired evidence uploads."""
    return run_cleanup_expired_upload_sessions()


__all__ = [
    "cleanup_expired_upload_sessions",
    "process_evidence",
    "run_cleanup_expired_upload_sessions",
    "run_process_evidence_task",
    "run_sweep_stuck_processing_evidence",
    "sweep_stuck_processing_evidence",
]
