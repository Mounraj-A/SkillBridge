from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.modules.assessments.models import AssessmentAssignment
from app.modules.assessments.state_machine import TERMINAL_ASSESSMENT_STATUSES
from app.modules.assessors.models import (
    AssessorAvailability,
    AssessorCredential,
    AssessorProfile,
)
from app.modules.users.models import User


class AssessorRepository:
    """Data-access layer for assessor profiles, credentials, and availability windows."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def list_assessors(self) -> list[AssessorProfile]:
        stmt = (
            select(AssessorProfile)
            .order_by(AssessorProfile.id.asc())
            .options(
                selectinload(AssessorProfile.user),
                selectinload(AssessorProfile.credentials),
                selectinload(AssessorProfile.availability_slots),
            )
        )
        return list(self.db.scalars(stmt).all())

    def get_by_id(self, assessor_id: int) -> AssessorProfile | None:
        stmt = (
            select(AssessorProfile)
            .where(AssessorProfile.id == assessor_id)
            .options(
                selectinload(AssessorProfile.user),
                selectinload(AssessorProfile.credentials),
                selectinload(AssessorProfile.availability_slots),
            )
        )
        return self.db.scalar(stmt)

    def get_by_id_for_update(self, assessor_id: int) -> AssessorProfile | None:
        """Lock assessor profile row (SELECT ... FOR UPDATE) to serialize concurrent scheduling."""
        stmt = (
            select(AssessorProfile)
            .where(AssessorProfile.id == assessor_id)
            .with_for_update()
        )
        assessor = self.db.scalar(stmt)
        if assessor is not None:
            # Ensure related rows are fresh under this transaction.
            self.db.refresh(assessor)
        return assessor

    def get_by_user_id(self, user_id: int) -> AssessorProfile | None:
        stmt = (
            select(AssessorProfile)
            .where(AssessorProfile.user_id == user_id)
            .options(
                selectinload(AssessorProfile.user),
                selectinload(AssessorProfile.credentials),
                selectinload(AssessorProfile.availability_slots),
            )
        )
        return self.db.scalar(stmt)

    def get_user_by_id(self, user_id: int) -> User | None:
        return self.db.scalar(select(User).where(User.id == user_id))

    def has_open_assignments(self, assessor_id: int) -> bool:
        stmt = (
            select(AssessmentAssignment.id)
            .where(
                AssessmentAssignment.assessor_id == assessor_id,
                AssessmentAssignment.status.notin_(tuple(TERMINAL_ASSESSMENT_STATUSES)),
            )
            .limit(1)
        )
        return self.db.scalar(stmt) is not None

    def get_credential(self, assessor_id: int, cred_id: int) -> AssessorCredential | None:
        stmt = select(AssessorCredential).where(
            AssessorCredential.id == cred_id,
            AssessorCredential.assessor_id == assessor_id,
        )
        return self.db.scalar(stmt)

    def add_profile(self, profile: AssessorProfile) -> AssessorProfile:
        self.db.add(profile)
        self.db.flush()
        return profile

    def add_credential(self, cred: AssessorCredential) -> AssessorCredential:
        self.db.add(cred)
        self.db.flush()
        return cred

    def add_availability(self, slot: AssessorAvailability) -> AssessorAvailability:
        self.db.add(slot)
        self.db.flush()
        return slot
