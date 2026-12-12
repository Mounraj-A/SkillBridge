import re
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentStatusHistory,
    AssessmentTask,
    Notification,
)
from app.modules.assessments.repository import AssessmentRepository
from app.modules.assessments.schemas import (
    AssessmentAssignmentRead,
    AssessmentAssignRequest,
    AssessmentCancelRequest,
    AssessmentCreateRequest,
    AssessmentMode,
    AssessmentScheduleRequest,
    AssessmentStatusHistoryRead,
    AssessmentTaskRead,
    NotificationRead,
    WorkerAssessmentRead,
)
from app.modules.assessments.state_machine import assert_valid_transition
from app.modules.assessors.models import AssessorProfile
from app.modules.assessors.repository import AssessorRepository
from app.modules.audit.service import AuditService
from app.modules.notifications.service import NotificationService
from app.modules.qualifications.matching.repository import MatchingRepository
from app.modules.workers.repository import WorkerRepository
from app.modules.workers.service import RequestContext


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _trade_matches_qualification(
    specialisations: list[str], *, sector: str, title: str
) -> bool:
    target = f"{sector} {title}".lower()
    for item in specialisations:
        cleaned = item.strip().lower()
        if not cleaned:
            continue
        if cleaned in target:
            return True
        tokens = {tok for tok in re.findall(r"[a-zA-Z]{3,}", cleaned)}
        if any(tok in target for tok in tokens):
            return True
    return False


def _to_assignment_read(row: AssessmentAssignment) -> AssessmentAssignmentRead:
    warning = (
        "ILLUSTRATIVE qualification — prototype assessment only."
        if row.qualification.is_illustrative
        else None
    )
    return AssessmentAssignmentRead(
        id=row.id,
        worker_id=row.worker_id,
        worker_name=row.worker.user.name,
        assessor_id=row.assessor_id,
        assessor_name=row.assessor.user.name if row.assessor else None,
        qualification_id=row.qualification_id,
        qualification_code=row.qualification.code,
        qualification_title=row.qualification.title,
        qualification_version_id=row.qualification_version_id,
        qualification_version=row.qualification_version.version,
        is_illustrative=row.qualification.is_illustrative,
        warning=warning,
        mode=cast(AssessmentMode, row.mode),
        scheduled_at=row.scheduled_at,
        duration_minutes=row.duration_minutes,
        venue=row.venue,
        instructions=row.instructions,
        status=row.status,
        created_by=row.created_by,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
        tasks=[AssessmentTaskRead.model_validate(t) for t in row.tasks],
        history=[AssessmentStatusHistoryRead.model_validate(h) for h in row.history],
    )


def _worker_approval_status_label(status: str) -> str | None:
    if status == "AWAITING_FINAL_DECISION":
        return "Awaiting decision"
    if status in {"APPROVED", "REJECTED", "REASSESSMENT_REQUIRED"}:
        return "Decision recorded"
    return None


def _to_worker_assessment_read(row: AssessmentAssignment) -> WorkerAssessmentRead:
    return WorkerAssessmentRead(
        id=row.id,
        status=row.status,
        mode=cast(AssessmentMode, row.mode),
        scheduled_at=row.scheduled_at,
        duration_minutes=row.duration_minutes,
        venue=row.venue,
        instructions=row.instructions,
        qualification_code=row.qualification.code,
        qualification_title=row.qualification.title,
        qualification_version=row.qualification_version.version,
        is_illustrative=row.qualification.is_illustrative,
        assessor_display_name=row.assessor.user.name if row.assessor else None,
        approval_status_label=_worker_approval_status_label(row.status),
        tasks=[AssessmentTaskRead.model_validate(t) for t in row.tasks],
        updated_at=row.updated_at,
    )


