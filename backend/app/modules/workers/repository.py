from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.workers.models import (
    Consent,
    DataDeletionRequest,
    WorkerDocument,
    WorkerProfile,
    WorkerSkill,
    WorkExperience,
)


class WorkerRepository:
    """Data-access layer for worker profiles, experiences, documents, skills, and consents."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_profile_by_user_id(self, user_id: int) -> WorkerProfile | None:
        stmt = select(WorkerProfile).where(WorkerProfile.user_id == user_id)
        return self.db.scalar(stmt)

    def get_profile_by_id(self, worker_id: int) -> WorkerProfile | None:
        stmt = select(WorkerProfile).where(WorkerProfile.id == worker_id)
        return self.db.scalar(stmt)

    def create_profile(self, *, user_id: int, preferred_language: str) -> WorkerProfile:
        profile = WorkerProfile(
            user_id=user_id,
            preferred_language=preferred_language,
        )
        self.db.add(profile)
        self.db.flush()
        return profile

    def list_experiences(self, worker_id: int) -> list[WorkExperience]:
        stmt = (
            select(WorkExperience)
            .where(WorkExperience.worker_id == worker_id)
            .order_by(WorkExperience.id.asc())
        )
        return list(self.db.scalars(stmt).all())

    def get_experience(self, exp_id: int, worker_id: int) -> WorkExperience | None:
        stmt = select(WorkExperience).where(
            WorkExperience.id == exp_id,
            WorkExperience.worker_id == worker_id,
        )
        return self.db.scalar(stmt)

    def add_experience(self, exp: WorkExperience) -> WorkExperience:
        self.db.add(exp)
        self.db.flush()
        return exp

    def list_documents(self, worker_id: int) -> list[WorkerDocument]:
        stmt = (
            select(WorkerDocument)
            .where(WorkerDocument.worker_id == worker_id)
            .order_by(WorkerDocument.id.desc())
        )
        return list(self.db.scalars(stmt).all())

    def add_document(self, doc: WorkerDocument) -> WorkerDocument:
        self.db.add(doc)
        self.db.flush()
        return doc

    def list_skills(self, worker_id: int) -> list[WorkerSkill]:
        stmt = (
            select(WorkerSkill)
            .where(WorkerSkill.worker_id == worker_id)
            .order_by(WorkerSkill.id.asc())
        )
        return list(self.db.scalars(stmt).all())

    def get_skill_by_id(self, skill_id: int, worker_id: int) -> WorkerSkill | None:
        stmt = select(WorkerSkill).where(
            WorkerSkill.id == skill_id,
            WorkerSkill.worker_id == worker_id,
        )
        return self.db.scalar(stmt)

    def get_skill_by_name(self, worker_id: int, skill_name: str) -> WorkerSkill | None:
        stmt = select(WorkerSkill).where(
            WorkerSkill.worker_id == worker_id,
            func.lower(WorkerSkill.skill_name) == skill_name.strip().lower(),
        )
        return self.db.scalar(stmt)

    def add_skill(self, skill: WorkerSkill) -> WorkerSkill:
        self.db.add(skill)
        self.db.flush()
        return skill

    def list_consents(self, user_id: int) -> list[Consent]:
        stmt = (
            select(Consent)
            .where(Consent.user_id == user_id)
            .order_by(Consent.id.asc())
        )
        return list(self.db.scalars(stmt).all())

    def get_latest_consent(self, user_id: int, consent_type: str) -> Consent | None:
        """Return the latest consent ledger entry for a user and consent type."""
        stmt = (
            select(Consent)
            .where(Consent.user_id == user_id, Consent.consent_type == consent_type)
            .order_by(Consent.created_at.desc(), Consent.id.desc())
            .limit(1)
        )
        return self.db.scalar(stmt)

    def has_active_consent(self, user_id: int, consent_type: str) -> bool:
        """Return True if the latest consent entry for this type is granted."""
        latest = self.get_latest_consent(user_id, consent_type)
        return latest is not None and bool(latest.granted)

    def add_consent(self, consent: Consent) -> Consent:
        self.db.add(consent)
        self.db.flush()
        return consent

    def list_deletion_requests(self, worker_id: int) -> list[DataDeletionRequest]:
        stmt = (
            select(DataDeletionRequest)
            .where(DataDeletionRequest.worker_id == worker_id)
            .order_by(DataDeletionRequest.id.desc())
        )
        return list(self.db.scalars(stmt).all())

    def add_deletion_request(self, req: DataDeletionRequest) -> DataDeletionRequest:
        self.db.add(req)
        self.db.flush()
        return req
