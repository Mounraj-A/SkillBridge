"""
Training enrolment, self-reported progress, completion proof, and admin reporting service (P19b).

CRITICAL DESIGN INVARIANT:
    A completed training module NEVER modifies any competency status, skill-gap
    result, assessment score, or assessment approval. Completing training only
    emits a minimal reassessment hint notification for the assigned assessor (or
    active admins if the assessor is inactive) and feeds `completed_module_codes`
    into NEW training plan generations.

NOTE:
    Training provider self-service confirmation is out of scope in P19b (no provider
    login exists) and may be added as a future integration option.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import re
import statistics
import tempfile
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any, cast
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import settings
from app.core.exceptions import AppError, ConflictError, ForbiddenError, NotFoundError
from app.core.file_validation import validate_worker_document
from app.core.rbac import is_assessor_assigned_to_worker
from app.core.storage import ObjectStorage
from app.modules.assessments.models import AssessmentAssignment, Notification
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.service import AuditService
from app.modules.evidence.scanner import (
    ClamdScanner,
    MalwareScanner,
    ScannerTechnicalError,
    ScannerUnreachableError,
    ScanResult,
)
from app.modules.training.enrolment_state_machine import (
    ACTIVE_ENROLMENT_STATUSES,
    assert_valid_enrolment_transition,
)
from app.modules.training.models import (
    TrainingCompletionProof,
    TrainingEnrolment,
    TrainingEnrolmentEvent,
    TrainingModule,
    TrainingPlan,
    TrainingProofAccessLog,
    TrainingProvider,
    TrainingRecommendation,
)
from app.modules.training.schemas import (
    ClaimCompletionRequest,
    ConfirmCompletionRequest,
    ConfirmEnrolmentRequest,
    DeclineEnrolmentRequest,
    EnrolmentStatus,
    ProofReviewStatus,
    ProofScanStatus,
    RejectCompletionClaimRequest,
    ReviewerEnrolmentRead,
    ReviewerEnrolOverrideRequest,
    ReviewProofRequest,
    TrainingCompletionReportResponse,
    TrainingCompletionReportRow,
    TrainingEnrolmentEventReviewerRead,
    TrainingEnrolmentEventWorkerRead,
    TrainingMode,
    TrainingProofReviewerRead,
    TrainingProofUrlRead,
    TrainingProofWorkerRead,
    WorkerEnrolmentActionRequest,
    WorkerEnrolmentRead,
    WorkerEnrolRequest,
    WorkerProgressUpdateRequest,
)
from app.modules.users.models import Role, User
from app.modules.workers.models import WorkerProfile
from app.modules.workers.service import RequestContext

logger = logging.getLogger("skillbridge.training.enrolments")

_IST_TZ = ZoneInfo("Asia/Kolkata")
_ALLOWED_PROOF_DOC_TYPE = "TRAINING_PROOF"
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _today_ist() -> date:
    return datetime.now(_IST_TZ).date()


def _is_production() -> bool:
    return settings.ENVIRONMENT.strip().lower() == "production"


def _sanitize_proof_filename(raw_name: str | None) -> str:
    base = PurePosixPath((raw_name or "proof").replace("\\", "/")).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("._")
    if not cleaned:
        cleaned = "proof"
    return cleaned[:255]


def _csv_safe_text(value: Any) -> str:
    """Neutralize spreadsheet formula characters (=, +, -, @, tab, CR) in text cells."""
    if value is None:
        return ""
    text_val = str(value)
    stripped = text_val.lstrip()
    if text_val.startswith(_CSV_FORMULA_PREFIXES) or stripped.startswith(("=", "+", "-", "@")):
        return f"'{text_val}"
    return text_val


def get_training_malware_scanner() -> MalwareScanner:
    """Default ClamAV scanner dependency for training completion proof uploads."""
    return ClamdScanner(
        host=settings.CLAMAV_HOST,
        port=settings.CLAMAV_PORT,
        timeout_seconds=settings.CLAMAV_TIMEOUT_SECONDS,
    )


class TrainingEnrolmentService:
    """Service managing P19b enrolments, self-reported progress, proofs, and reporting."""

    def __init__(
        self,
        db: Session,
        *,
        storage: ObjectStorage | None = None,
        scanner: MalwareScanner | None = None,
    ) -> None:
        self.db = db
        self.storage = storage
        self.scanner = scanner
        self.audit = AuditService(db)

    # ------------------------------------------------------------------
    # Internal loading, RBAC, and validation helpers
    # ------------------------------------------------------------------

    def _require_worker_profile(self, user_id: int) -> WorkerProfile:
        profile = self.db.scalar(
            select(WorkerProfile).where(WorkerProfile.user_id == user_id)
        )
        if profile is None:
            raise NotFoundError("Worker profile not found.")
        return profile

    def _require_reviewer_access(self, ctx: RequestContext, worker_id: int) -> None:
        """
        Use the exact P11 assessor access rule (`is_assessor_assigned_to_worker`)
        for ASSESSOR; allow ADMIN unconditionally. When assessor access has
        lapsed or no valid assignment exists, only ADMIN can act.
        """
        if ctx.user.role == "ADMIN":
            return
        if ctx.user.role == "ASSESSOR":
            assessor = self.db.scalar(
                select(AssessorProfile).where(AssessorProfile.user_id == ctx.user.id)
            )
            if assessor is None or not assessor.active:
                raise ForbiddenError(
                    "Only active assigned assessors can manage training enrolments."
                )
            if not is_assessor_assigned_to_worker(
                self.db,
                assessor_user_id=ctx.user.id,
                worker_id=worker_id,
            ):
                raise ForbiddenError(
                    "Assessor does not have active or post-completion access to this worker."
                )
            return
        raise ForbiddenError("Only an assigned assessor or admin can perform this action.")

    def _load_enrolment_locked(self, enrolment_id: int) -> TrainingEnrolment:
        row = self.db.scalar(
            select(TrainingEnrolment)
            .where(TrainingEnrolment.id == enrolment_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if row is None:
            raise NotFoundError("Training enrolment not found.")
        return row

    def _load_enrolment_full(self, enrolment_id: int) -> TrainingEnrolment:
        row = self.db.scalar(
            select(TrainingEnrolment)
            .where(TrainingEnrolment.id == enrolment_id)
            .execution_options(populate_existing=True)
            .options(
                selectinload(TrainingEnrolment.worker).selectinload(WorkerProfile.user),
                selectinload(TrainingEnrolment.module).selectinload(TrainingModule.provider),
                selectinload(TrainingEnrolment.recommendation)
                .selectinload(TrainingRecommendation.plan)
                .selectinload(TrainingPlan.assignment)
                .selectinload(AssessmentAssignment.assessor)
                .selectinload(AssessorProfile.user),
                selectinload(TrainingEnrolment.proofs),
                selectinload(TrainingEnrolment.events),
            )
        )
        if row is None:
            raise NotFoundError("Training enrolment not found.")
        return row

    def _check_expected_version(self, row: TrainingEnrolment, expected: int | None) -> None:
        if expected is not None and row.version != expected:
            raise ConflictError(
                "Training enrolment was modified concurrently (version mismatch). "
                "Please refresh and retry."
            )

    def _commit_with_optimistic_lock(self) -> None:
        try:
            self.db.commit()
        except StaleDataError as exc:
            self.db.rollback()
            raise ConflictError(
                "Training enrolment was modified concurrently (version mismatch). "
                "Please refresh and retry."
            ) from exc

    def _completed_codes_for_worker(self, worker_id: int) -> set[str]:
        return {
            str(code)
            for code in self.db.scalars(
                select(TrainingEnrolment.module_code).where(
                    TrainingEnrolment.worker_id == worker_id,
                    TrainingEnrolment.status == "COMPLETED",
                )
            ).all()
            if code
        }

    def _latest_module_for_code(self, code: str, fallback: TrainingModule) -> TrainingModule:
        latest = self.db.scalar(
            select(TrainingModule)
            .where(TrainingModule.code == code, TrainingModule.is_latest.is_(True))
            .options(selectinload(TrainingModule.provider))
        )
        return latest or fallback

    def _title_map_for_codes(self, codes: list[str]) -> dict[str, str]:
        if not codes:
            return {}
        mods = self.db.scalars(
            select(TrainingModule).where(
                TrainingModule.code.in_(codes),
                TrainingModule.is_latest.is_(True),
            )
        ).all()
        return {m.code: m.title for m in mods}

    def _validate_module_available_for_enrol(self, mod: TrainingModule) -> TrainingModule:
        effective = self._latest_module_for_code(mod.code, mod)
        prov = effective.provider
        if not mod.active or not effective.active or not prov.active:
            raise ConflictError("This training module is no longer active.")
        if _is_production() and (
            mod.is_illustrative or effective.is_illustrative or prov.is_illustrative
        ):
            raise ConflictError("Illustrative training modules cannot be enrolled in production.")
        seats = (
            effective.seats_available
            if effective.seats_available is not None
            else mod.seats_available
        )
        if mod.seats_available == 0 or (seats is not None and seats <= 0):
            raise ConflictError("No seats are currently available for this training module.")
        next_start = effective.next_start_date or mod.next_start_date
        if next_start is not None and next_start < _today_ist():
            raise ConflictError("The start date for this training module has already passed.")
        return effective

    def _unmet_catalogue_prerequisites(
        self, worker_id: int, mod: TrainingModule
    ) -> list[tuple[str, str]]:
        prereq_codes = [str(c) for c in (mod.prerequisite_module_codes or []) if str(c).strip()]
        if not prereq_codes:
            return []
        completed = self._completed_codes_for_worker(worker_id)
        missing_codes = [c for c in prereq_codes if c not in completed]
        if not missing_codes:
            return []
        titles = self._title_map_for_codes(missing_codes)
        return [(code, titles.get(code, code)) for code in missing_codes]

    def _emit_minimal_notification(
        self,
        *,
        event_id: int,
        user_id: int,
        notification_type: str,
        title: str,
        body: str,
        entity_type: str,
        entity_id: str,
        now: datetime,
    ) -> None:
        """
        Insert a minimal, content-free Notification idempotently using `dedup_key`.
        """
        from app.modules.notifications.service import NotificationService

        dedup_key = f"tr_enr_evt:{event_id}:u:{user_id}:{notification_type}"
        NotificationService(self.db).create_notification(
            user_id=user_id,
            notification_type=notification_type,
            title=title,
            body=body,
            entity_type=entity_type,
            entity_id=entity_id,
            dedup_key=dedup_key,
            created_at=now,
        )

    def _reassessment_recipients_for_plan(self, plan: TrainingPlan) -> list[int]:
        """
        Send hints/review notices to the assessor of the assignment that owns
        the plan (`plan.assignment_id`). If missing or inactive, notify active admins.
        """
        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == plan.assignment_id)
            .options(
                selectinload(AssessmentAssignment.assessor).selectinload(AssessorProfile.user)
            )
        )
        if (
            assignment is not None
            and assignment.assessor is not None
            and assignment.assessor.active
            and assignment.assessor.user is not None
            and assignment.assessor.user.status == "ACTIVE"
        ):
            return [assignment.assessor.user_id]

        admin_ids = list(
            self.db.scalars(
                select(User.id)
                .join(Role, User.role_id == Role.id)
                .where(Role.name == "ADMIN", User.status == "ACTIVE")
                .order_by(User.id.asc())
            ).all()
        )
        return admin_ids

    def _is_claim_valid(self, row: TrainingEnrolment) -> bool:
        has_non_rejected_proof = any(p.review_status != "REJECTED" for p in row.proofs)
        has_provider_ref = bool((row.provider_reference_text or "").strip())
        return has_non_rejected_proof or has_provider_ref

    def _to_worker_read(self, row: TrainingEnrolment) -> WorkerEnrolmentRead:
        mod = row.module
        prov = mod.provider
        warnings: list[str] = []
        if mod.prerequisites_text and mod.prerequisites_text.strip():
            warnings.append(mod.prerequisites_text.strip())
        return WorkerEnrolmentRead(
            id=row.id,
            plan_recommendation_id=row.plan_recommendation_id,
            module_title=mod.title,
            module_description=mod.description,
            duration_hours=mod.duration_hours,
            mode=cast(TrainingMode, mod.mode),
            provider_name=prov.name,
            provider_city=prov.location,
            status=cast(EnrolmentStatus, row.status),
            reported_progress_percent=row.reported_progress_percent,
            progress_is_self_reported=True,
            confirmed_without_proof=row.confirmed_without_proof,
            provider_reference_text=row.provider_reference_text,
            note=row.note,
            decision_reason=row.decision_reason,
            claim_valid=self._is_claim_valid(row),
            enrolled_at=row.enrolled_at,
            started_at=row.started_at,
            completion_claimed_at=row.completion_claimed_at,
            completed_at=row.completed_at,
            confirmed_at=row.confirmed_at,
            prerequisite_warnings=warnings,
            prerequisite_overridden=row.prerequisite_overridden,
            version=row.version,
            created_at=row.created_at,
            updated_at=row.updated_at,
            proofs=[
                TrainingProofWorkerRead(
                    id=p.id,
                    enrolment_id=p.enrolment_id,
                    original_filename=p.original_filename,
                    mime=p.mime,
                    size_bytes=p.size_bytes,
                    sha256=p.sha256,
                    scan_status=cast(ProofScanStatus, p.scan_status),
                    uploaded_at=p.uploaded_at,
                    review_status=cast(ProofReviewStatus, p.review_status),
                    reviewed_at=p.reviewed_at,
                    review_comment=p.review_comment,
                )
                for p in row.proofs
            ],
            events=[
                TrainingEnrolmentEventWorkerRead(
                    id=e.id,
                    from_status=e.from_status,
                    to_status=e.to_status,
                    role=e.role,
                    reason=e.reason,
                    confirmed_without_proof=e.confirmed_without_proof,
                    at=e.at,
                )
                for e in row.events
            ],
        )

    def _to_reviewer_read(
        self,
        row: TrainingEnrolment,
        completed_codes: set[str] | None = None,
    ) -> ReviewerEnrolmentRead:
        mod = row.module
        prov = mod.provider
        rec = row.recommendation
        done_codes = (
            completed_codes
            if completed_codes is not None
            else self._completed_codes_for_worker(row.worker_id)
        )
        missing_codes = [
            str(c)
            for c in (mod.prerequisite_module_codes or [])
            if str(c).strip() and str(c) not in done_codes
        ]
        titles_map = self._title_map_for_codes(missing_codes)
        has_accepted_proof = any(p.review_status == "ACCEPTED" for p in row.proofs)
        return ReviewerEnrolmentRead(
            id=row.id,
            worker_id=row.worker_id,
            worker_name=row.worker.user.name,
            assignment_id=rec.plan.assignment_id,
            plan_id=rec.plan_id,
            plan_recommendation_id=row.plan_recommendation_id,
            module_id=row.module_id,
            module_code=row.module_code,
            module_revision=row.module_revision,
            module_title=mod.title,
            provider_id=prov.id,
            provider_name=prov.name,
            status=cast(EnrolmentStatus, row.status),
            reported_progress_percent=row.reported_progress_percent,
            enrolled_at=row.enrolled_at,
            started_at=row.started_at,
            completion_claimed_at=row.completion_claimed_at,
            completed_at=row.completed_at,
            confirmed_by=row.confirmed_by,
            confirmed_at=row.confirmed_at,
            confirmed_without_proof=row.confirmed_without_proof,
            provider_reference_text=row.provider_reference_text,
            note=row.note,
            decision_reason=row.decision_reason,
            unmet_prerequisite_codes=missing_codes,
            unmet_prerequisite_titles=[titles_map.get(c, c) for c in missing_codes],
            prerequisite_overridden=row.prerequisite_overridden,
            prerequisite_override_reason=row.prerequisite_override_reason,
            claim_valid=self._is_claim_valid(row),
            can_confirm_with_proof=has_accepted_proof,
            version=row.version,
            created_at=row.created_at,
            updated_at=row.updated_at,
            proofs=[
                TrainingProofReviewerRead(
                    id=p.id,
                    enrolment_id=p.enrolment_id,
                    original_filename=p.original_filename,
                    mime=p.mime,
                    size_bytes=p.size_bytes,
                    sha256=p.sha256,
                    scan_status=cast(ProofScanStatus, p.scan_status),
                    uploaded_by=p.uploaded_by,
                    uploaded_at=p.uploaded_at,
                    review_status=cast(ProofReviewStatus, p.review_status),
                    reviewed_by=p.reviewed_by,
                    reviewed_at=p.reviewed_at,
                    review_comment=p.review_comment,
                )
                for p in row.proofs
            ],
            events=[
                TrainingEnrolmentEventReviewerRead(
                    id=e.id,
                    from_status=e.from_status,
                    to_status=e.to_status,
                    actor_id=e.actor_id,
                    role=e.role,
                    reason=e.reason,
                    confirmed_without_proof=e.confirmed_without_proof,
                    at=e.at,
                )
                for e in row.events
            ],
        )

    # ------------------------------------------------------------------
    # Worker Operations (WORKER only, own data only)
    # ------------------------------------------------------------------

    def list_worker_enrolments(self, ctx: RequestContext) -> list[WorkerEnrolmentRead]:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Only workers can view their own enrolments.")
        profile = self._require_worker_profile(ctx.user.id)
        rows = self.db.scalars(
            select(TrainingEnrolment)
            .where(TrainingEnrolment.worker_id == profile.id)
            .execution_options(populate_existing=True)
            .options(
                selectinload(TrainingEnrolment.module).selectinload(TrainingModule.provider),
                selectinload(TrainingEnrolment.proofs),
                selectinload(TrainingEnrolment.events),
            )
            .order_by(TrainingEnrolment.created_at.desc(), TrainingEnrolment.id.desc())
        ).all()
        return [self._to_worker_read(r) for r in rows]

    def worker_enrol(
        self, ctx: RequestContext, payload: WorkerEnrolRequest
    ) -> WorkerEnrolmentRead:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Only workers can request training enrolment.")
        profile = self._require_worker_profile(ctx.user.id)

        rec = self.db.scalar(
            select(TrainingRecommendation)
            .where(TrainingRecommendation.id == payload.recommendation_id)
            .options(
                selectinload(TrainingRecommendation.plan),
                selectinload(TrainingRecommendation.module).selectinload(TrainingModule.provider),
            )
        )
        if rec is None:
            raise NotFoundError("Training recommendation not found.")
        if rec.plan.worker_id != profile.id:
            raise ForbiddenError("You can only enrol from your own approved training plan.")
        if rec.plan.status != "APPROVED":
            raise ConflictError(
                "Training enrolment is only allowed once the training plan is APPROVED."
            )
        if rec.decision != "APPROVED":
            raise ConflictError(
                "Training enrolment is only allowed for APPROVED recommendations."
            )

        effective_mod = self._validate_module_available_for_enrol(rec.module)

        existing_active = self.db.scalar(
            select(TrainingEnrolment.id).where(
                TrainingEnrolment.worker_id == profile.id,
                TrainingEnrolment.module_code == rec.module.code,
                TrainingEnrolment.status.in_(list(ACTIVE_ENROLMENT_STATUSES)),
            )
        )
        if existing_active is not None:
            raise ConflictError("You already have an active enrolment for this training module.")

        unmet = self._unmet_catalogue_prerequisites(profile.id, effective_mod)
        if unmet:
            names = ", ".join(f"'{title}' ({code})" for code, title in unmet)
            raise ConflictError(
                f"Complete prerequisite module(s) before requesting enrolment: {names}."
            )

        now = datetime.now(UTC)
        clean_note = payload.note.strip() if payload.note and payload.note.strip() else None
        enrolment = TrainingEnrolment(
            worker_id=profile.id,
            plan_recommendation_id=rec.id,
            module_id=rec.module_id,
            module_code=rec.module.code,
            module_revision=rec.module_revision,
            status="REQUESTED",
            note=clean_note,
            created_at=now,
            updated_at=now,
            version=1,
        )
        self.db.add(enrolment)
        try:
            self.db.flush()
        except IntegrityError as exc:
            self.db.rollback()
            raise ConflictError(
                "An active enrolment already exists for this training module."
            ) from exc

        event = TrainingEnrolmentEvent(
            enrolment_id=enrolment.id,
            from_status=None,
            to_status="REQUESTED",
            actor_id=ctx.user.id,
            role=ctx.user.role,
            reason=clean_note,
            confirmed_without_proof=False,
            at=now,
        )
        self.db.add(event)
        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_ENROLMENT_REQUESTED",
            entity="training_enrolment",
            entity_id=enrolment.id,
            new={
                "worker_id": profile.id,
                "recommendation_id": rec.id,
                "module_id": rec.module_id,
                "status": "REQUESTED",
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return self._to_worker_read(self._load_enrolment_full(enrolment.id))

    def start_enrolment(
        self,
        ctx: RequestContext,
        enrolment_id: int,
        payload: WorkerEnrolmentActionRequest,
    ) -> WorkerEnrolmentRead | ReviewerEnrolmentRead:
        if ctx.user.role not in {"WORKER", "ADMIN"}:
            raise ForbiddenError("Only the worker or an admin can mark training as in progress.")

        locked = self._load_enrolment_locked(enrolment_id)
        if ctx.user.role == "WORKER":
            profile = self._require_worker_profile(ctx.user.id)
            if locked.worker_id != profile.id:
                raise ForbiddenError("You can only update your own training enrolments.")

        self._check_expected_version(locked, payload.version)

        if locked.status == "IN_PROGRESS":
            latest_evt = self.db.scalar(
                select(TrainingEnrolmentEvent)
                .where(TrainingEnrolmentEvent.enrolment_id == locked.id)
                .order_by(TrainingEnrolmentEvent.id.desc())
                .limit(1)
            )
            if latest_evt is not None and latest_evt.from_status == "ENROLLED":
                full = self._load_enrolment_full(locked.id)
                return (
                    self._to_worker_read(full)
                    if ctx.user.role == "WORKER"
                    else self._to_reviewer_read(full)
                )

        assert_valid_enrolment_transition(locked.status, "IN_PROGRESS")

        now = datetime.now(UTC)
        clean_note = payload.note.strip() if payload.note and payload.note.strip() else None
        prev_status = locked.status
        locked.status = "IN_PROGRESS"
        if locked.started_at is None:
            locked.started_at = now
        if clean_note is not None:
            locked.note = clean_note
        locked.updated_at = now

        event = TrainingEnrolmentEvent(
            enrolment_id=locked.id,
            from_status=prev_status,
            to_status="IN_PROGRESS",
            actor_id=ctx.user.id,
            role=ctx.user.role,
            reason=clean_note,
            confirmed_without_proof=False,
            at=now,
        )
        self.db.add(event)
        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_ENROLMENT_STARTED",
            entity="training_enrolment",
            entity_id=locked.id,
            old={"status": prev_status},
            new={"status": "IN_PROGRESS"},
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        full = self._load_enrolment_full(locked.id)
        return (
            self._to_worker_read(full)
            if ctx.user.role == "WORKER"
            else self._to_reviewer_read(full)
        )

    def update_progress(
        self,
        ctx: RequestContext,
        enrolment_id: int,
        payload: WorkerProgressUpdateRequest,
    ) -> WorkerEnrolmentRead:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Only the worker can update self-reported progress.")
        profile = self._require_worker_profile(ctx.user.id)
        locked = self._load_enrolment_locked(enrolment_id)
        if locked.worker_id != profile.id:
            raise ForbiddenError("You can only update your own training enrolments.")

        self._check_expected_version(locked, payload.version)
        if locked.status not in {"ENROLLED", "IN_PROGRESS"}:
            raise ConflictError(
                f"Self-reported progress can only be updated while ENROLLED or IN_PROGRESS "
                f"(current status: {locked.status})."
            )

        now = datetime.now(UTC)
        fields_set = payload.model_fields_set
        if "reported_progress_percent" in fields_set:
            locked.reported_progress_percent = payload.reported_progress_percent
        if "note" in fields_set:
            locked.note = payload.note.strip() if payload.note and payload.note.strip() else None
        if "provider_reference_text" in fields_set:
            locked.provider_reference_text = (
                payload.provider_reference_text.strip()
                if payload.provider_reference_text and payload.provider_reference_text.strip()
                else None
            )
        # Note: reaching 100% triggers nothing; completion happens only via explicit claim + review.
        locked.updated_at = now

        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_ENROLMENT_PROGRESS_UPDATED",
            entity="training_enrolment",
            entity_id=locked.id,
            new={
                "reported_progress_percent": locked.reported_progress_percent,
                "status": locked.status,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        return self._to_worker_read(self._load_enrolment_full(locked.id))

    def withdraw_enrolment(
        self,
        ctx: RequestContext,
        enrolment_id: int,
        payload: WorkerEnrolmentActionRequest,
    ) -> WorkerEnrolmentRead:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Only the worker can withdraw an enrolment.")
        profile = self._require_worker_profile(ctx.user.id)
        locked = self._load_enrolment_locked(enrolment_id)
        if locked.worker_id != profile.id:
            raise ForbiddenError("You can only withdraw your own training enrolments.")

        self._check_expected_version(locked, payload.version)
        clean_note = payload.note.strip() if payload.note and payload.note.strip() else None

        if locked.status == "WITHDRAWN":
            if (locked.decision_reason or None) == clean_note:
                return self._to_worker_read(self._load_enrolment_full(locked.id))
            raise ConflictError("Training enrolment is already WITHDRAWN with a different note.")

        assert_valid_enrolment_transition(locked.status, "WITHDRAWN")

        now = datetime.now(UTC)
        prev_status = locked.status
        locked.status = "WITHDRAWN"
        locked.decision_reason = clean_note
        if clean_note is not None:
            locked.note = clean_note
        locked.updated_at = now

        self.db.add(
            TrainingEnrolmentEvent(
                enrolment_id=locked.id,
                from_status=prev_status,
                to_status="WITHDRAWN",
                actor_id=ctx.user.id,
                role=ctx.user.role,
                reason=clean_note,
                confirmed_without_proof=False,
                at=now,
            )
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_ENROLMENT_WITHDRAWN",
            entity="training_enrolment",
            entity_id=locked.id,
            old={"status": prev_status},
            new={"status": "WITHDRAWN"},
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        return self._to_worker_read(self._load_enrolment_full(locked.id))

    def upload_completion_proof(
        self,
        ctx: RequestContext,
        enrolment_id: int,
        *,
        filename: str | None,
        declared_content_type: str | None,
        content: bytes,
    ) -> TrainingProofWorkerRead:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Only workers can upload completion proofs for themselves.")
        if self.storage is None:
            raise RuntimeError("ObjectStorage is not configured.")

        profile = self._require_worker_profile(ctx.user.id)
        locked = self._load_enrolment_locked(enrolment_id)
        if locked.worker_id != profile.id:
            raise ForbiddenError("You can only upload proofs to your own training enrolments.")

        if locked.status not in {"IN_PROGRESS", "COMPLETION_CLAIMED"}:
            raise ConflictError(
                f"Proof documents can only be uploaded while IN_PROGRESS or COMPLETION_CLAIMED "
                f"(current status: {locked.status})."
            )

        existing_proofs = list(
            self.db.scalars(
                select(TrainingCompletionProof.id).where(
                    TrainingCompletionProof.enrolment_id == locked.id
                )
            ).all()
        )
        if len(existing_proofs) >= settings.TRAINING_MAX_PROOFS_PER_ENROLMENT:
            raise AppError(
                status_code=409,
                code="MAX_PROOFS_EXCEEDED",
                message=(
                    f"Maximum of {settings.TRAINING_MAX_PROOFS_PER_ENROLMENT} proof files "
                    "reached for this enrolment."
                ),
            )

        validated = validate_worker_document(
            filename=filename,
            declared_content_type=declared_content_type,
            content=content,
            max_size_bytes=settings.MAX_DOCUMENT_SIZE_BYTES,
        )
        safe_name = _sanitize_proof_filename(filename)

        # Scan temporary local file BEFORE uploading under final MinIO key so
        # infected or failed scans leave ZERO objects stored.
        active_scanner = self.scanner or get_training_malware_scanner()
        scan_result: ScanResult
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=validated.extension) as tf:
                tf.write(content)
                tmp_path = tf.name
            try:
                scan_result = active_scanner.scan_file(tmp_path)
            except (ScannerUnreachableError, ScannerTechnicalError) as exc:
                if (
                    not _is_production()
                    and settings.CLAMAV_DEV_ALLOW_SKIP
                    and isinstance(exc, ScannerUnreachableError)
                ):
                    logger.warning(
                        "ClamAV unreachable in non-production; marking proof SKIPPED_DEV",
                        extra={"enrolment_id": locked.id},
                    )
                    scan_result = ScanResult(status="SKIPPED_DEV")
                else:
                    raise AppError(
                        status_code=503,
                        code="SCANNER_UNAVAILABLE",
                        message="Security malware scanner is unavailable; proof upload rejected.",
                    ) from exc
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)

        if scan_result.status == "INFECTED":
            self.audit.log(
                actor_id=ctx.user.id,
                action="TRAINING_PROOF_SCAN_INFECTED",
                entity="training_enrolment",
                entity_id=locked.id,
                new={"sha256": validated.sha256, "doc_type": _ALLOWED_PROOF_DOC_TYPE},
                ip=ctx.ip,
                device=ctx.device,
            )
            self.db.commit()
            raise AppError(
                status_code=422,
                code="MALWARE_DETECTED",
                message="Uploaded proof file failed malware scanning and was rejected.",
            )

        storage_key = self.storage.upload_bytes(
            prefix=f"training-proofs/{profile.id}/{locked.id}",
            extension=validated.extension,
            content=content,
            content_type=validated.mime_type,
        )

        now = datetime.now(UTC)
        proof = TrainingCompletionProof(
            enrolment_id=locked.id,
            storage_key=storage_key,
            original_filename=safe_name,
            mime=validated.mime_type,
            size_bytes=validated.size_bytes,
            sha256=validated.sha256,
            scan_status=scan_result.status,
            uploaded_by=ctx.user.id,
            uploaded_at=now,
            review_status="PENDING",
        )
        try:
            self.db.add(proof)
            locked.updated_at = now
            self.db.flush()
            self.audit.log(
                actor_id=ctx.user.id,
                action="TRAINING_PROOF_UPLOADED",
                entity="training_completion_proof",
                entity_id=proof.id,
                new={
                    "enrolment_id": locked.id,
                    "doc_type": _ALLOWED_PROOF_DOC_TYPE,
                    "mime": proof.mime,
                    "size_bytes": proof.size_bytes,
                    "scan_status": proof.scan_status,
                    "proof_count": len(existing_proofs) + 1,
                },
                ip=ctx.ip,
                device=ctx.device,
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            self.storage.delete_object(storage_key)
            raise

        self.db.refresh(proof)
        return TrainingProofWorkerRead(
            id=proof.id,
            enrolment_id=proof.enrolment_id,
            original_filename=proof.original_filename,
            mime=proof.mime,
            size_bytes=proof.size_bytes,
            sha256=proof.sha256,
            scan_status=cast(ProofScanStatus, proof.scan_status),
            uploaded_at=proof.uploaded_at,
            review_status=cast(ProofReviewStatus, proof.review_status),
            reviewed_at=proof.reviewed_at,
            review_comment=proof.review_comment,
        )

    def claim_completion(
        self,
        ctx: RequestContext,
        enrolment_id: int,
        payload: ClaimCompletionRequest,
    ) -> WorkerEnrolmentRead:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Only the worker can claim training completion.")
        profile = self._require_worker_profile(ctx.user.id)
        locked = self._load_enrolment_locked(enrolment_id)
        if locked.worker_id != profile.id:
            raise ForbiddenError("You can only claim completion on your own enrolments.")

        self._check_expected_version(locked, payload.version)

        if locked.status == "COMPLETION_CLAIMED":
            return self._to_worker_read(self._load_enrolment_full(locked.id))

        assert_valid_enrolment_transition(locked.status, "COMPLETION_CLAIMED")

        if payload.provider_reference_text is not None:
            clean_ref = payload.provider_reference_text.strip()
            locked.provider_reference_text = clean_ref or None
        if payload.note is not None:
            clean_note = payload.note.strip()
            locked.note = clean_note or None

        proofs = list(
            self.db.scalars(
                select(TrainingCompletionProof).where(
                    TrainingCompletionProof.enrolment_id == locked.id
                )
            ).all()
        )
        has_non_rejected_proof = any(p.review_status != "REJECTED" for p in proofs)
        has_provider_ref = bool((locked.provider_reference_text or "").strip())
        if not has_non_rejected_proof and not has_provider_ref:
            raise ConflictError(
                "Upload at least one proof file or enter a provider reference text "
                "before claiming completion."
            )

        now = datetime.now(UTC)
        prev_status = locked.status
        locked.status = "COMPLETION_CLAIMED"
        locked.completion_claimed_at = now
        locked.updated_at = now

        event = TrainingEnrolmentEvent(
            enrolment_id=locked.id,
            from_status=prev_status,
            to_status="COMPLETION_CLAIMED",
            actor_id=ctx.user.id,
            role=ctx.user.role,
            reason=locked.note,
            confirmed_without_proof=False,
            at=now,
        )
        self.db.add(event)
        self.db.flush()

        rec = self.db.scalar(
            select(TrainingRecommendation)
            .where(TrainingRecommendation.id == locked.plan_recommendation_id)
            .options(selectinload(TrainingRecommendation.plan))
        )
        assert rec is not None
        for uid in self._reassessment_recipients_for_plan(rec.plan):
            self._emit_minimal_notification(
                event_id=event.id,
                user_id=uid,
                notification_type="TRAINING_COMPLETION_NEEDS_REVIEW",
                title="A training completion needs review",
                body="A worker has submitted a training completion claim for review.",
                entity_type="training_enrolment",
                entity_id=str(locked.id),
                now=now,
            )

        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_COMPLETION_CLAIMED",
            entity="training_enrolment",
            entity_id=locked.id,
            old={"status": prev_status},
            new={"status": "COMPLETION_CLAIMED", "proof_count": len(proofs)},
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        return self._to_worker_read(self._load_enrolment_full(locked.id))

    # ------------------------------------------------------------------
    # Assessor & Admin Reviewer Operations
    # ------------------------------------------------------------------

    def list_enrolments_for_reviewer(
        self,
        ctx: RequestContext,
        *,
        status_filter: str | None = None,
        worker_id: int | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ReviewerEnrolmentRead], int]:
        if ctx.user.role not in {"ASSESSOR", "ADMIN"}:
            raise ForbiddenError("Only assessors or admins can list training enrolments.")

        stmt = (
            select(TrainingEnrolment)
            .execution_options(populate_existing=True)
            .options(
                selectinload(TrainingEnrolment.worker).selectinload(WorkerProfile.user),
                selectinload(TrainingEnrolment.module).selectinload(TrainingModule.provider),
                selectinload(TrainingEnrolment.recommendation).selectinload(
                    TrainingRecommendation.plan
                ),
                selectinload(TrainingEnrolment.proofs),
                selectinload(TrainingEnrolment.events),
            )
            .order_by(TrainingEnrolment.updated_at.desc(), TrainingEnrolment.id.desc())
        )
        if status_filter and status_filter.strip():
            stmt = stmt.where(TrainingEnrolment.status == status_filter.strip().upper())
        if worker_id is not None:
            stmt = stmt.where(TrainingEnrolment.worker_id == worker_id)

        all_rows = list(self.db.scalars(stmt).all())
        if ctx.user.role == "ASSESSOR":
            assessor = self.db.scalar(
                select(AssessorProfile).where(AssessorProfile.user_id == ctx.user.id)
            )
            if assessor is None or not assessor.active:
                return [], 0
            worker_access_cache: dict[int, bool] = {}
            visible_rows: list[TrainingEnrolment] = []
            for row in all_rows:
                allowed = worker_access_cache.get(row.worker_id)
                if allowed is None:
                    allowed = is_assessor_assigned_to_worker(
                        self.db,
                        assessor_user_id=ctx.user.id,
                        worker_id=row.worker_id,
                    )
                    worker_access_cache[row.worker_id] = allowed
                if allowed:
                    visible_rows.append(row)
        else:
            visible_rows = all_rows

        total = len(visible_rows)
        start = (page - 1) * page_size
        page_rows = visible_rows[start : start + page_size]

        completed_by_worker: dict[int, set[str]] = defaultdict(set)
        if page_rows:
            worker_ids = list({r.worker_id for r in page_rows})
            for wid, code in self.db.execute(
                select(TrainingEnrolment.worker_id, TrainingEnrolment.module_code).where(
                    TrainingEnrolment.worker_id.in_(worker_ids),
                    TrainingEnrolment.status == "COMPLETED",
                )
            ).all():
                completed_by_worker[int(wid)].add(str(code))

        items = [
            self._to_reviewer_read(r, completed_by_worker.get(r.worker_id, set()))
            for r in page_rows
        ]
        return items, total

    def get_enrolment_for_reviewer(
        self, ctx: RequestContext, enrolment_id: int
    ) -> ReviewerEnrolmentRead:
        full = self._load_enrolment_full(enrolment_id)
        self._require_reviewer_access(ctx, full.worker_id)
        return self._to_reviewer_read(full)

    def reviewer_enrol_with_override(
        self, ctx: RequestContext, payload: ReviewerEnrolOverrideRequest
    ) -> ReviewerEnrolmentRead:
        """
        Allow assigned assessor or admin to directly confirm an ENROLLED record when
        unmet catalogue prerequisites blocked the worker's own request.
        """
        if ctx.user.role not in {"ASSESSOR", "ADMIN"}:
            raise ForbiddenError("Only an assigned assessor or admin can override prerequisites.")

        clean_reason = payload.override_prerequisite_reason.strip()
        if len(clean_reason) < 3:
            raise AppError(
                status_code=422,
                code="VALIDATION_ERROR",
                message="override_prerequisite_reason must be at least 3 characters.",
            )

        rec = self.db.scalar(
            select(TrainingRecommendation)
            .where(TrainingRecommendation.id == payload.recommendation_id)
            .options(
                selectinload(TrainingRecommendation.plan),
                selectinload(TrainingRecommendation.module).selectinload(TrainingModule.provider),
            )
        )
        if rec is None:
            raise NotFoundError("Training recommendation not found.")

        self._require_reviewer_access(ctx, rec.plan.worker_id)

        if rec.plan.status != "APPROVED" or rec.decision != "APPROVED":
            raise ConflictError(
                "Enrolment is only allowed for APPROVED recommendations inside an APPROVED plan."
            )

        self._validate_module_available_for_enrol(rec.module)
        existing_active = self.db.scalar(
            select(TrainingEnrolment.id).where(
                TrainingEnrolment.worker_id == rec.plan.worker_id,
                TrainingEnrolment.module_code == rec.module.code,
                TrainingEnrolment.status.in_(list(ACTIVE_ENROLMENT_STATUSES)),
            )
        )
        if existing_active is not None:
            raise ConflictError("Worker already has an active enrolment for this module.")

        now = datetime.now(UTC)
        enrolment = TrainingEnrolment(
            worker_id=rec.plan.worker_id,
            plan_recommendation_id=rec.id,
            module_id=rec.module_id,
            module_code=rec.module.code,
            module_revision=rec.module_revision,
            status="ENROLLED",
            enrolled_at=now,
            confirmed_by=ctx.user.id,
            confirmed_at=now,
            decision_reason=clean_reason,
            prerequisite_overridden=True,
            prerequisite_override_reason=clean_reason,
            created_at=now,
            updated_at=now,
            version=1,
        )
        self.db.add(enrolment)
        self.db.flush()

        event = TrainingEnrolmentEvent(
            enrolment_id=enrolment.id,
            from_status=None,
            to_status="ENROLLED",
            actor_id=ctx.user.id,
            role=ctx.user.role,
            reason=clean_reason,
            confirmed_without_proof=False,
            at=now,
        )
        self.db.add(event)
        self.db.flush()

        worker_profile = self.db.get(WorkerProfile, rec.plan.worker_id)
        assert worker_profile is not None
        self._emit_minimal_notification(
            event_id=event.id,
            user_id=worker_profile.user_id,
            notification_type="TRAINING_ENROLMENT_CONFIRMED",
            title="Training enrolment confirmed",
            body="Your training enrolment has been confirmed.",
            entity_type="training_enrolment",
            entity_id=str(enrolment.id),
            now=now,
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_ENROLMENT_CONFIRMED",
            entity="training_enrolment",
            entity_id=enrolment.id,
            new={
                "status": "ENROLLED",
                "override_prerequisite": True,
                "module_id": rec.module_id,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return self._to_reviewer_read(self._load_enrolment_full(enrolment.id))

    def confirm_enrolment(
        self,
        ctx: RequestContext,
        enrolment_id: int,
        payload: ConfirmEnrolmentRequest,
    ) -> ReviewerEnrolmentRead:
        locked = self._load_enrolment_locked(enrolment_id)
        self._require_reviewer_access(ctx, locked.worker_id)
        self._check_expected_version(locked, payload.version)

        if locked.status == "ENROLLED":
            return self._to_reviewer_read(self._load_enrolment_full(locked.id))

        assert_valid_enrolment_transition(locked.status, "ENROLLED")

        mod = self.db.scalar(
            select(TrainingModule)
            .where(TrainingModule.id == locked.module_id)
            .options(selectinload(TrainingModule.provider))
        )
        assert mod is not None
        effective_mod = self._validate_module_available_for_enrol(mod)

        unmet = self._unmet_catalogue_prerequisites(locked.worker_id, effective_mod)
        override_reason = (payload.override_prerequisite_reason or "").strip()
        if unmet and len(override_reason) < 3:
            names = ", ".join(f"'{title}' ({code})" for code, title in unmet)
            raise ConflictError(
                f"Worker has incomplete catalogue prerequisites ({names}). "
                "Provide override_prerequisite_reason to confirm anyway."
            )

        now = datetime.now(UTC)
        clean_note = payload.note.strip() if payload.note and payload.note.strip() else None
        prev_status = locked.status
        locked.status = "ENROLLED"
        locked.enrolled_at = now
        locked.confirmed_by = ctx.user.id
        locked.confirmed_at = now
        if unmet:
            locked.prerequisite_overridden = True
            locked.prerequisite_override_reason = override_reason
            locked.decision_reason = override_reason
        elif clean_note is not None:
            locked.decision_reason = clean_note
        locked.updated_at = now

        event_reason = override_reason if unmet else clean_note
        event = TrainingEnrolmentEvent(
            enrolment_id=locked.id,
            from_status=prev_status,
            to_status="ENROLLED",
            actor_id=ctx.user.id,
            role=ctx.user.role,
            reason=event_reason,
            confirmed_without_proof=False,
            at=now,
        )
        self.db.add(event)
        self.db.flush()

        worker_profile = self.db.get(WorkerProfile, locked.worker_id)
        assert worker_profile is not None
        self._emit_minimal_notification(
            event_id=event.id,
            user_id=worker_profile.user_id,
            notification_type="TRAINING_ENROLMENT_CONFIRMED",
            title="Training enrolment confirmed",
            body="Your training enrolment request has been confirmed.",
            entity_type="training_enrolment",
            entity_id=str(locked.id),
            now=now,
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_ENROLMENT_CONFIRMED",
            entity="training_enrolment",
            entity_id=locked.id,
            old={"status": prev_status},
            new={
                "status": "ENROLLED",
                "override_prerequisite": bool(unmet),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        return self._to_reviewer_read(self._load_enrolment_full(locked.id))

    def decline_enrolment(
        self,
        ctx: RequestContext,
        enrolment_id: int,
        payload: DeclineEnrolmentRequest,
    ) -> ReviewerEnrolmentRead:
        locked = self._load_enrolment_locked(enrolment_id)
        self._require_reviewer_access(ctx, locked.worker_id)
        self._check_expected_version(locked, payload.version)

        clean_reason = payload.reason.strip()
        if len(clean_reason) < 3:
            raise AppError(
                status_code=422,
                code="VALIDATION_ERROR",
                message="A reason (at least 3 characters) is required when declining.",
            )

        if locked.status == "DECLINED":
            if (locked.decision_reason or "") == clean_reason:
                return self._to_reviewer_read(self._load_enrolment_full(locked.id))
            raise ConflictError("Enrolment has already been DECLINED with a different reason.")

        assert_valid_enrolment_transition(locked.status, "DECLINED")

        now = datetime.now(UTC)
        prev_status = locked.status
        locked.status = "DECLINED"
        locked.decision_reason = clean_reason
        locked.confirmed_by = ctx.user.id
        locked.confirmed_at = now
        locked.updated_at = now

        event = TrainingEnrolmentEvent(
            enrolment_id=locked.id,
            from_status=prev_status,
            to_status="DECLINED",
            actor_id=ctx.user.id,
            role=ctx.user.role,
            reason=clean_reason,
            confirmed_without_proof=False,
            at=now,
        )
        self.db.add(event)
        self.db.flush()

        worker_profile = self.db.get(WorkerProfile, locked.worker_id)
        assert worker_profile is not None
        self._emit_minimal_notification(
            event_id=event.id,
            user_id=worker_profile.user_id,
            notification_type="TRAINING_ENROLMENT_DECLINED",
            title="Training enrolment declined",
            body="Your training enrolment request was declined. Open My Training for details.",
            entity_type="training_enrolment",
            entity_id=str(locked.id),
            now=now,
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_ENROLMENT_DECLINED",
            entity="training_enrolment",
            entity_id=locked.id,
            old={"status": prev_status},
            new={"status": "DECLINED"},
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        return self._to_reviewer_read(self._load_enrolment_full(locked.id))

    def review_proof(
        self,
        ctx: RequestContext,
        enrolment_id: int,
        proof_id: int,
        payload: ReviewProofRequest,
    ) -> TrainingProofReviewerRead:
        locked = self._load_enrolment_locked(enrolment_id)
        self._require_reviewer_access(ctx, locked.worker_id)

        proof = self.db.scalar(
            select(TrainingCompletionProof)
            .where(
                TrainingCompletionProof.id == proof_id,
                TrainingCompletionProof.enrolment_id == locked.id,
            )
            .with_for_update()
        )
        if proof is None:
            raise NotFoundError("Training completion proof not found.")

        clean_comment = (payload.comment or "").strip()
        if payload.decision == "REJECTED" and len(clean_comment) < 3:
            raise AppError(
                status_code=422,
                code="VALIDATION_ERROR",
                message=(
                    "A review comment (at least 3 characters) is required when rejecting proof."
                ),
            )

        if (
            proof.review_status == payload.decision
            and (proof.review_comment or "") == clean_comment
        ):
            return TrainingProofReviewerRead(
                id=proof.id,
                enrolment_id=proof.enrolment_id,
                original_filename=proof.original_filename,
                mime=proof.mime,
                size_bytes=proof.size_bytes,
                sha256=proof.sha256,
                scan_status=cast(ProofScanStatus, proof.scan_status),
                uploaded_by=proof.uploaded_by,
                uploaded_at=proof.uploaded_at,
                review_status=cast(ProofReviewStatus, proof.review_status),
                reviewed_by=proof.reviewed_by,
                reviewed_at=proof.reviewed_at,
                review_comment=proof.review_comment,
            )

        if proof.review_status != "PENDING":
            raise ConflictError(
                f"Proof has already been reviewed ({proof.review_status})."
            )

        now = datetime.now(UTC)
        proof.review_status = payload.decision
        proof.reviewed_by = ctx.user.id
        proof.reviewed_at = now
        proof.review_comment = clean_comment or None
        locked.updated_at = now

        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_PROOF_REVIEWED",
            entity="training_completion_proof",
            entity_id=proof.id,
            old={"review_status": "PENDING"},
            new={"enrolment_id": locked.id, "review_status": proof.review_status},
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        self.db.refresh(proof)
        return TrainingProofReviewerRead(
            id=proof.id,
            enrolment_id=proof.enrolment_id,
            original_filename=proof.original_filename,
            mime=proof.mime,
            size_bytes=proof.size_bytes,
            sha256=proof.sha256,
            scan_status=cast(ProofScanStatus, proof.scan_status),
            uploaded_by=proof.uploaded_by,
            uploaded_at=proof.uploaded_at,
            review_status=cast(ProofReviewStatus, proof.review_status),
            reviewed_by=proof.reviewed_by,
            reviewed_at=proof.reviewed_at,
            review_comment=proof.review_comment,
        )

    def get_proof_signed_url(
        self,
        ctx: RequestContext,
        enrolment_id: int,
        proof_id: int,
    ) -> TrainingProofUrlRead:
        if self.storage is None:
            raise RuntimeError("ObjectStorage is not configured.")

        enrolment = self.db.get(TrainingEnrolment, enrolment_id)
        if enrolment is None:
            raise NotFoundError("Training enrolment not found.")
        self._require_reviewer_access(ctx, enrolment.worker_id)

        proof = self.db.scalar(
            select(TrainingCompletionProof).where(
                TrainingCompletionProof.id == proof_id,
                TrainingCompletionProof.enrolment_id == enrolment.id,
            )
        )
        if proof is None:
            raise NotFoundError("Training completion proof not found.")
        if proof.scan_status in {"INFECTED", "SCAN_FAILED"} or not proof.storage_key:
            raise ConflictError("Proof document cannot be served.")

        expires_in = settings.EVIDENCE_STREAM_URL_EXPIRY_SECONDS
        force_attachment = proof.mime not in {"application/pdf", "image/jpeg", "image/png"}
        signed_url = self.storage.generate_presigned_get_url(
            key=proof.storage_key,
            mime_type=proof.mime,
            original_filename=proof.original_filename,
            expires_in_seconds=expires_in,
            force_attachment=force_attachment,
        )
        disposition = "attachment" if force_attachment else "inline"

        self.db.add(
            TrainingProofAccessLog(
                proof_id=proof.id,
                enrolment_id=enrolment.id,
                accessor_user_id=ctx.user.id,
                expires_in_seconds=expires_in,
                ip=ctx.ip,
                device=ctx.device[:256] if ctx.device else None,
            )
        )
        # Never store or log signed URLs or storage keys.
        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_PROOF_URL_ISSUED",
            entity="training_completion_proof",
            entity_id=proof.id,
            new={
                "enrolment_id": enrolment.id,
                "expires_in_seconds": expires_in,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return TrainingProofUrlRead(
            proof_id=proof.id,
            enrolment_id=enrolment.id,
            url=signed_url,
            expires_in_seconds=expires_in,
            original_filename=proof.original_filename,
            mime=proof.mime,
            disposition=disposition,
        )

    def confirm_completion(
        self,
        ctx: RequestContext,
        enrolment_id: int,
        payload: ConfirmCompletionRequest,
    ) -> ReviewerEnrolmentRead:
        """
        Confirm training completion (`COMPLETION_CLAIMED -> COMPLETED`).

        Guarantee: NEVER alters any assessment result, skill-gap run, skill-gap
        result, assessment status, or training plan status; NEVER creates or
        schedules a reassessment. Emits a minimal reassessment hint notification
        to the assignment's assessor (or active admins if inactive).
        """
        locked = self._load_enrolment_locked(enrolment_id)
        self._require_reviewer_access(ctx, locked.worker_id)
        self._check_expected_version(locked, payload.version)

        clean_reason = (payload.reason or "").strip()

        if locked.status == "COMPLETED":
            return self._to_reviewer_read(self._load_enrolment_full(locked.id))

        assert_valid_enrolment_transition(locked.status, "COMPLETED")

        proofs = list(
            self.db.scalars(
                select(TrainingCompletionProof).where(
                    TrainingCompletionProof.enrolment_id == locked.id
                )
            ).all()
        )
        has_accepted_proof = any(p.review_status == "ACCEPTED" for p in proofs)
        if not has_accepted_proof and len(clean_reason) < 3:
            raise ConflictError(
                "An ACCEPTED completion proof or a written confirmation reason "
                "(at least 3 characters) is required to confirm completion."
            )

        confirmed_without_proof = not has_accepted_proof
        now = datetime.now(UTC)
        prev_status = locked.status
        locked.status = "COMPLETED"
        locked.completed_at = now
        locked.confirmed_by = ctx.user.id
        locked.confirmed_at = now
        locked.confirmed_without_proof = confirmed_without_proof
        if clean_reason:
            locked.decision_reason = clean_reason
        locked.updated_at = now

        event = TrainingEnrolmentEvent(
            enrolment_id=locked.id,
            from_status=prev_status,
            to_status="COMPLETED",
            actor_id=ctx.user.id,
            role=ctx.user.role,
            reason=clean_reason or None,
            confirmed_without_proof=confirmed_without_proof,
            at=now,
        )
        self.db.add(event)
        self.db.flush()

        worker_profile = self.db.get(WorkerProfile, locked.worker_id)
        assert worker_profile is not None
        self._emit_minimal_notification(
            event_id=event.id,
            user_id=worker_profile.user_id,
            notification_type="TRAINING_COMPLETION_CONFIRMED",
            title="Training completion confirmed",
            body="Your training completion has been confirmed.",
            entity_type="training_enrolment",
            entity_id=str(locked.id),
            now=now,
        )

        rec = self.db.scalar(
            select(TrainingRecommendation)
            .where(TrainingRecommendation.id == locked.plan_recommendation_id)
            .options(selectinload(TrainingRecommendation.plan))
        )
        assert rec is not None
        for uid in self._reassessment_recipients_for_plan(rec.plan):
            self._emit_minimal_notification(
                event_id=event.id,
                user_id=uid,
                notification_type="TRAINING_COMPLETED_REASSESSMENT_HINT",
                title="Training completed; consider reassessment",
                body=(
                    "A worker completed a recommended training module. "
                    "You may consider initiating a reassessment when appropriate."
                ),
                entity_type="assessment_assignment",
                entity_id=str(rec.plan.assignment_id),
                now=now,
            )

        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_COMPLETION_CONFIRMED",
            entity="training_enrolment",
            entity_id=locked.id,
            old={"status": prev_status},
            new={
                "status": "COMPLETED",
                "confirmed_without_proof": confirmed_without_proof,
                "accepted_proof_count": sum(1 for p in proofs if p.review_status == "ACCEPTED"),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        return self._to_reviewer_read(self._load_enrolment_full(locked.id))

    def reject_completion_claim(
        self,
        ctx: RequestContext,
        enrolment_id: int,
        payload: RejectCompletionClaimRequest,
    ) -> ReviewerEnrolmentRead:
        locked = self._load_enrolment_locked(enrolment_id)
        self._require_reviewer_access(ctx, locked.worker_id)
        self._check_expected_version(locked, payload.version)

        clean_reason = payload.reason.strip()
        if len(clean_reason) < 3:
            raise AppError(
                status_code=422,
                code="VALIDATION_ERROR",
                message="A rejection reason (at least 3 characters) is required.",
            )

        if locked.status == "IN_PROGRESS":
            latest_evt = self.db.scalar(
                select(TrainingEnrolmentEvent)
                .where(TrainingEnrolmentEvent.enrolment_id == locked.id)
                .order_by(TrainingEnrolmentEvent.id.desc())
                .limit(1)
            )
            if (
                latest_evt is not None
                and latest_evt.from_status == "COMPLETION_CLAIMED"
                and (latest_evt.reason or "") == clean_reason
            ):
                return self._to_reviewer_read(self._load_enrolment_full(locked.id))
            raise ConflictError(
                "Training enrolment is IN_PROGRESS and does not match the rejected claim."
            )

        assert_valid_enrolment_transition(locked.status, "IN_PROGRESS")

        now = datetime.now(UTC)
        prev_status = locked.status
        locked.status = "IN_PROGRESS"
        locked.decision_reason = clean_reason
        locked.updated_at = now

        event = TrainingEnrolmentEvent(
            enrolment_id=locked.id,
            from_status=prev_status,
            to_status="IN_PROGRESS",
            actor_id=ctx.user.id,
            role=ctx.user.role,
            reason=clean_reason,
            confirmed_without_proof=False,
            at=now,
        )
        self.db.add(event)
        self.db.flush()

        worker_profile = self.db.get(WorkerProfile, locked.worker_id)
        assert worker_profile is not None
        self._emit_minimal_notification(
            event_id=event.id,
            user_id=worker_profile.user_id,
            notification_type="TRAINING_COMPLETION_REJECTED",
            title="Training completion claim returned",
            body="Your training completion claim needs attention. Open My Training for details.",
            entity_type="training_enrolment",
            entity_id=str(locked.id),
            now=now,
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_COMPLETION_CLAIM_REJECTED",
            entity="training_enrolment",
            entity_id=locked.id,
            old={"status": prev_status},
            new={"status": "IN_PROGRESS"},
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        return self._to_reviewer_read(self._load_enrolment_full(locked.id))

    # ------------------------------------------------------------------
    # Assessor Reassessment Hints & Admin Reporting (Read-Only)
    # ------------------------------------------------------------------

    def list_assessor_reassessment_hints(self, ctx: RequestContext) -> list[dict[str, Any]]:
        if ctx.user.role not in {"ASSESSOR", "ADMIN"}:
            raise ForbiddenError("Only assessors or admins can view reassessment hints.")
        stmt = (
            select(Notification)
            .where(
                Notification.user_id == ctx.user.id,
                Notification.notification_type == "TRAINING_COMPLETED_REASSESSMENT_HINT",
            )
            .order_by(Notification.created_at.desc(), Notification.id.desc())
        )
        rows = self.db.scalars(stmt).all()
        return [
            {
                "id": n.id,
                "notification_type": n.notification_type,
                "title": n.title,
                "body": n.body,
                "entity_type": n.entity_type,
                "entity_id": n.entity_id,
                "read_at": n.read_at,
                "created_at": n.created_at,
            }
            for n in rows
        ]

    def get_admin_completion_report(
        self,
        *,
        module_code: str | None = None,
        provider_id: int | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> TrainingCompletionReportResponse:
        rows = self.db.scalars(
            select(TrainingEnrolment)
            .options(selectinload(TrainingEnrolment.module).selectinload(TrainingModule.provider))
            .order_by(TrainingEnrolment.id.asc())
        ).all()

        latest_title_by_code = {
            code: title
            for code, title in self.db.execute(
                select(TrainingModule.code, TrainingModule.title).where(
                    TrainingModule.is_latest.is_(True)
                )
            ).all()
        }

        groups: dict[tuple[str, int], dict[str, Any]] = {}
        all_durations: list[float] = []
        overall_completed = 0
        overall_without_proof = 0
        overall_excluded = 0

        for r in rows:
            mod = r.module
            prov: TrainingProvider = mod.provider
            if module_code and r.module_code != module_code.strip().upper():
                continue
            if provider_id is not None and prov.id != provider_id:
                continue

            key = (r.module_code, prov.id)
            grp = groups.get(key)
            if grp is None:
                grp = {
                    "module_code": r.module_code,
                    "module_title": latest_title_by_code.get(r.module_code, mod.title),
                    "provider_id": prov.id,
                    "provider_name": prov.name,
                    "provider_city": prov.location,
                    "total_enrolments": 0,
                    "counts": defaultdict(int),
                    "confirmed_without_proof_count": 0,
                    "durations": [],
                    "excluded_duration_count": 0,
                }
                groups[key] = grp

            grp["total_enrolments"] += 1
            grp["counts"][r.status] += 1

            if r.status == "COMPLETED":
                overall_completed += 1
                if r.confirmed_without_proof:
                    grp["confirmed_without_proof_count"] += 1
                    overall_without_proof += 1
                if (
                    r.enrolled_at is not None
                    and r.completed_at is not None
                    and r.completed_at >= r.enrolled_at
                ):
                    hours = (r.completed_at - r.enrolled_at).total_seconds() / 3600.0
                    grp["durations"].append(hours)
                    all_durations.append(hours)
                else:
                    grp["excluded_duration_count"] += 1
                    overall_excluded += 1

        sorted_groups = sorted(
            groups.values(),
            key=lambda g: (
                g["module_code"].lower(),
                g["provider_name"].lower(),
                g["provider_id"],
            ),
        )
        total = len(sorted_groups)
        start = (page - 1) * page_size
        page_groups = sorted_groups[start : start + page_size]

        report_rows: list[TrainingCompletionReportRow] = []
        for g in page_groups:
            durs: list[float] = g["durations"]
            avg_h = (
                Decimal(str(round(sum(durs) / len(durs), 2))).quantize(Decimal("0.01"))
                if durs
                else None
            )
            med_h = (
                Decimal(str(round(statistics.median(durs), 2))).quantize(Decimal("0.01"))
                if durs
                else None
            )
            cnts = g["counts"]
            report_rows.append(
                TrainingCompletionReportRow(
                    module_code=g["module_code"],
                    module_title=g["module_title"],
                    provider_id=g["provider_id"],
                    provider_name=g["provider_name"],
                    provider_city=g["provider_city"],
                    total_enrolments=g["total_enrolments"],
                    requested_count=cnts["REQUESTED"],
                    enrolled_count=cnts["ENROLLED"],
                    in_progress_count=cnts["IN_PROGRESS"],
                    completion_claimed_count=cnts["COMPLETION_CLAIMED"],
                    completed_count=cnts["COMPLETED"],
                    withdrawn_count=cnts["WITHDRAWN"],
                    declined_count=cnts["DECLINED"],
                    confirmed_without_proof_count=g["confirmed_without_proof_count"],
                    duration_sample_count=len(durs),
                    excluded_duration_count=g["excluded_duration_count"],
                    avg_completion_hours=avg_h,
                    median_completion_hours=med_h,
                )
            )

        overall_avg = (
            Decimal(str(round(sum(all_durations) / len(all_durations), 2))).quantize(
                Decimal("0.01")
            )
            if all_durations
            else None
        )
        overall_med = (
            Decimal(str(round(statistics.median(all_durations), 2))).quantize(Decimal("0.01"))
            if all_durations
            else None
        )

        return TrainingCompletionReportResponse(
            items=report_rows,
            total=total,
            page=page,
            page_size=page_size,
            overall_completed_count=overall_completed,
            overall_confirmed_without_proof_count=overall_without_proof,
            overall_duration_sample_count=len(all_durations),
            overall_excluded_duration_count=overall_excluded,
            overall_avg_completion_hours=overall_avg,
            overall_median_completion_hours=overall_med,
        )

    def export_admin_completion_csv(
        self,
        *,
        module_code: str | None = None,
        provider_id: int | None = None,
    ) -> str:
        """
        Export enrolment & confirmed-completion summary CSV for ADMIN only.
        Contains worker_id only (no contact details, names, or free-text notes/reasons),
        with formula characters (=, +, -, @, tab, CR) neutralized in all text cells.
        """
        rows = self.db.scalars(
            select(TrainingEnrolment)
            .options(selectinload(TrainingEnrolment.module).selectinload(TrainingModule.provider))
            .order_by(TrainingEnrolment.id.asc())
        ).all()

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "enrolment_id",
                "worker_id",
                "module_code",
                "module_title",
                "module_revision",
                "provider_name",
                "provider_city",
                "status",
                "reported_progress_percent",
                "confirmed_without_proof",
                "enrolled_at",
                "started_at",
                "completion_claimed_at",
                "completed_at",
                "confirmed_at",
                "completion_hours",
            ]
        )

        for r in rows:
            mod = r.module
            prov = mod.provider
            if module_code and r.module_code != module_code.strip().upper():
                continue
            if provider_id is not None and prov.id != provider_id:
                continue

            completion_hours = ""
            if (
                r.status == "COMPLETED"
                and r.enrolled_at is not None
                and r.completed_at is not None
                and r.completed_at >= r.enrolled_at
            ):
                hours_val = (r.completed_at - r.enrolled_at).total_seconds() / 3600.0
                completion_hours = f"{hours_val:.2f}"

            writer.writerow(
                [
                    r.id,
                    r.worker_id,
                    _csv_safe_text(r.module_code),
                    _csv_safe_text(mod.title),
                    r.module_revision,
                    _csv_safe_text(prov.name),
                    _csv_safe_text(prov.location),
                    _csv_safe_text(r.status),
                    ""
                    if r.reported_progress_percent is None
                    else r.reported_progress_percent,
                    "true" if r.confirmed_without_proof else "false",
                    r.enrolled_at.isoformat() if r.enrolled_at else "",
                    r.started_at.isoformat() if r.started_at else "",
                    r.completion_claimed_at.isoformat() if r.completion_claimed_at else "",
                    r.completed_at.isoformat() if r.completed_at else "",
                    r.confirmed_at.isoformat() if r.confirmed_at else "",
                    completion_hours,
                ]
            )

        return buf.getvalue()
