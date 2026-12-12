from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentStatusHistory,
    Notification,
)
from app.modules.assessments.state_machine import TERMINAL_ASSESSMENT_STATUSES
from app.modules.assessors.models import AssessorProfile
from app.modules.workers.models import WorkerProfile


class AssessmentRepository:
    """Data-access layer for assessment assignments, NOS tasks, history, and notifications."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def _detail_options(self) -> tuple[object, ...]:
        return (
            selectinload(AssessmentAssignment.worker).selectinload(WorkerProfile.user),
            selectinload(AssessmentAssignment.assessor).selectinload(AssessorProfile.user),
            selectinload(AssessmentAssignment.qualification),
            selectinload(AssessmentAssignment.qualification_version),
            selectinload(AssessmentAssignment.tasks),
            selectinload(AssessmentAssignment.history),
        )

    def list_assignments(
        self,
        *,
        status_filter: str | None = None,
        worker_id: int | None = None,
        assessor_id: int | None = None,
    ) -> list[AssessmentAssignment]:
        stmt = select(AssessmentAssignment).order_by(AssessmentAssignment.id.desc())
        if status_filter:
            stmt = stmt.where(AssessmentAssignment.status == status_filter)
        if worker_id is not None:
            stmt = stmt.where(AssessmentAssignment.worker_id == worker_id)
        if assessor_id is not None:
            stmt = stmt.where(AssessmentAssignment.assessor_id == assessor_id)
        stmt = stmt.options(
            selectinload(AssessmentAssignment.worker).selectinload(WorkerProfile.user),
            selectinload(AssessmentAssignment.assessor).selectinload(AssessorProfile.user),
            selectinload(AssessmentAssignment.qualification),
            selectinload(AssessmentAssignment.qualification_version),
            selectinload(AssessmentAssignment.tasks),
            selectinload(AssessmentAssignment.history),
        )
        return list(self.db.scalars(stmt).all())

    def get_by_id(self, assignment_id: int) -> AssessmentAssignment | None:
        stmt = (
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == assignment_id)
            .options(
                selectinload(AssessmentAssignment.worker).selectinload(WorkerProfile.user),
                selectinload(AssessmentAssignment.assessor).selectinload(AssessorProfile.user),
                selectinload(AssessmentAssignment.qualification),
                selectinload(AssessmentAssignment.qualification_version),
                selectinload(AssessmentAssignment.tasks),
                selectinload(AssessmentAssignment.history),
            )
        )
        return self.db.scalar(stmt)

    def get_by_id_for_update(self, assignment_id: int) -> AssessmentAssignment | None:
        stmt = (
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == assignment_id)
            .with_for_update(of=AssessmentAssignment)
            .options(
                selectinload(AssessmentAssignment.worker).selectinload(WorkerProfile.user),
                selectinload(AssessmentAssignment.assessor).selectinload(AssessorProfile.user),
                selectinload(AssessmentAssignment.qualification),
                selectinload(AssessmentAssignment.qualification_version),
                selectinload(AssessmentAssignment.tasks),
                selectinload(AssessmentAssignment.history),
            )
        )
        return self.db.scalar(stmt)

    def get_open_by_worker_and_qualification(
        self, worker_id: int, qualification_id: int
    ) -> AssessmentAssignment | None:
        stmt = select(AssessmentAssignment).where(
            AssessmentAssignment.worker_id == worker_id,
            AssessmentAssignment.qualification_id == qualification_id,
            AssessmentAssignment.status.notin_(tuple(TERMINAL_ASSESSMENT_STATUSES)),
        )
        return self.db.scalar(stmt)

    def find_overlapping_for_assessor(
        self,
        assessor_id: int,
        *,
        exclude_assignment_id: int,
        slot_start: datetime,
        slot_end: datetime,
    ) -> AssessmentAssignment | None:
        stmt = select(AssessmentAssignment).where(
            AssessmentAssignment.assessor_id == assessor_id,
            AssessmentAssignment.id != exclude_assignment_id,
            AssessmentAssignment.scheduled_at.is_not(None),
            AssessmentAssignment.status.notin_(tuple(TERMINAL_ASSESSMENT_STATUSES)),
        )
        candidates = list(self.db.scalars(stmt).all())
        for existing in candidates:
            assert existing.scheduled_at is not None
            ex_start = existing.scheduled_at
            ex_end = ex_start + timedelta(minutes=existing.duration_minutes)
            if ex_start < slot_end and ex_end > slot_start:
                return existing
        return None

    def add_assignment(self, assignment: AssessmentAssignment) -> AssessmentAssignment:
        self.db.add(assignment)
        self.db.flush()
        return assignment

    def add_history(self, entry: AssessmentStatusHistory) -> AssessmentStatusHistory:
        self.db.add(entry)
        self.db.flush()
        return entry

    def add_notifications(self, items: list[Notification]) -> None:
        self.db.add_all(items)
        self.db.flush()