class AssessmentService:
    """Business logic for assessment assignment creation, validation, scheduling, and lifecycle."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = AssessmentRepository(db)
        self.worker_repo = WorkerRepository(db)
        self.matching_repo = MatchingRepository(db)
        self.assessor_repo = AssessorRepository(db)
        self.audit = AuditService(db)

    def _check_version(self, assignment: AssessmentAssignment, expected: int | None) -> None:
        if expected is not None and assignment.version != expected:
            raise ConflictError(
                "Assessment assignment was modified concurrently (version mismatch). "
                "Please refresh and retry."
            )

    def _commit_with_optimistic_lock(self) -> None:
        try:
            self.db.commit()
        except StaleDataError as exc:
            self.db.rollback()
            raise ConflictError(
                "Assessment assignment was modified concurrently (version mismatch). "
                "Please refresh and retry."
            ) from exc

    def _validate_assessor_rules(
        self,
        assessor: AssessorProfile,
        assignment: AssessmentAssignment,
        *,
        slot_start: datetime | None,
        slot_end: datetime | None,
    ) -> None:
        if not assessor.active or assessor.user.status != "ACTIVE":
            raise BadRequestError("Assessor is inactive and cannot be assigned.")

        now = datetime.now(UTC)
        check_start = slot_start or now
        check_end = slot_end or now

        # Compute expiry strictly from valid_from/valid_until alongside VERIFIED status.
        valid_cred = next(
            (
                c
                for c in assessor.credentials
                if c.status == "VERIFIED"
                and c.valid_from <= check_start
                and c.valid_until >= check_end
            ),
            None,
        )
        if valid_cred is None:
            raise BadRequestError(
                "Assessor lacks a verified non-expired credential covering the assessment window."
            )

        if not _trade_matches_qualification(
            list(assessor.trade_specialisations or []),
            sector=assignment.qualification.sector,
            title=assignment.qualification.title,
        ):
            raise BadRequestError(
                "Assessor trade specialisations do not match the qualification sector or trade."
            )

        if slot_start is not None and slot_end is not None:
            has_window = any(
                slot.start_at <= slot_start and slot.end_at >= slot_end
                for slot in assessor.availability_slots
            )
            if not has_window:
                raise ConflictError(
                    "Assessor does not have an availability window covering this time slot."
                )
            conflict = self.repo.find_overlapping_for_assessor(
                assessor.id,
                exclude_assignment_id=assignment.id,
                slot_start=slot_start,
                slot_end=slot_end,
            )
            if conflict is not None:
                raise ConflictError(
                    f"Assessor already has an overlapping assignment (#{conflict.id}) "
                    "in this time window."
                )

    def _create_minimal_notifications(
        self,
        *,
        assignment: AssessmentAssignment,
        notification_type: str,
        title: str,
        body: str,
        include_assessor: bool = True,
        scheduled_at: datetime | None = None,
    ) -> None:
        # Minimal notification data only (no mobile numbers, emails, or personal details).
        nsvc = NotificationService(self.repo.db)
        nsvc.create_notification(
            user_id=assignment.worker.user_id,
            notification_type=notification_type,
            title=title,
            body=body,
            entity_type="assessment_assignment",
            entity_id=str(assignment.id),
            scheduled_at=scheduled_at,
        )
        if include_assessor and assignment.assessor is not None:
            nsvc.create_notification(
                user_id=assignment.assessor.user_id,
                notification_type=notification_type,
                title=title,
                body=body,
                entity_type="assessment_assignment",
                entity_id=str(assignment.id),
                scheduled_at=scheduled_at,
            )

    def list_assignments(
        self,
        *,
        status_filter: str | None = None,
        worker_id: int | None = None,
        assessor_id: int | None = None,
    ) -> list[AssessmentAssignmentRead]:
        rows = self.repo.list_assignments(
            status_filter=status_filter,
            worker_id=worker_id,
            assessor_id=assessor_id,
        )
        return [_to_assignment_read(r) for r in rows]

    def get_assignment_for_actor(
        self, ctx: RequestContext, assignment_id: int
    ) -> AssessmentAssignmentRead:
        row = self.repo.get_by_id(assignment_id)
        if row is None:
            raise NotFoundError("Assessment assignment not found")
        if ctx.user.role == "ADMIN":
            return _to_assignment_read(row)
        if ctx.user.role == "ASSESSOR":
            assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
            if assessor is None or row.assessor_id != assessor.id:
                raise ForbiddenError("You can only view assignments assigned to you.")
            return _to_assignment_read(row)
        raise ForbiddenError("Access denied")

    def list_for_worker(self, ctx: RequestContext) -> list[WorkerAssessmentRead]:
        profile = self.worker_repo.get_profile_by_user_id(ctx.user.id)
        if profile is None:
            return []
        rows = self.repo.list_assignments(worker_id=profile.id)
        return [_to_worker_assessment_read(r) for r in rows]

    def list_for_assessor(self, ctx: RequestContext) -> list[AssessmentAssignmentRead]:
        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None:
            return []
        rows = self.repo.list_assignments(assessor_id=assessor.id)
        return [_to_assignment_read(r) for r in rows]

    def list_notifications_for_user(self, ctx: RequestContext) -> list[NotificationRead]:
        rows = self.db.scalars(
            select(Notification)
            .where(Notification.user_id == ctx.user.id)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(50)
        ).all()
        return [NotificationRead.model_validate(r) for r in rows]

    def mark_notification_read(
        self, ctx: RequestContext, notification_id: int
    ) -> NotificationRead:
        notif = self.db.scalar(
            select(Notification).where(
                Notification.id == notification_id,
                Notification.user_id == ctx.user.id,
            )
        )
        if notif is None:
            raise NotFoundError("Notification not found")
        if notif.read_at is None:
            notif.read_at = datetime.now(UTC)
            self.db.commit()
            self.db.refresh(notif)
        return NotificationRead.model_validate(notif)

    def create_assignment(
        self, ctx: RequestContext, payload: AssessmentCreateRequest
    ) -> AssessmentAssignmentRead:
        worker = self.worker_repo.get_profile_by_id(payload.worker_id)
        if worker is None:
            raise NotFoundError("Worker profile not found")

        choice = self.matching_repo.get_choice_by_worker_id(worker.id)
        if choice is None or choice.status not in {"CHOSEN", "REVIEW_REQUESTED"}:
            raise BadRequestError(
                "Worker must select a suggested qualification (CHOSEN or REVIEW_REQUESTED) "
                "before creating an assessment assignment."
            )

        pinned_version = choice.qualification_version
        qual = pinned_version.qualification
        if not pinned_version.is_active or pinned_version.status != "ACTIVE":
            raise ConflictError(
                "Worker's chosen qualification version is no longer ACTIVE. "
                "Ask the worker to select an active version."
            )
        if qual.is_illustrative and settings.ENVIRONMENT.strip().lower() == "production":
            raise ForbiddenError(
                "Assessments cannot be created for illustrative qualifications in production."
            )

        if self.repo.get_open_by_worker_and_qualification(worker.id, qual.id) is not None:
            raise ConflictError("Worker already has an open assignment for this qualification.")

        now = datetime.now(UTC)
        assignment = AssessmentAssignment(
            worker_id=worker.id,
            assessor_id=None,
            qualification_id=qual.id,
            qualification_version_id=pinned_version.id,
            mode=payload.mode,
            scheduled_at=None,
            duration_minutes=60,
            venue=None,
            status="PROFILE_SUBMITTED",
            created_by=ctx.user.id,
            created_at=now,
            updated_at=now,
        )
        for idx, nos in enumerate(pinned_version.nos_items, start=1):
            assignment.tasks.append(
                AssessmentTask(
                    nos_id=nos.id,
                    nos_code=nos.nos_code,
                    title=nos.title,
                    sort_order=nos.sort_order or idx,
                )
            )

        try:
            self.repo.add_assignment(assignment)
        except IntegrityError as exc:
            self.db.rollback()
            raise ConflictError(
                "Worker already has an open assignment for this qualification."
            ) from exc

        self.repo.add_history(
            AssessmentStatusHistory(
                assignment_id=assignment.id,
                from_status=None,
                to_status="PROFILE_SUBMITTED",
                actor_id=ctx.user.id,
                reason=payload.note.strip() if payload.note else "Assignment created",
                at=now,
            )
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSMENT_CREATED",
            entity="assessment_assignment",
            entity_id=assignment.id,
            old=None,
            new={
                "worker_id": worker.id,
                "qualification_id": qual.id,
                "qualification_version_id": pinned_version.id,
                "status": "PROFILE_SUBMITTED",
                "task_count": len(assignment.tasks),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        created = self.repo.get_by_id(assignment.id)
        assert created is not None
        return _to_assignment_read(created)

    def assign_assessor(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: AssessmentAssignRequest,
    ) -> AssessmentAssignmentRead:
        assignment = self.repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")
        self._check_version(assignment, payload.version)
        assert_valid_transition(assignment.status, "ASSESSMENT_ASSIGNED")

        assessor = self.assessor_repo.get_by_id_for_update(payload.assessor_id)
        if assessor is None:
            raise NotFoundError("Assessor profile not found")

        slot_start = assignment.scheduled_at
        slot_end = (
            slot_start + timedelta(minutes=assignment.duration_minutes)
            if slot_start is not None
            else None
        )
        self._validate_assessor_rules(
            assessor,
            assignment,
            slot_start=slot_start,
            slot_end=slot_end,
        )

        old_status = assignment.status
        old_assessor = assignment.assessor_id
        now = datetime.now(UTC)

        assignment.assessor_id = assessor.id
        assignment.assessor = assessor
        assignment.status = "ASSESSMENT_ASSIGNED"
        assignment.updated_at = now

        self.repo.add_history(
            AssessmentStatusHistory(
                assignment_id=assignment.id,
                from_status=old_status,
                to_status="ASSESSMENT_ASSIGNED",
                actor_id=ctx.user.id,
                reason=payload.reason.strip() if payload.reason else "Assessor assigned",
                at=now,
            )
        )
        self._create_minimal_notifications(
            assignment=assignment,
            notification_type="ASSESSMENT_ASSIGNED",
            title="Assessor assigned",
            body=f"Assessment #{assignment.id} ({assignment.qualification.code}) assigned.",
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSMENT_ASSIGNED",
            entity="assessment_assignment",
            entity_id=assignment.id,
            old={"status": old_status, "assessor_id": old_assessor},
            new={"status": "ASSESSMENT_ASSIGNED", "assessor_id": assessor.id},
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        refreshed = self.repo.get_by_id(assignment.id)
        assert refreshed is not None
        return _to_assignment_read(refreshed)

    def schedule_assignment(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: AssessmentScheduleRequest,
    ) -> AssessmentAssignmentRead:
        assignment = self.repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")
        self._check_version(assignment, payload.version)
        if assignment.assessor_id is None:
            raise BadRequestError("Assign an assessor before scheduling the assessment.")
        assert_valid_transition(assignment.status, "SCHEDULED")

        slot_start = _to_utc(payload.scheduled_at)
        now = datetime.now(UTC)
        if slot_start <= now:
            raise BadRequestError("Scheduled assessment time must be in the future (UTC).")
        slot_end = slot_start + timedelta(minutes=payload.duration_minutes)

        assessor = self.assessor_repo.get_by_id_for_update(assignment.assessor_id)
        if assessor is None:
            raise NotFoundError("Assigned assessor profile not found")

        self._validate_assessor_rules(
            assessor,
            assignment,
            slot_start=slot_start,
            slot_end=slot_end,
        )

        old_state = {
            "status": assignment.status,
            "scheduled_at": (
                assignment.scheduled_at.isoformat() if assignment.scheduled_at else None
            ),
            "duration_minutes": assignment.duration_minutes,
            "mode": assignment.mode,
            "venue": assignment.venue,
            "instructions": assignment.instructions,
        }
        is_reschedule = assignment.status == "SCHEDULED"

        assignment.scheduled_at = slot_start
        assignment.duration_minutes = payload.duration_minutes
        if payload.mode is not None:
            assignment.mode = payload.mode
        if payload.venue is not None:
            assignment.venue = payload.venue.strip() or None
        if payload.instructions is not None:
            assignment.instructions = payload.instructions.strip() or None
        assignment.status = "SCHEDULED"
        assignment.updated_at = now

        notif_type = "ASSESSMENT_RESCHEDULED" if is_reschedule else "ASSESSMENT_SCHEDULED"
        self.repo.add_history(
            AssessmentStatusHistory(
                assignment_id=assignment.id,
                from_status=old_state["status"],
                to_status="SCHEDULED",
                actor_id=ctx.user.id,
                reason=payload.reason.strip()
                if payload.reason
                else ("Assessment rescheduled" if is_reschedule else "Assessment scheduled"),
                at=now,
            )
        )
        self._create_minimal_notifications(
            assignment=assignment,
            notification_type=notif_type,
            title="Assessment rescheduled" if is_reschedule else "Assessment scheduled",
            body=(
                f"Assessment #{assignment.id} ({assignment.qualification.code}) set for "
                f"{slot_start.strftime('%Y-%m-%d %H:%M UTC')} ({assignment.mode})."
            ),
            scheduled_at=slot_start,
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action=notif_type,
            entity="assessment_assignment",
            entity_id=assignment.id,
            old=old_state,
            new={
                "status": "SCHEDULED",
                "scheduled_at": slot_start.isoformat(),
                "duration_minutes": assignment.duration_minutes,
                "mode": assignment.mode,
                "venue": assignment.venue,
                "instructions": assignment.instructions,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        refreshed = self.repo.get_by_id(assignment.id)
        assert refreshed is not None
        return _to_assignment_read(refreshed)

    def cancel_assignment(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: AssessmentCancelRequest,
    ) -> AssessmentAssignmentRead:
        assignment = self.repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")
        self._check_version(assignment, payload.version)
        assert_valid_transition(assignment.status, "CANCELLED")

        old_status = assignment.status
        now = datetime.now(UTC)
        clean_reason = payload.reason.strip()

        assignment.status = "CANCELLED"
        assignment.updated_at = now

        self.repo.add_history(
            AssessmentStatusHistory(
                assignment_id=assignment.id,
                from_status=old_status,
                to_status="CANCELLED",
                actor_id=ctx.user.id,
                reason=clean_reason,
                at=now,
            )
        )
        self._create_minimal_notifications(
            assignment=assignment,
            notification_type="ASSESSMENT_CANCELLED",
            title="Assessment cancelled",
            body=f"Assessment #{assignment.id} ({assignment.qualification.code}) was cancelled.",
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSMENT_CANCELLED",
            entity="assessment_assignment",
            entity_id=assignment.id,
            old={"status": old_status},
            new={"status": "CANCELLED", "reason": clean_reason},
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        refreshed = self.repo.get_by_id(assignment.id)
        assert refreshed is not None
        return _to_assignment_read(refreshed)
