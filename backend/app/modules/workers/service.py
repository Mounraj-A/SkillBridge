from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import BadRequestError, NotFoundError
from app.core.file_validation import validate_worker_document
from app.core.rbac import CurrentUser, ensure_worker_access
from app.core.storage import ObjectStorage
from app.modules.audit.service import AuditService
from app.modules.workers.models import (
    Consent,
    DataDeletionRequest,
    WorkerDocument,
    WorkerProfile,
    WorkerSkill,
    WorkExperience,
)
from app.modules.workers.repository import WorkerRepository
from app.modules.workers.schemas import (
    ConsentCreate,
    ConsentRead,
    ConsentsOverview,
    ConsentType,
    DeletionRequestRead,
    WorkerDataExport,
    WorkerDocumentRead,
    WorkerProfileRead,
    WorkerProfileUpdate,
    WorkerSkillItem,
    WorkerSkillRead,
    WorkExperienceCreate,
    WorkExperienceRead,
    WorkExperienceUpdate,
)

_ALLOWED_DOC_TYPES = {"CERTIFICATE", "EMPLOYER_LETTER", "WORK_SAMPLE", "ID_DOC", "OTHER"}


@dataclass(frozen=True)
class RequestContext:
    """Actor and client metadata used for audit logging."""

    user: CurrentUser
    ip: str | None = None
    device: str | None = None


def compute_profile_completion(
    *,
    profile: WorkerProfile,
    consents: list[Consent],
    experiences: list[WorkExperience],
    skills: list[WorkerSkill],
) -> tuple[int, list[str]]:
    """Compute weighted profile completion percentage (0-100) and missing items."""
    score = 0
    missing: list[str] = []

    if profile.trade and profile.trade.strip():
        score += 15
    else:
        missing.append("trade")

    if profile.years_experience is not None:
        score += 15
    else:
        missing.append("years_experience")

    if profile.location and profile.location.strip():
        score += 10
    else:
        missing.append("location")

    if profile.preferred_language and profile.preferred_language.strip():
        score += 10
    else:
        missing.append("preferred_language")

    latest_data_consent = next(
        (c for c in reversed(consents) if c.consent_type == "DATA"),
        None,
    )
    if latest_data_consent is not None and latest_data_consent.granted:
        score += 15
    else:
        missing.append("data_consent")

    has_submitted_exp = any(exp.status == "SUBMITTED" for exp in experiences)
    has_draft_exp = any(exp.status == "DRAFT" for exp in experiences)
    if has_submitted_exp:
        score += 20
    elif has_draft_exp:
        score += 10
        missing.append("submitted_experience")
    else:
        missing.append("work_experience")

    has_active_skill = any(skill.status != "REMOVED" for skill in skills)
    if has_active_skill:
        score += 15
    else:
        missing.append("declared_skills")

    return score, missing


def _profile_snapshot(profile: WorkerProfile) -> dict[str, Any]:
    return {
        "trade": profile.trade,
        "years_experience": profile.years_experience,
        "location": profile.location,
        "dob": profile.dob.isoformat() if profile.dob else None,
        "gender": profile.gender,
        "preferred_language": profile.preferred_language,
    }


def _experience_snapshot(exp: WorkExperience) -> dict[str, Any]:
    return {
        "trade": exp.trade,
        "role_title": exp.role_title,
        "employer_name": exp.employer_name,
        "years_experience": exp.years_experience,
        "daily_activities": exp.daily_activities,
        "original_description": exp.original_description,
        "status": exp.status,
    }


class WorkerService:
    """Business logic for worker profiles, experiences, documents, skills, and consents."""

    def __init__(self, db: Session, storage: ObjectStorage | None = None) -> None:
        self.db = db
        self.repo = WorkerRepository(db)
        self.audit = AuditService(db)
        self.storage = storage

    def _get_or_create_profile(self, user: CurrentUser) -> WorkerProfile:
        profile = self.repo.get_profile_by_user_id(user.id)
        if profile is None:
            profile = self.repo.create_profile(
                user_id=user.id,
                preferred_language=user.language,
            )
            self.audit.log(
                actor_id=user.id,
                action="WORKER_PROFILE_INITIALIZED",
                entity="worker_profile",
                entity_id=profile.id,
                old=None,
                new=_profile_snapshot(profile),
            )
            self.db.commit()
            self.db.refresh(profile)
        return profile

    def _build_profile_read(self, profile: WorkerProfile) -> WorkerProfileRead:
        consents = self.repo.list_consents(profile.user_id)
        experiences = self.repo.list_experiences(profile.id)
        skills = self.repo.list_skills(profile.id)
        pct, missing = compute_profile_completion(
            profile=profile,
            consents=consents,
            experiences=experiences,
            skills=skills,
        )
        return WorkerProfileRead(
            id=profile.id,
            user_id=profile.user_id,
            trade=profile.trade,
            years_experience=profile.years_experience,
            location=profile.location,
            dob=profile.dob,
            gender=profile.gender,
            preferred_language=profile.preferred_language,
            completion_percentage=pct,
            missing_items=missing,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
        )

    def get_my_profile(self, ctx: RequestContext) -> WorkerProfileRead:
        profile = self._get_or_create_profile(ctx.user)
        return self._build_profile_read(profile)

    def update_my_profile(
        self, ctx: RequestContext, payload: WorkerProfileUpdate
    ) -> WorkerProfileRead:
        profile = self._get_or_create_profile(ctx.user)
        old_state = _profile_snapshot(profile)

        updates = payload.model_dump(exclude_unset=True)
        for field, value in updates.items():
            setattr(profile, field, value)
        profile.updated_at = datetime.now(UTC)

        self.audit.log(
            actor_id=ctx.user.id,
            action="WORKER_PROFILE_UPDATED",
            entity="worker_profile",
            entity_id=profile.id,
            old=old_state,
            new=_profile_snapshot(profile),
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(profile)
        return self._build_profile_read(profile)

    def get_worker_profile_for_actor(
        self, ctx: RequestContext, worker_id: int
    ) -> WorkerProfileRead:
        profile = self.repo.get_profile_by_id(worker_id)
        if profile is None:
            raise NotFoundError("Worker profile not found")

        ensure_worker_access(
            self.db,
            actor=ctx.user,
            worker_user_id=profile.user_id,
            worker_id=profile.id,
        )

        if profile.user_id != ctx.user.id:
            self.audit.log(
                actor_id=ctx.user.id,
                action="WORKER_PROFILE_VIEWED",
                entity="worker_profile",
                entity_id=profile.id,
                ip=ctx.ip,
                device=ctx.device,
            )
            self.db.commit()

        return self._build_profile_read(profile)

    def list_my_experiences(self, ctx: RequestContext) -> list[WorkExperienceRead]:
        profile = self._get_or_create_profile(ctx.user)
        return [
            WorkExperienceRead.model_validate(exp)
            for exp in self.repo.list_experiences(profile.id)
        ]

    def create_my_experience(
        self, ctx: RequestContext, payload: WorkExperienceCreate
    ) -> WorkExperienceRead:
        profile = self._get_or_create_profile(ctx.user)
        exp = WorkExperience(
            worker_id=profile.id,
            trade=payload.trade,
            role_title=payload.role_title,
            employer_name=payload.employer_name,
            years_experience=payload.years_experience,
            daily_activities=payload.daily_activities,
            original_description=payload.original_description,
            status=payload.status,
        )
        self.repo.add_experience(exp)
        self.audit.log(
            actor_id=ctx.user.id,
            action="WORK_EXPERIENCE_CREATED",
            entity="work_experience",
            entity_id=exp.id,
            old=None,
            new=_experience_snapshot(exp),
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(exp)
        return WorkExperienceRead.model_validate(exp)

    def update_my_experience(
        self,
        ctx: RequestContext,
        exp_id: int,
        payload: WorkExperienceUpdate,
    ) -> WorkExperienceRead:
        profile = self._get_or_create_profile(ctx.user)
        exp = self.repo.get_experience(exp_id, profile.id)
        if exp is None:
            raise NotFoundError("Work experience entry not found")

        old_state = _experience_snapshot(exp)
        updates = payload.model_dump(exclude_unset=True)
        # original_description is intentionally preserved untouched across all updates.
        for field, value in updates.items():
            setattr(exp, field, value)
        exp.updated_at = datetime.now(UTC)

        self.audit.log(
            actor_id=ctx.user.id,
            action="WORK_EXPERIENCE_UPDATED",
            entity="work_experience",
            entity_id=exp.id,
            old=old_state,
            new=_experience_snapshot(exp),
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(exp)
        return WorkExperienceRead.model_validate(exp)

    def list_my_documents(self, ctx: RequestContext) -> list[WorkerDocumentRead]:
        profile = self._get_or_create_profile(ctx.user)
        return [
            WorkerDocumentRead.model_validate(doc)
            for doc in self.repo.list_documents(profile.id)
        ]

    def upload_my_document(
        self,
        ctx: RequestContext,
        *,
        doc_type: str,
        filename: str | None,
        declared_content_type: str | None,
        content: bytes,
    ) -> WorkerDocumentRead:
        normalized_type = doc_type.strip().upper()
        if normalized_type not in _ALLOWED_DOC_TYPES:
            raise BadRequestError(
                f"Invalid doc_type '{doc_type}'. Allowed: {sorted(_ALLOWED_DOC_TYPES)}"
            )
        if self.storage is None:
            raise RuntimeError("ObjectStorage is not configured")

        validated = validate_worker_document(
            filename=filename,
            declared_content_type=declared_content_type,
            content=content,
            max_size_bytes=settings.MAX_DOCUMENT_SIZE_BYTES,
        )

        profile = self._get_or_create_profile(ctx.user)
        storage_key = self.storage.upload_bytes(
            prefix=f"workers/{profile.id}/documents",
            extension=validated.extension,
            content=content,
            content_type=validated.mime_type,
        )

        doc = WorkerDocument(
            worker_id=profile.id,
            doc_type=normalized_type,
            original_filename=filename or "document",
            storage_key=storage_key,
            mime_type=validated.mime_type,
            size_bytes=validated.size_bytes,
            sha256=validated.sha256,
        )
        self.repo.add_document(doc)
        self.audit.log(
            actor_id=ctx.user.id,
            action="WORKER_DOCUMENT_UPLOADED",
            entity="worker_document",
            entity_id=doc.id,
            old=None,
            new={
                "doc_type": doc.doc_type,
                "storage_key": doc.storage_key,
                "mime_type": doc.mime_type,
                "size_bytes": doc.size_bytes,
                "sha256": doc.sha256,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(doc)
        return WorkerDocumentRead.model_validate(doc)

    def list_my_skills(self, ctx: RequestContext) -> list[WorkerSkillRead]:
        profile = self._get_or_create_profile(ctx.user)
        return [
            WorkerSkillRead.model_validate(skill)
            for skill in self.repo.list_skills(profile.id)
        ]

    def put_my_skills(
        self, ctx: RequestContext, items: list[WorkerSkillItem]
    ) -> list[WorkerSkillRead]:
        profile = self._get_or_create_profile(ctx.user)
        for item in items:
            self._upsert_skill(ctx, profile.id, item)

        self.db.commit()
        return [
            WorkerSkillRead.model_validate(skill)
            for skill in self.repo.list_skills(profile.id)
        ]

    def _upsert_skill(
        self, ctx: RequestContext, worker_id: int, item: WorkerSkillItem
    ) -> WorkerSkill:
        existing: WorkerSkill | None = None
        if item.id is not None:
            existing = self.repo.get_skill_by_id(item.id, worker_id)
            if existing is None:
                raise NotFoundError(f"Worker skill {item.id} not found")
        else:
            existing = self.repo.get_skill_by_name(worker_id, item.skill_name)

        if existing is None:
            skill = WorkerSkill(
                worker_id=worker_id,
                skill_name=item.skill_name.strip(),
                source=item.source,
                confidence=item.confidence,
                status=item.status,
            )
            self.repo.add_skill(skill)
            self.audit.log(
                actor_id=ctx.user.id,
                action="WORKER_SKILL_DECLARED",
                entity="worker_skill",
                entity_id=skill.id,
                old=None,
                new={
                    "skill_name": skill.skill_name,
                    "source": skill.source,
                    "confidence": skill.confidence,
                    "status": skill.status,
                },
                ip=ctx.ip,
                device=ctx.device,
            )
            return skill

        old_state = {
            "skill_name": existing.skill_name,
            "source": existing.source,
            "confidence": existing.confidence,
            "status": existing.status,
        }
        existing.skill_name = item.skill_name.strip()
        existing.source = item.source
        existing.confidence = item.confidence
        existing.status = item.status
        existing.updated_at = datetime.now(UTC)
        self.audit.log(
            actor_id=ctx.user.id,
            action="WORKER_SKILL_UPDATED",
            entity="worker_skill",
            entity_id=existing.id,
            old=old_state,
            new={
                "skill_name": existing.skill_name,
                "source": existing.source,
                "confidence": existing.confidence,
                "status": existing.status,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        return existing

    def get_my_consents(self, ctx: RequestContext) -> ConsentsOverview:
        history = [
            ConsentRead.model_validate(c)
            for c in self.repo.list_consents(ctx.user.id)
        ]
        current: dict[ConsentType, ConsentRead] = {}
        for item in history:
            current[item.consent_type] = item
        return ConsentsOverview(current=current, history=history)

    def record_consent(self, ctx: RequestContext, payload: ConsentCreate) -> ConsentRead:
        consent = Consent(
            user_id=ctx.user.id,
            consent_type=payload.consent_type,
            version=payload.version,
            granted=payload.granted,
            ip=ctx.ip,
            device=ctx.device,
        )
        self.repo.add_consent(consent)
        if not payload.granted and payload.consent_type in {"RESEARCH", "MEDIA"}:
            from app.modules.quality.consent_hooks import handle_worker_consent_revoked

            handle_worker_consent_revoked(
                self.db,
                worker_user_id=ctx.user.id,
                consent_type=payload.consent_type,
                actor_id=ctx.user.id,
                ip=ctx.ip,
                device=ctx.device,
            )
        self.audit.log(
            actor_id=ctx.user.id,
            action="CONSENT_GRANTED" if payload.granted else "CONSENT_REVOKED",
            entity="consent",
            entity_id=consent.id,
            old=None,
            new={
                "consent_type": consent.consent_type,
                "version": consent.version,
                "granted": consent.granted,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(consent)
        return ConsentRead.model_validate(consent)

    def export_my_data(self, ctx: RequestContext) -> WorkerDataExport:
        profile = self._get_or_create_profile(ctx.user)
        profile_read = self._build_profile_read(profile)
        experiences = [
            WorkExperienceRead.model_validate(e)
            for e in self.repo.list_experiences(profile.id)
        ]
        skills = [
            WorkerSkillRead.model_validate(s)
            for s in self.repo.list_skills(profile.id)
        ]
        documents = [
            WorkerDocumentRead.model_validate(d)
            for d in self.repo.list_documents(profile.id)
        ]
        consents = [
            ConsentRead.model_validate(c)
            for c in self.repo.list_consents(profile.user_id)
        ]
        deletion_requests = [
            DeletionRequestRead.model_validate(r)
            for r in self.repo.list_deletion_requests(profile.id)
        ]

        self.audit.log(
            actor_id=ctx.user.id,
            action="WORKER_DATA_EXPORTED",
            entity="worker_profile",
            entity_id=profile.id,
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return WorkerDataExport(
            exported_at=datetime.now(UTC),
            profile=profile_read,
            experiences=experiences,
            skills=skills,
            documents=documents,
            consents=consents,
            deletion_requests=deletion_requests,
        )

    def request_deletion(
        self, ctx: RequestContext, reason: str | None = None
    ) -> DeletionRequestRead:
        profile = self._get_or_create_profile(ctx.user)
        req = DataDeletionRequest(
            worker_id=profile.id,
            user_id=ctx.user.id,
            reason=reason,
            status="PENDING",
        )
        self.repo.add_deletion_request(req)
        self.audit.log(
            actor_id=ctx.user.id,
            action="WORKER_DELETION_REQUESTED",
            entity="data_deletion_request",
            entity_id=req.id,
            old=None,
            new={"worker_id": profile.id, "status": req.status, "reason": reason},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(req)
        return DeletionRequestRead.model_validate(req)
