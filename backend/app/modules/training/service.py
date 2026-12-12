from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.ai.recommendation import (
    NON_CERTIFYING_DISCLAIMER,
    GapResultForTraining,
    MappingSnapshot,
    ModuleSnapshot,
    ProviderSnapshot,
    RecommendationInput,
    WorkerContextSnapshot,
    detect_prerequisite_cycles,
    recommend_training,
)
from app.core.config import settings
from app.core.exceptions import AppError, ConflictError, ForbiddenError, NotFoundError
from app.core.rbac import ensure_worker_access
from app.modules.assessments.models import AssessmentAssignment
from app.modules.assessors.repository import AssessorRepository
from app.modules.audit.service import AuditService
from app.modules.governance.ai_logging import track_ai_call
from app.modules.qualifications.models import Qualification, QualificationVersion
from app.modules.skillgap.models import SkillGapResult, SkillGapRun
from app.modules.training.models import (
    CompetencyTrainingMap,
    TrainingEnrolment,
    TrainingModule,
    TrainingPlan,
    TrainingProvider,
    TrainingRecommendation,
)
from app.modules.training.schemas import (
    ApproveTrainingPlanRequest,
    AssessmentTrainingPlanResponse,
    CompetencyMappingCreate,
    CompetencyMappingRead,
    CompetencyMappingUpdate,
    CoverageCriterionRow,
    DecideRecommendationRequest,
    QualificationProgrammeHoursRead,
    QualificationProgrammeHoursUpdate,
    RecommendationDecision,
    SuggestAlternativeRequest,
    TrainingCoverageReport,
    TrainingMode,
    TrainingModuleCreate,
    TrainingModuleRead,
    TrainingModuleUpdate,
    TrainingPlanMetaRead,
    TrainingPlanRead,
    TrainingPlanStatus,
    TrainingProviderCreate,
    TrainingProviderRead,
    TrainingProviderUpdate,
    TrainingRecommendationRead,
    WorkerApprovedModuleRead,
    WorkerTrainingPlanRead,
    WorkerUncoveredSkillRead,
)
from app.modules.workers.models import WorkerProfile
from app.modules.workers.service import RequestContext

_IST_TZ = ZoneInfo("Asia/Kolkata")

_WORKER_REASON_FIXED_TEXT: dict[str, str] = {
    "COVERS_CRITICAL_ITEM": "Suggested training to help you show a required skill.",
    "COVERS_IDENTIFIED_GAP": "Suggested training to help you show this skill.",
    "COVERS_PARTIAL_GAP": "Suggested training to help strengthen this skill.",
    "PREREQUISITE_FIRST": "Foundation training recommended before a related module.",
    "LANGUAGE_MATCH": "Suggested training available in your preferred language.",
    "LOCATION_MATCH": "Suggested training to help you show this skill.",
    "ASSESSOR_SUGGESTED": "Suggested training to help you show this skill.",
    "ASSESSOR_SUGGESTED_UNMAPPED": "Suggested training to help you show this skill.",
}


def _today_ist() -> Any:
    return datetime.now(_IST_TZ).date()


def _is_production() -> bool:
    return settings.ENVIRONMENT.strip().lower() == "production"


def _worker_reason_for(reasons: list[dict[str, Any]]) -> str:
    codes = [str(r.get("code", "")) for r in reasons]
    for priority in (
        "PREREQUISITE_FIRST",
        "COVERS_CRITICAL_ITEM",
        "COVERS_IDENTIFIED_GAP",
        "COVERS_PARTIAL_GAP",
        "ASSESSOR_SUGGESTED",
        "ASSESSOR_SUGGESTED_UNMAPPED",
    ):
        if priority in codes:
            return _WORKER_REASON_FIXED_TEXT[priority]
    return "Suggested training to help you show this skill."


class TrainingService:
    """Admin catalogue management, assessor training plans, and worker projection (P19)."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.assessor_repo = AssessorRepository(db)
        self.audit = AuditService(db)

    # ------------------------------------------------------------------
    # Admin: Providers
    # ------------------------------------------------------------------

    def list_providers(
        self,
        *,
        q: str | None = None,
        active: bool | None = None,
        is_illustrative: bool | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[TrainingProviderRead], int]:
        stmt = select(TrainingProvider)
        if q and q.strip():
            like = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    TrainingProvider.name.ilike(like),
                    TrainingProvider.location.ilike(like),
                    TrainingProvider.region.ilike(like),
                )
            )
        if active is not None:
            stmt = stmt.where(TrainingProvider.active.is_(active))
        if is_illustrative is not None:
            stmt = stmt.where(TrainingProvider.is_illustrative.is_(is_illustrative))

        total = int(
            self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        )
        rows = self.db.scalars(
            stmt.order_by(TrainingProvider.name.asc(), TrainingProvider.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return [self._to_provider_read(r) for r in rows], total

    def create_provider(
        self, ctx: RequestContext, payload: TrainingProviderCreate
    ) -> TrainingProviderRead:
        now = datetime.now(UTC)
        prov = TrainingProvider(
            name=payload.name.strip(),
            contact_email=payload.contact_email.strip() if payload.contact_email else None,
            location=payload.location.strip(),
            region=payload.region.strip(),
            website=payload.website.strip() if payload.website else None,
            active=payload.active,
            is_illustrative=payload.is_illustrative,
            created_at=now,
            updated_at=now,
        )
        self.db.add(prov)
        self.db.flush()
        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_PROVIDER_CREATED",
            entity="training_provider",
            entity_id=prov.id,
            new={"name": prov.name, "active": prov.active, "is_illustrative": prov.is_illustrative},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(prov)
        return self._to_provider_read(prov)

    def update_provider(
        self, ctx: RequestContext, provider_id: int, payload: TrainingProviderUpdate
    ) -> TrainingProviderRead:
        prov = self.db.get(TrainingProvider, provider_id)
        if prov is None:
            raise NotFoundError("Training provider not found.")
        old_snap = {"name": prov.name, "location": prov.location, "active": prov.active}

        data = payload.model_dump(exclude_unset=True)
        for field in ("name", "location", "region"):
            if field in data and data[field] is not None:
                setattr(prov, field, str(data[field]).strip())
        for opt_field in ("contact_email", "website"):
            if opt_field in data:
                val = data[opt_field]
                setattr(prov, opt_field, str(val).strip() if val else None)
        if "active" in data and data["active"] is not None:
            prov.active = bool(data["active"])
        if "is_illustrative" in data and data["is_illustrative"] is not None:
            prov.is_illustrative = bool(data["is_illustrative"])
        prov.updated_at = datetime.now(UTC)

        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_PROVIDER_UPDATED",
            entity="training_provider",
            entity_id=prov.id,
            old=old_snap,
            new={"name": prov.name, "location": prov.location, "active": prov.active},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(prov)
        return self._to_provider_read(prov)

    def _to_provider_read(self, prov: TrainingProvider) -> TrainingProviderRead:
        return TrainingProviderRead(
            id=prov.id,
            name=prov.name,
            contact_email=prov.contact_email,
            location=prov.location,
            region=prov.region,
            website=prov.website,
            active=prov.active,
            is_illustrative=prov.is_illustrative,
            created_at=prov.created_at,
            updated_at=prov.updated_at,
        )

    # ------------------------------------------------------------------
    # Admin: Modules (revision rule: in-place if unreferenced, else rev+1)
    # ------------------------------------------------------------------

    def list_modules(
        self,
        *,
        q: str | None = None,
        mode: str | None = None,
        active: bool | None = None,
        is_illustrative: bool | None = None,
        latest_only: bool = True,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[TrainingModuleRead], int]:
        stmt = select(TrainingModule).options(selectinload(TrainingModule.provider))
        if latest_only:
            stmt = stmt.where(TrainingModule.is_latest.is_(True))
        if q and q.strip():
            like = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(TrainingModule.code.ilike(like), TrainingModule.title.ilike(like))
            )
        if mode:
            stmt = stmt.where(TrainingModule.mode == mode)
        if active is not None:
            stmt = stmt.where(TrainingModule.active.is_(active))
        if is_illustrative is not None:
            stmt = stmt.where(TrainingModule.is_illustrative.is_(is_illustrative))

        total = int(
            self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        )
        rows = self.db.scalars(
            stmt.order_by(TrainingModule.code.asc(), TrainingModule.revision.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()

        mod_ids = [r.id for r in rows]
        referenced_ids: set[int] = set()
        if mod_ids:
            ref_rows = self.db.scalars(
                select(TrainingRecommendation.module_id)
                .where(TrainingRecommendation.module_id.in_(mod_ids))
                .distinct()
            ).all()
            referenced_ids = {int(x) for x in ref_rows}

        return [
            self._to_module_read(r, referenced=(r.id in referenced_ids)) for r in rows
        ], total

    def create_module(
        self, ctx: RequestContext, payload: TrainingModuleCreate
    ) -> TrainingModuleRead:
        clean_code = payload.code.strip()
        existing = self.db.scalar(
            select(TrainingModule.id).where(TrainingModule.code == clean_code).limit(1)
        )
        if existing is not None:
            raise ConflictError(f"Training module with code '{clean_code}' already exists.")

        prov = self.db.get(TrainingProvider, payload.provider_id)
        if prov is None:
            raise NotFoundError("Training provider not found.")

        now = datetime.now(UTC)
        mod = TrainingModule(
            code=clean_code,
            revision=1,
            is_latest=True,
            title=payload.title.strip(),
            description=payload.description.strip(),
            duration_hours=payload.duration_hours,
            mode=payload.mode,
            languages=[lang.strip() for lang in payload.languages if lang.strip()],
            provider_id=prov.id,
            location=payload.location.strip(),
            prerequisites_text=(
                payload.prerequisites_text.strip() if payload.prerequisites_text else None
            ),
            prerequisite_module_codes=[
                c.strip() for c in payload.prerequisite_module_codes if c.strip()
            ],
            seats_available=payload.seats_available,
            next_start_date=payload.next_start_date,
            availability_note=payload.availability_note.strip()
            if payload.availability_note
            else None,
            resource_url=payload.resource_url.strip() if payload.resource_url else None,
            active=payload.active,
            is_illustrative=payload.is_illustrative,
            created_at=now,
            updated_at=now,
        )
        self.db.add(mod)
        self.db.flush()
        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_MODULE_CREATED",
            entity="training_module",
            entity_id=mod.id,
            new={"code": mod.code, "revision": mod.revision, "active": mod.active},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        loaded = self.db.scalar(
            select(TrainingModule)
            .where(TrainingModule.id == mod.id)
            .options(selectinload(TrainingModule.provider))
        )
        assert loaded is not None
        return self._to_module_read(loaded, referenced=False)

    def update_module(
        self, ctx: RequestContext, module_id: int, payload: TrainingModuleUpdate
    ) -> TrainingModuleRead:
        current = self.db.scalar(
            select(TrainingModule)
            .where(TrainingModule.id == module_id)
            .execution_options(populate_existing=True)
            .options(selectinload(TrainingModule.provider))
            .with_for_update()
        )
        if current is None:
            raise NotFoundError("Training module not found.")
        if not current.is_latest:
            raise ConflictError(
                "Only the latest revision of a training module can be edited."
            )

        data = payload.model_dump(exclude_unset=True)
        if "provider_id" in data and data["provider_id"] is not None:
            prov = self.db.get(TrainingProvider, int(data["provider_id"]))
            if prov is None:
                raise NotFoundError("Training provider not found.")

        old_snap = {
            "revision": current.revision,
            "title": current.title,
            "duration_hours": str(current.duration_hours),
            "active": current.active,
        }

        referenced = (
            self.db.scalar(
                select(TrainingRecommendation.id)
                .where(TrainingRecommendation.module_id == current.id)
                .limit(1)
            )
            is not None
        )

        def _resolved(field: str, default: Any) -> Any:
            if field not in data:
                return default
            val = data[field]
            if isinstance(val, str):
                stripped = val.strip()
                return stripped or None if field in {
                    "prerequisites_text",
                    "availability_note",
                    "resource_url",
                } else stripped
            if field == "languages" and val is not None:
                return [str(x).strip() for x in val if str(x).strip()]
            if field == "prerequisite_module_codes" and val is not None:
                return [str(x).strip() for x in val if str(x).strip()]
            return val

        now = datetime.now(UTC)
        if not referenced:
            for fld in (
                "title",
                "description",
                "duration_hours",
                "mode",
                "languages",
                "provider_id",
                "location",
                "prerequisites_text",
                "prerequisite_module_codes",
                "seats_available",
                "next_start_date",
                "availability_note",
                "resource_url",
                "active",
                "is_illustrative",
            ):
                if fld in data:
                    setattr(current, fld, _resolved(fld, getattr(current, fld)))
            current.updated_at = now
            self.db.flush()
            target_id = current.id
        else:
            # Rule 1: Flip is_latest=False on old revision and insert rev+1; never rewrite maps.
            current.is_latest = False
            self.db.flush()
            next_mod = TrainingModule(
                code=current.code,
                revision=current.revision + 1,
                is_latest=True,
                title=_resolved("title", current.title),
                description=_resolved("description", current.description),
                duration_hours=_resolved("duration_hours", current.duration_hours),
                mode=_resolved("mode", current.mode),
                languages=_resolved("languages", list(current.languages or [])),
                provider_id=_resolved("provider_id", current.provider_id),
                location=_resolved("location", current.location),
                prerequisites_text=_resolved("prerequisites_text", current.prerequisites_text),
                prerequisite_module_codes=_resolved(
                    "prerequisite_module_codes", list(current.prerequisite_module_codes or [])
                ),
                seats_available=_resolved("seats_available", current.seats_available),
                next_start_date=_resolved("next_start_date", current.next_start_date),
                availability_note=_resolved("availability_note", current.availability_note),
                resource_url=_resolved("resource_url", current.resource_url),
                active=_resolved("active", current.active),
                is_illustrative=_resolved("is_illustrative", current.is_illustrative),
                created_at=now,
                updated_at=now,
            )
            self.db.add(next_mod)
            self.db.flush()
            target_id = next_mod.id

        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_MODULE_UPDATED",
            entity="training_module",
            entity_id=target_id,
            old=old_snap,
            new={
                "revision": (current.revision if not referenced else current.revision + 1),
                "title": (
                    current.title
                    if not referenced
                    else _resolved("title", current.title)
                ),
                "duration_hours": str(
                    current.duration_hours
                    if not referenced
                    else _resolved("duration_hours", current.duration_hours)
                ),
                "active": bool(
                    current.active
                    if not referenced
                    else _resolved("active", current.active)
                ),
                "new_revision_created": referenced,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        loaded = self.db.scalar(
            select(TrainingModule)
            .where(TrainingModule.id == target_id)
            .execution_options(populate_existing=True)
            .options(selectinload(TrainingModule.provider))
        )
        assert loaded is not None
        return self._to_module_read(loaded, referenced=False)

    def _to_module_read(self, mod: TrainingModule, *, referenced: bool) -> TrainingModuleRead:
        return TrainingModuleRead(
            id=mod.id,
            code=mod.code,
            revision=mod.revision,
            is_latest=mod.is_latest,
            title=mod.title,
            description=mod.description,
            duration_hours=mod.duration_hours,
            mode=cast(TrainingMode, mod.mode),
            languages=list(mod.languages or []),
            provider_id=mod.provider_id,
            provider_name=mod.provider.name if mod.provider else "",
            provider_location=mod.provider.location if mod.provider else "",
            provider_active=mod.provider.active if mod.provider else False,
            location=mod.location,
            prerequisites_text=mod.prerequisites_text,
            prerequisite_module_codes=list(mod.prerequisite_module_codes or []),
            seats_available=mod.seats_available,
            next_start_date=mod.next_start_date,
            availability_note=mod.availability_note,
            resource_url=mod.resource_url,
            active=mod.active,
            is_illustrative=mod.is_illustrative,
            referenced_by_plan=referenced,
            created_at=mod.created_at,
            updated_at=mod.updated_at,
        )

    # ------------------------------------------------------------------
    # Admin: Mappings, Programme Hours, Coverage & Needs Attention
    # ------------------------------------------------------------------

    def _active_qualification_code_index(self) -> dict[str, dict[str, set[str]]]:
        versions = self.db.scalars(
            select(QualificationVersion)
            .where(QualificationVersion.is_active.is_(True))
            .options(
                selectinload(QualificationVersion.qualification),
                selectinload(QualificationVersion.nos_items).selectinload(
                    QualificationVersion.nos_items.property.mapper.class_.criteria
                ),
            )
        ).all()
        index: dict[str, dict[str, set[str]]] = {}
        for ver in versions:
            nos_map: dict[str, set[str]] = {}
            for nos in ver.nos_items:
                nos_map[nos.nos_code] = {c.criterion_code for c in nos.criteria}
            index[ver.qualification.code] = nos_map
        return index

    def _evaluate_mapping_attention(
        self,
        mp: CompetencyTrainingMap,
        active_quals: dict[str, dict[str, set[str]]],
        latest_mod_codes: set[str],
    ) -> tuple[bool, str | None]:
        if mp.module_code not in latest_mod_codes:
            return True, f"Module code '{mp.module_code}' was not found."
        nos_map = active_quals.get(mp.qualification_code)
        if nos_map is None:
            return (
                True,
                f"Qualification '{mp.qualification_code}' has no active version.",
            )
        crit_set = nos_map.get(mp.nos_code)
        if crit_set is None:
            return (
                True,
                f"NOS code '{mp.nos_code}' does not exist in active version of "
                f"'{mp.qualification_code}'.",
            )
        if mp.criterion_code is not None and mp.criterion_code not in crit_set:
            return (
                True,
                f"Criterion code '{mp.criterion_code}' does not exist under '{mp.nos_code}' "
                f"in active version of '{mp.qualification_code}'.",
            )
        return False, None

    def list_mappings(
        self,
        *,
        qualification_code: str | None = None,
        module_code: str | None = None,
        active: bool | None = None,
        needs_attention_only: bool = False,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[CompetencyMappingRead], int]:
        stmt = select(CompetencyTrainingMap)
        if qualification_code and qualification_code.strip():
            stmt = stmt.where(
                CompetencyTrainingMap.qualification_code == qualification_code.strip()
            )
        if module_code and module_code.strip():
            stmt = stmt.where(CompetencyTrainingMap.module_code == module_code.strip())
        if active is not None:
            stmt = stmt.where(CompetencyTrainingMap.active.is_(active))

        all_rows = self.db.scalars(
            stmt.order_by(
                CompetencyTrainingMap.qualification_code.asc(),
                CompetencyTrainingMap.nos_code.asc(),
                CompetencyTrainingMap.id.asc(),
            )
        ).all()

        latest_mods = self.db.scalars(
            select(TrainingModule).where(TrainingModule.is_latest.is_(True))
        ).all()
        mod_titles = {m.code: m.title for m in latest_mods}
        active_quals = self._active_qualification_code_index()

        projected: list[CompetencyMappingRead] = []
        for mp in all_rows:
            needs_attn, attn_reason = self._evaluate_mapping_attention(
                mp, active_quals, set(mod_titles.keys())
            )
            if needs_attention_only and not needs_attn:
                continue
            projected.append(
                CompetencyMappingRead(
                    id=mp.id,
                    module_code=mp.module_code,
                    module_title=mod_titles.get(mp.module_code),
                    qualification_code=mp.qualification_code,
                    nos_code=mp.nos_code,
                    criterion_code=mp.criterion_code,
                    relevance_weight=mp.relevance_weight,
                    note=mp.note,
                    active=mp.active,
                    needs_attention=needs_attn,
                    attention_reason=attn_reason,
                    created_at=mp.created_at,
                    updated_at=mp.updated_at,
                )
            )

        total = len(projected)
        start = (page - 1) * page_size
        return projected[start : start + page_size], total

    def create_mapping(
        self, ctx: RequestContext, payload: CompetencyMappingCreate
    ) -> CompetencyMappingRead:
        clean_mod = payload.module_code.strip()
        mod = self.db.scalar(
            select(TrainingModule).where(
                TrainingModule.code == clean_mod,
                TrainingModule.is_latest.is_(True),
            )
        )
        if mod is None:
            raise NotFoundError(f"Training module '{clean_mod}' not found.")

        clean_qual = payload.qualification_code.strip()
        clean_nos = payload.nos_code.strip()
        clean_crit = payload.criterion_code.strip() if payload.criterion_code else None

        dup = self.db.scalar(
            select(CompetencyTrainingMap.id).where(
                CompetencyTrainingMap.module_code == clean_mod,
                CompetencyTrainingMap.qualification_code == clean_qual,
                CompetencyTrainingMap.nos_code == clean_nos,
                CompetencyTrainingMap.criterion_code == clean_crit,
            )
        )
        if dup is not None:
            raise ConflictError("A mapping already exists for this module and target.")

        now = datetime.now(UTC)
        mp = CompetencyTrainingMap(
            module_code=clean_mod,
            qualification_code=clean_qual,
            nos_code=clean_nos,
            criterion_code=clean_crit,
            relevance_weight=payload.relevance_weight,
            note=payload.note.strip() if payload.note else None,
            active=payload.active,
            created_at=now,
            updated_at=now,
        )
        self.db.add(mp)
        self.db.flush()
        self.audit.log(
            actor_id=ctx.user.id,
            action="COMPETENCY_TRAINING_MAP_CREATED",
            entity="competency_training_map",
            entity_id=mp.id,
            new={
                "module_code": mp.module_code,
                "qualification_code": mp.qualification_code,
                "nos_code": mp.nos_code,
                "criterion_code": mp.criterion_code,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(mp)

        active_quals = self._active_qualification_code_index()
        needs_attn, attn_reason = self._evaluate_mapping_attention(
            mp, active_quals, {clean_mod}
        )
        return CompetencyMappingRead(
            id=mp.id,
            module_code=mp.module_code,
            module_title=mod.title,
            qualification_code=mp.qualification_code,
            nos_code=mp.nos_code,
            criterion_code=mp.criterion_code,
            relevance_weight=mp.relevance_weight,
            note=mp.note,
            active=mp.active,
            needs_attention=needs_attn,
            attention_reason=attn_reason,
            created_at=mp.created_at,
            updated_at=mp.updated_at,
        )

    def update_mapping(
        self, ctx: RequestContext, mapping_id: int, payload: CompetencyMappingUpdate
    ) -> CompetencyMappingRead:
        mp = self.db.get(CompetencyTrainingMap, mapping_id)
        if mp is None:
            raise NotFoundError("Competency training mapping not found.")
        old_snap = {
            "relevance_weight": mp.relevance_weight,
            "active": mp.active,
            "note": mp.note,
        }
        data = payload.model_dump(exclude_unset=True)
        if "relevance_weight" in data and data["relevance_weight"] is not None:
            mp.relevance_weight = int(data["relevance_weight"])
        if "note" in data:
            mp.note = str(data["note"]).strip() if data["note"] else None
        if "active" in data and data["active"] is not None:
            mp.active = bool(data["active"])
        mp.updated_at = datetime.now(UTC)

        self.audit.log(
            actor_id=ctx.user.id,
            action="COMPETENCY_TRAINING_MAP_UPDATED",
            entity="competency_training_map",
            entity_id=mp.id,
            old=old_snap,
            new={"relevance_weight": mp.relevance_weight, "active": mp.active, "note": mp.note},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(mp)

        mod = self.db.scalar(
            select(TrainingModule).where(
                TrainingModule.code == mp.module_code,
                TrainingModule.is_latest.is_(True),
            )
        )
        active_quals = self._active_qualification_code_index()
        needs_attn, attn_reason = self._evaluate_mapping_attention(
            mp, active_quals, {mp.module_code} if mod else set()
        )
        return CompetencyMappingRead(
            id=mp.id,
            module_code=mp.module_code,
            module_title=mod.title if mod else None,
            qualification_code=mp.qualification_code,
            nos_code=mp.nos_code,
            criterion_code=mp.criterion_code,
            relevance_weight=mp.relevance_weight,
            note=mp.note,
            active=mp.active,
            needs_attention=needs_attn,
            attention_reason=attn_reason,
            created_at=mp.created_at,
            updated_at=mp.updated_at,
        )

    def update_programme_hours(
        self,
        ctx: RequestContext,
        qualification_id: int,
        payload: QualificationProgrammeHoursUpdate,
    ) -> QualificationProgrammeHoursRead:
        qual = self.db.get(Qualification, qualification_id)
        if qual is None:
            raise NotFoundError("Qualification not found.")
        old_val = str(qual.full_programme_hours) if qual.full_programme_hours is not None else None
        qual.full_programme_hours = payload.full_programme_hours
        qual.updated_at = datetime.now(UTC)
        new_val = str(qual.full_programme_hours) if qual.full_programme_hours is not None else None
        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALIFICATION_PROGRAMME_HOURS_UPDATED",
            entity="qualification",
            entity_id=qual.id,
            old={"full_programme_hours": old_val},
            new={"full_programme_hours": new_val},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(qual)
        return QualificationProgrammeHoursRead(
            qualification_id=qual.id,
            code=qual.code,
            title=qual.title,
            full_programme_hours=qual.full_programme_hours,
        )

    def get_coverage_report(
        self, *, qualification_code: str | None = None
    ) -> TrainingCoverageReport:
        stmt = (
            select(QualificationVersion)
            .where(QualificationVersion.is_active.is_(True))
            .options(
                selectinload(QualificationVersion.qualification),
                selectinload(QualificationVersion.nos_items).selectinload(
                    QualificationVersion.nos_items.property.mapper.class_.criteria
                ),
            )
            .order_by(QualificationVersion.id.asc())
        )
        versions = self.db.scalars(stmt).all()
        if qualification_code and qualification_code.strip():
            versions = [
                v for v in versions if v.qualification.code == qualification_code.strip()
            ]

        is_prod = _is_production()
        mods = self.db.scalars(
            select(TrainingModule)
            .where(TrainingModule.is_latest.is_(True))
            .options(selectinload(TrainingModule.provider))
        ).all()
        mod_snaps: dict[str, ModuleSnapshot] = {}
        active_mods: dict[str, TrainingModule] = {}
        for m in mods:
            mod_snaps[m.code] = self._to_module_snapshot(m)
            if (
                m.active
                and m.provider is not None
                and m.provider.active
                and not (is_prod and (m.is_illustrative or m.provider.is_illustrative))
            ):
                active_mods[m.code] = m

        _, cycle_warnings = detect_prerequisite_cycles(mod_snaps)

        maps = self.db.scalars(
            select(CompetencyTrainingMap).where(CompetencyTrainingMap.active.is_(True))
        ).all()

        rows: list[CoverageCriterionRow] = []
        uncovered_count = 0
        for ver in versions:
            q_code = ver.qualification.code
            q_title = ver.qualification.title
            for nos in ver.nos_items:
                for crit in nos.criteria:
                    matched_mods: dict[str, dict[str, Any]] = {}
                    for mp in maps:
                        if mp.qualification_code != q_code or mp.nos_code != nos.nos_code:
                            continue
                        if (
                            mp.criterion_code is not None
                            and mp.criterion_code != crit.criterion_code
                        ):
                            continue
                        m_obj = active_mods.get(mp.module_code)
                        if m_obj is None:
                            continue
                        prev = matched_mods.get(m_obj.code)
                        if prev is None or mp.relevance_weight > prev["relevance_weight"]:
                            matched_mods[m_obj.code] = {
                                "module_code": m_obj.code,
                                "title": m_obj.title,
                                "duration_hours": str(m_obj.duration_hours),
                                "mode": m_obj.mode,
                                "relevance_weight": mp.relevance_weight,
                            }
                    mod_list = sorted(
                        matched_mods.values(),
                        key=lambda x: (-x["relevance_weight"], x["module_code"]),
                    )
                    is_uncov = len(mod_list) == 0
                    if is_uncov:
                        uncovered_count += 1
                    rows.append(
                        CoverageCriterionRow(
                            qualification_code=q_code,
                            qualification_title=q_title,
                            version=ver.version,
                            nos_code=nos.nos_code,
                            nos_title=nos.title,
                            criterion_code=crit.criterion_code,
                            criterion_description=crit.description,
                            mapped_modules=mod_list,
                            uncovered=is_uncov,
                        )
                    )

        return TrainingCoverageReport(
            items=rows,
            uncovered_count=uncovered_count,
            data_quality_warnings=list(cycle_warnings),
        )

    # ------------------------------------------------------------------
    # Assessor & Admin RBAC helpers
    # ------------------------------------------------------------------

    def _require_assigned_assessor_write(
        self, ctx: RequestContext, assignment: AssessmentAssignment
    ) -> None:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can perform this action.")
        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
            raise ForbiddenError("You are not the assigned assessor for this assessment.")
        ensure_worker_access(
            self.db,
            actor=ctx.user,
            worker_user_id=assignment.worker.user_id,
            worker_id=assignment.worker_id,
        )

    def _require_assessor_or_admin_read(
        self, ctx: RequestContext, assignment: AssessmentAssignment
    ) -> None:
        if ctx.user.role == "ADMIN":
            return
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Workers cannot view internal training plans.")
        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
            raise ForbiddenError("You are not the assigned assessor for this assessment.")
        ensure_worker_access(
            self.db,
            actor=ctx.user,
            worker_user_id=assignment.worker.user_id,
            worker_id=assignment.worker_id,
        )

    def _to_module_snapshot(self, m: TrainingModule) -> ModuleSnapshot:
        return ModuleSnapshot(
            module_id=m.id,
            revision=m.revision,
            code=m.code,
            title=m.title,
            description=m.description,
            duration_hours=Decimal(str(m.duration_hours)),
            mode=m.mode,
            languages=tuple(str(x) for x in (m.languages or [])),
            provider_id=m.provider_id,
            location=m.location,
            prerequisites_text=m.prerequisites_text,
            prerequisite_module_codes=tuple(
                str(x) for x in (m.prerequisite_module_codes or [])
            ),
            seats_available=m.seats_available,
            next_start_date=m.next_start_date,
            availability_note=m.availability_note,
            resource_url=m.resource_url,
            active=m.active,
            is_illustrative=m.is_illustrative,
        )

    def _load_plan_full(self, plan_id: int) -> TrainingPlan | None:
        return self.db.scalar(
            select(TrainingPlan)
            .where(TrainingPlan.id == plan_id)
            .execution_options(populate_existing=True)
            .options(
                selectinload(TrainingPlan.assignment).selectinload(AssessmentAssignment.worker),
                selectinload(TrainingPlan.assignment).selectinload(
                    AssessmentAssignment.qualification
                ),
                selectinload(TrainingPlan.recommendations)
                .selectinload(TrainingRecommendation.module)
                .selectinload(TrainingModule.provider),
            )
        )

    def _to_rec_read(self, rec: TrainingRecommendation) -> TrainingRecommendationRead:
        mod = rec.module
        prov = mod.provider
        return TrainingRecommendationRead(
            id=rec.id,
            plan_id=rec.plan_id,
            module_id=rec.module_id,
            module_revision=rec.module_revision,
            module_code=mod.code,
            module_title=mod.title,
            module_description=mod.description,
            duration_hours=mod.duration_hours,
            mode=cast(TrainingMode, mod.mode),
            languages=list(mod.languages or []),
            provider_id=prov.id,
            provider_name=prov.name,
            provider_city=prov.location,
            provider_contact_email=prov.contact_email,
            prerequisites_text=mod.prerequisites_text,
            prerequisite_module_codes=list(mod.prerequisite_module_codes or []),
            availability_note=mod.availability_note,
            seats_available=mod.seats_available,
            next_start_date=mod.next_start_date,
            resource_url=mod.resource_url,
            covers=list(rec.covers or []),
            rank=rec.rank,
            reasons=list(rec.reasons or []),
            decision=cast(RecommendationDecision, rec.decision),
            decision_reason=rec.decision_reason,
            decided_by=rec.decided_by,
            decided_at=rec.decided_at,
            alternative_of=rec.alternative_of,
            is_alternative=rec.is_alternative,
            is_assessor_suggested=rec.is_assessor_suggested,
            is_unmapped_suggestion=rec.is_unmapped_suggestion,
            prerequisite_of_module_codes=list(rec.prerequisite_of_module_codes or []),
        )

    def _to_plan_read(self, plan: TrainingPlan) -> TrainingPlanRead:
        ordered_recs = sorted(plan.recommendations, key=lambda r: (r.rank, r.id))
        return TrainingPlanRead(
            id=plan.id,
            assignment_id=plan.assignment_id,
            assignment_status=plan.assignment.status,
            worker_id=plan.worker_id,
            skill_gap_run_id=plan.skill_gap_run_id,
            qualification_code=plan.assignment.qualification.code,
            qualification_title=plan.assignment.qualification.title,
            plan_number=plan.plan_number,
            status=cast(TrainingPlanStatus, plan.status),
            generated_by=plan.generated_by,
            generated_at=plan.generated_at,
            generated_on_ist=plan.generated_on_ist,
            reviewed_by=plan.reviewed_by,
            reviewed_at=plan.reviewed_at,
            approval_comment=plan.approval_comment,
            engine_version=plan.engine_version,
            input_fingerprint=plan.input_fingerprint,
            summary=dict(plan.summary or {}),
            recommendations=[self._to_rec_read(r) for r in ordered_recs],
            disclaimer=NON_CERTIFYING_DISCLAIMER,
        )

    def _to_plan_meta(self, plan: TrainingPlan) -> TrainingPlanMetaRead:
        return TrainingPlanMetaRead(
            id=plan.id,
            assignment_id=plan.assignment_id,
            plan_number=plan.plan_number,
            status=cast(TrainingPlanStatus, plan.status),
            skill_gap_run_id=plan.skill_gap_run_id,
            generated_at=plan.generated_at,
            generated_on_ist=plan.generated_on_ist,
            reviewed_at=plan.reviewed_at,
        )

    # ------------------------------------------------------------------
    # Assessor Workflow: Generate, Decide, Suggest Alternative, Approve
    # ------------------------------------------------------------------

    def generate_plan(self, ctx: RequestContext, assignment_id: int) -> TrainingPlanRead:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can generate training plans.")

        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == assignment_id)
            .execution_options(populate_existing=True)
            .options(
                selectinload(AssessmentAssignment.worker),
                selectinload(AssessmentAssignment.qualification),
            )
            .with_for_update()
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_write(ctx, assignment)

        # Require GAP_ANALYSIS_DONE + APPROVED skill-gap run.
        if assignment.status != "GAP_ANALYSIS_DONE":
            raise ConflictError(
                "Training plan can only be generated once assignment is GAP_ANALYSIS_DONE "
                f"(current status: {assignment.status})."
            )
        approved_gap_run = self.db.scalar(
            select(SkillGapRun)
            .where(
                SkillGapRun.assignment_id == assignment.id,
                SkillGapRun.status == "APPROVED",
            )
            .options(
                selectinload(SkillGapRun.results).selectinload(SkillGapResult.criterion),
                selectinload(SkillGapRun.results).selectinload(SkillGapResult.nos),
            )
        )
        if approved_gap_run is None:
            raise ConflictError(
                "An APPROVED skill-gap run is required before generating training recommendations."
            )

        existing_approved_plan = self.db.scalar(
            select(TrainingPlan.id).where(
                TrainingPlan.assignment_id == assignment.id,
                TrainingPlan.status == "APPROVED",
            )
        )
        if existing_approved_plan is not None:
            raise ConflictError(
                "An APPROVED training plan already exists for this assignment and cannot "
                "be overwritten."
            )

        worker_profile = self.db.get(WorkerProfile, assignment.worker_id)
        if worker_profile is None:
            raise NotFoundError("Worker profile not found.")

        providers = {
            p.id: ProviderSnapshot(
                provider_id=p.id,
                name=p.name,
                location=p.location,
                region=p.region,
                active=p.active,
                is_illustrative=p.is_illustrative,
            )
            for p in self.db.scalars(
                select(TrainingProvider).execution_options(populate_existing=True)
            ).all()
        }
        latest_mods = self.db.scalars(
            select(TrainingModule)
            .where(TrainingModule.is_latest.is_(True))
            .execution_options(populate_existing=True)
        ).all()
        mod_snaps = tuple(self._to_module_snapshot(m) for m in latest_mods)
        maps = tuple(
            MappingSnapshot(
                mapping_id=mp.id,
                module_code=mp.module_code,
                qualification_code=mp.qualification_code,
                nos_code=mp.nos_code,
                criterion_code=mp.criterion_code,
                relevance_weight=mp.relevance_weight,
                note=mp.note,
                active=mp.active,
            )
            for mp in self.db.scalars(
                select(CompetencyTrainingMap).execution_options(populate_existing=True)
            ).all()
        )
        gap_inputs = tuple(
            GapResultForTraining(
                criterion_id=r.criterion_id,
                criterion_code=r.criterion.criterion_code,
                criterion_description=r.criterion.description,
                nos_code=r.nos.nos_code,
                status=r.status,
                critical=r.critical,
            )
            for r in approved_gap_run.results
        )

        completed_codes = tuple(
            sorted(
                {
                    str(code)
                    for code in self.db.scalars(
                        select(TrainingEnrolment.module_code).where(
                            TrainingEnrolment.worker_id == assignment.worker_id,
                            TrainingEnrolment.status == "COMPLETED",
                        )
                    ).all()
                    if code
                }
            )
        )

        ref_date = _today_ist()
        with track_ai_call("training_recommender", db=self.db):
            output = recommend_training(
                RecommendationInput(
                    qualification_code=assignment.qualification.code,
                    full_programme_hours=assignment.qualification.full_programme_hours,
                    gap_results=gap_inputs,
                    providers=providers,
                    modules=mod_snaps,
                    mappings=maps,
                    worker=WorkerContextSnapshot(
                        preferred_language=worker_profile.preferred_language,
                        location=worker_profile.location,
                        completed_module_codes=completed_codes,
                    ),
                    reference_date=ref_date,
                    is_production=_is_production(),
                    max_alternatives_per_gap=settings.TRAINING_MAX_ALTERNATIVES_PER_GAP,
                )
            )

        existing_plans = self.db.scalars(
            select(TrainingPlan)
            .where(TrainingPlan.assignment_id == assignment.id)
            .execution_options(populate_existing=True)
            .order_by(TrainingPlan.plan_number.desc(), TrainingPlan.id.desc())
        ).all()
        latest_plan = existing_plans[0] if existing_plans else None

        if (
            latest_plan is not None
            and latest_plan.status == "DRAFT"
            and latest_plan.input_fingerprint == output.input_fingerprint
        ):
            loaded_existing = self._load_plan_full(latest_plan.id)
            assert loaded_existing is not None
            return self._to_plan_read(loaded_existing)

        for prev in existing_plans:
            if prev.status == "DRAFT":
                prev.status = "SUPERSEDED"

        next_num = (latest_plan.plan_number + 1) if latest_plan is not None else 1
        now = datetime.now(UTC)

        summary_dict: dict[str, Any] = {
            "total_recommended_hours": str(output.total_recommended_hours),
            "full_programme_hours": (
                str(output.full_programme_hours)
                if output.full_programme_hours is not None
                else None
            ),
            "training_saved_hours": (
                str(output.training_saved_hours)
                if output.training_saved_hours is not None
                else None
            ),
            "primary_count": sum(1 for r in output.recommendations if not r.is_alternative),
            "alternative_count": sum(1 for r in output.recommendations if r.is_alternative),
            "uncovered_gaps": [
                {
                    "criterion_id": ug.criterion_id,
                    "criterion_code": ug.criterion_code,
                    "criterion_description": ug.criterion_description,
                    "nos_code": ug.nos_code,
                    "gap_status": ug.gap_status,
                    "critical": ug.critical,
                    "reason": ug.reason,
                }
                for ug in output.uncovered_gaps
            ],
            "unavailable_modules": [
                {
                    "module_id": um.module_id,
                    "module_code": um.module_code,
                    "title": um.title,
                    "reason": um.reason,
                }
                for um in output.unavailable_modules
            ],
            "data_quality_warnings": list(output.data_quality_warnings),
            "disclaimer": output.disclaimer,
        }

        new_plan = TrainingPlan(
            assignment_id=assignment.id,
            worker_id=assignment.worker_id,
            skill_gap_run_id=approved_gap_run.id,
            plan_number=next_num,
            status="DRAFT",
            generated_by=ctx.user.id,
            generated_at=now,
            generated_on_ist=ref_date,
            engine_version=output.engine_version,
            input_fingerprint=output.input_fingerprint,
            summary=summary_dict,
        )
        self.db.add(new_plan)
        self.db.flush()

        # First insert primary recommendations so alternatives can reference `alternative_of`.
        rec_id_by_code: dict[str, int] = {}
        for item in output.recommendations:
            if item.is_alternative:
                continue
            rec = TrainingRecommendation(
                plan_id=new_plan.id,
                module_id=item.module_id,
                module_revision=item.module_revision,
                covers=[
                    {
                        "criterion_id": c.criterion_id,
                        "criterion_code": c.criterion_code,
                        "criterion_description": c.criterion_description,
                        "nos_code": c.nos_code,
                        "gap_status": c.gap_status,
                        "critical": c.critical,
                        "relevance_weight": c.relevance_weight,
                    }
                    for c in item.covers
                ],
                rank=item.rank,
                reasons=[
                    {"code": rs.code, "label": rs.label, "detail": rs.detail}
                    for rs in item.reasons
                ],
                decision="PENDING",
                alternative_of=None,
                is_alternative=False,
                is_assessor_suggested=False,
                is_unmapped_suggestion=False,
                prerequisite_of_module_codes=list(item.prerequisite_of_module_codes),
                created_at=now,
            )
            self.db.add(rec)
            self.db.flush()
            rec_id_by_code[item.module_code] = rec.id

        for item in output.recommendations:
            if not item.is_alternative:
                continue
            alt_parent = (
                rec_id_by_code.get(item.alternative_of_module_code)
                if item.alternative_of_module_code
                else None
            )
            rec = TrainingRecommendation(
                plan_id=new_plan.id,
                module_id=item.module_id,
                module_revision=item.module_revision,
                covers=[
                    {
                        "criterion_id": c.criterion_id,
                        "criterion_code": c.criterion_code,
                        "criterion_description": c.criterion_description,
                        "nos_code": c.nos_code,
                        "gap_status": c.gap_status,
                        "critical": c.critical,
                        "relevance_weight": c.relevance_weight,
                    }
                    for c in item.covers
                ],
                rank=item.rank,
                reasons=[
                    {"code": rs.code, "label": rs.label, "detail": rs.detail}
                    for rs in item.reasons
                ],
                decision="PENDING",
                alternative_of=alt_parent,
                is_alternative=True,
                is_assessor_suggested=False,
                is_unmapped_suggestion=False,
                prerequisite_of_module_codes=[],
                created_at=now,
            )
            self.db.add(rec)

        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_PLAN_GENERATED",
            entity="training_plan",
            entity_id=new_plan.id,
            new={
                "assignment_id": assignment.id,
                "plan_number": new_plan.plan_number,
                "primary_count": summary_dict["primary_count"],
                "alternative_count": summary_dict["alternative_count"],
                "uncovered_gap_count": len(output.uncovered_gaps),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        loaded = self._load_plan_full(new_plan.id)
        assert loaded is not None
        return self._to_plan_read(loaded)

    def get_plan(self, ctx: RequestContext, plan_id: int) -> TrainingPlanRead:
        plan = self._load_plan_full(plan_id)
        if plan is None:
            raise NotFoundError("Training plan not found.")
        self._require_assessor_or_admin_read(ctx, plan.assignment)
        return self._to_plan_read(plan)

    def get_plan_for_assignment(
        self, ctx: RequestContext, assignment_id: int
    ) -> AssessmentTrainingPlanResponse:
        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == assignment_id)
            .options(
                selectinload(AssessmentAssignment.worker),
                selectinload(AssessmentAssignment.qualification),
            )
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assessor_or_admin_read(ctx, assignment)

        has_approved_gap = (
            self.db.scalar(
                select(SkillGapRun.id).where(
                    SkillGapRun.assignment_id == assignment.id,
                    SkillGapRun.status == "APPROVED",
                )
            )
            is not None
        )
        plans = self.db.scalars(
            select(TrainingPlan)
            .where(TrainingPlan.assignment_id == assignment.id)
            .order_by(TrainingPlan.plan_number.desc(), TrainingPlan.id.desc())
        ).all()

        latest_read: TrainingPlanRead | None = None
        if plans:
            loaded = self._load_plan_full(plans[0].id)
            if loaded is not None:
                latest_read = self._to_plan_read(loaded)

        return AssessmentTrainingPlanResponse(
            assignment_id=assignment.id,
            assignment_status=assignment.status,
            qualification_code=assignment.qualification.code,
            qualification_title=assignment.qualification.title,
            has_approved_gap_run=has_approved_gap,
            latest_plan=latest_read,
            plans=[self._to_plan_meta(p) for p in plans],
        )

    def decide_recommendation(
        self,
        ctx: RequestContext,
        rec_id: int,
        payload: DecideRecommendationRequest,
    ) -> TrainingRecommendationRead:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can decide recommendations.")

        locked_rec = self.db.scalar(
            select(TrainingRecommendation)
            .where(TrainingRecommendation.id == rec_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if locked_rec is None:
            raise NotFoundError("Training recommendation not found.")

        locked_plan = self.db.scalar(
            select(TrainingPlan)
            .where(TrainingPlan.id == locked_rec.plan_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if locked_plan is None:
            raise NotFoundError("Training plan not found.")

        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == locked_plan.assignment_id)
            .execution_options(populate_existing=True)
            .options(selectinload(AssessmentAssignment.worker))
            .with_for_update()
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_write(ctx, assignment)

        if locked_plan.status != "DRAFT":
            raise ConflictError(
                f"Recommendations cannot be changed once plan is {locked_plan.status}."
            )

        clean_reason = (payload.reason or "").strip()
        if payload.decision == "REJECTED" and len(clean_reason) < 3:
            raise AppError(
                status_code=422,
                code="VALIDATION_ERROR",
                message="A plain-text reason (at least 3 characters) is required when rejecting.",
            )

        now = datetime.now(UTC)
        old_decision = locked_rec.decision
        locked_rec.decision = payload.decision
        locked_rec.decision_reason = clean_reason or None
        locked_rec.decided_by = ctx.user.id
        locked_rec.decided_at = now

        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_RECOMMENDATION_DECIDED",
            entity="training_recommendation",
            entity_id=locked_rec.id,
            old={"decision": old_decision},
            new={"decision": locked_rec.decision, "plan_id": locked_plan.id},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        loaded = self.db.scalar(
            select(TrainingRecommendation)
            .where(TrainingRecommendation.id == locked_rec.id)
            .options(
                selectinload(TrainingRecommendation.module).selectinload(TrainingModule.provider)
            )
        )
        assert loaded is not None
        return self._to_rec_read(loaded)

    def suggest_alternative(
        self,
        ctx: RequestContext,
        plan_id: int,
        payload: SuggestAlternativeRequest,
    ) -> TrainingRecommendationRead:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can suggest alternative modules.")

        locked_plan = self.db.scalar(
            select(TrainingPlan)
            .where(TrainingPlan.id == plan_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if locked_plan is None:
            raise NotFoundError("Training plan not found.")

        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == locked_plan.assignment_id)
            .execution_options(populate_existing=True)
            .options(
                selectinload(AssessmentAssignment.worker),
                selectinload(AssessmentAssignment.qualification),
            )
            .with_for_update()
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_write(ctx, assignment)

        if locked_plan.status != "DRAFT":
            raise ConflictError(
                f"Alternatives cannot be added once plan is {locked_plan.status}."
            )

        clean_code = payload.module_code.strip()
        mod = self.db.scalar(
            select(TrainingModule)
            .where(TrainingModule.code == clean_code, TrainingModule.is_latest.is_(True))
            .options(selectinload(TrainingModule.provider))
        )
        if mod is None:
            raise NotFoundError(f"Training module '{clean_code}' not found.")
        if not mod.active:
            raise ConflictError(f"Training module '{clean_code}' is inactive.")
        if mod.provider is None or not mod.provider.active:
            raise ConflictError(
                f"Provider for training module '{clean_code}' is inactive."
            )
        if _is_production() and (mod.is_illustrative or mod.provider.is_illustrative):
            raise ConflictError(
                "Illustrative training modules cannot be suggested in production."
            )
        if mod.seats_available is not None and mod.seats_available <= 0:
            raise ConflictError(
                f"Training module '{clean_code}' currently has no seats available."
            )
        if mod.next_start_date is not None and mod.next_start_date < _today_ist():
            raise ConflictError(
                f"Training module '{clean_code}' start date has already passed."
            )

        clean_reason = payload.reason.strip()
        if len(clean_reason) < 3:
            raise AppError(
                422, "VALIDATION_ERROR", "Suggestion reason must be at least 3 characters."
            )

        alt_parent: TrainingRecommendation | None = None
        if payload.alternative_of is not None:
            alt_parent = self.db.scalar(
                select(TrainingRecommendation).where(
                    TrainingRecommendation.id == payload.alternative_of,
                    TrainingRecommendation.plan_id == locked_plan.id,
                )
            )
            if alt_parent is None:
                raise NotFoundError("Target recommendation for alternative_of not found in plan.")

        gap_rows = self.db.scalars(
            select(SkillGapResult)
            .where(
                SkillGapResult.run_id == locked_plan.skill_gap_run_id,
                SkillGapResult.status.in_(("GAP_IDENTIFIED", "PARTIALLY_DEMONSTRATED")),
            )
            .options(
                selectinload(SkillGapResult.criterion),
                selectinload(SkillGapResult.nos),
            )
        ).all()

        if payload.criterion_codes:
            wanted = {c.strip() for c in payload.criterion_codes if c.strip()}
            selected_gaps = [g for g in gap_rows if g.criterion.criterion_code in wanted]
            if not selected_gaps:
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    "Selected criterion_codes must correspond to gaps in the approved gap run.",
                )
            covers = [
                {
                    "criterion_id": g.criterion_id,
                    "criterion_code": g.criterion.criterion_code,
                    "criterion_description": g.criterion.description,
                    "nos_code": g.nos.nos_code,
                    "gap_status": g.status,
                    "critical": g.critical,
                    "relevance_weight": 3,
                }
                for g in selected_gaps
            ]
        elif alt_parent is not None:
            covers = list(alt_parent.covers or [])
        else:
            covers = [
                {
                    "criterion_id": g.criterion_id,
                    "criterion_code": g.criterion.criterion_code,
                    "criterion_description": g.criterion.description,
                    "nos_code": g.nos.nos_code,
                    "gap_status": g.status,
                    "critical": g.critical,
                    "relevance_weight": 3,
                }
                for g in gap_rows
            ]

        active_maps = self.db.scalars(
            select(CompetencyTrainingMap).where(
                CompetencyTrainingMap.active.is_(True),
                CompetencyTrainingMap.module_code == mod.code,
                CompetencyTrainingMap.qualification_code == assignment.qualification.code,
            )
        ).all()
        has_mapping = False
        for cov in covers:
            for mp in active_maps:
                if mp.nos_code == cov["nos_code"] and (
                    mp.criterion_code is None or mp.criterion_code == cov["criterion_code"]
                ):
                    has_mapping = True
                    break
            if has_mapping:
                break

        max_rank = (
            self.db.scalar(
                select(func.coalesce(func.max(TrainingRecommendation.rank), 0)).where(
                    TrainingRecommendation.plan_id == locked_plan.id
                )
            )
            or 0
        )

        reason_item = (
            {
                "code": "ASSESSOR_SUGGESTED_UNMAPPED",
                "label": "Assessor-suggested, not mapped",
                "detail": clean_reason,
            }
            if not has_mapping
            else {
                "code": "ASSESSOR_SUGGESTED",
                "label": "Assessor-suggested alternative",
                "detail": clean_reason,
            }
        )

        now = datetime.now(UTC)
        new_rec = TrainingRecommendation(
            plan_id=locked_plan.id,
            module_id=mod.id,
            module_revision=mod.revision,
            covers=covers,
            rank=int(max_rank) + 1,
            reasons=[reason_item],
            decision="PENDING",
            alternative_of=alt_parent.id if alt_parent else None,
            is_alternative=True,
            is_assessor_suggested=True,
            is_unmapped_suggestion=(not has_mapping),
            prerequisite_of_module_codes=[],
            created_at=now,
        )
        self.db.add(new_rec)
        self.db.flush()

        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_ALTERNATIVE_SUGGESTED",
            entity="training_recommendation",
            entity_id=new_rec.id,
            new={
                "plan_id": locked_plan.id,
                "module_code": mod.code,
                "is_unmapped_suggestion": (not has_mapping),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        loaded = self.db.scalar(
            select(TrainingRecommendation)
            .where(TrainingRecommendation.id == new_rec.id)
            .options(
                selectinload(TrainingRecommendation.module).selectinload(TrainingModule.provider)
            )
        )
        assert loaded is not None
        return self._to_rec_read(loaded)

    def approve_plan(
        self,
        ctx: RequestContext,
        plan_id: int,
        payload: ApproveTrainingPlanRequest,
    ) -> TrainingPlanRead:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can approve a training plan.")

        locked_plan = self.db.scalar(
            select(TrainingPlan)
            .where(TrainingPlan.id == plan_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if locked_plan is None:
            raise NotFoundError("Training plan not found.")

        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == locked_plan.assignment_id)
            .execution_options(populate_existing=True)
            .options(
                selectinload(AssessmentAssignment.worker),
                selectinload(AssessmentAssignment.qualification),
            )
            .with_for_update()
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_write(ctx, assignment)

        # Idempotent replay if already APPROVED.
        if locked_plan.status == "APPROVED":
            loaded_existing = self._load_plan_full(locked_plan.id)
            assert loaded_existing is not None
            return self._to_plan_read(loaded_existing)

        if locked_plan.status != "DRAFT":
            raise ConflictError(
                f"Only DRAFT training plans can be approved (current status: {locked_plan.status})."
            )

        other_approved = self.db.scalar(
            select(TrainingPlan.id).where(
                TrainingPlan.assignment_id == assignment.id,
                TrainingPlan.status == "APPROVED",
            )
        )
        if other_approved is not None:
            raise ConflictError(
                "Another approved training plan already exists for this assignment."
            )

        recs = self.db.scalars(
            select(TrainingRecommendation)
            .where(TrainingRecommendation.plan_id == locked_plan.id)
            .options(selectinload(TrainingRecommendation.module))
            .order_by(TrainingRecommendation.rank.asc(), TrainingRecommendation.id.asc())
        ).all()

        pending_ids = [r.id for r in recs if r.decision == "PENDING"]
        if pending_ids:
            raise AppError(
                status_code=409,
                code="PENDING_RECOMMENDATION_DECISIONS",
                message=(
                    "Every training recommendation must be APPROVED or REJECTED "
                    "before approving the plan."
                ),
                details={"pending_recommendation_ids": pending_ids},
            )

        approved_recs = [r for r in recs if r.decision == "APPROVED"]
        rejected_recs = [r for r in recs if r.decision == "REJECTED"]
        clean_comment = (payload.comment or "").strip()

        # Rule 3: Approving an all-rejected plan requires an explicit comment.
        if recs and not approved_recs and len(clean_comment) < 3:
            raise AppError(
                status_code=422,
                code="VALIDATION_ERROR",
                message=(
                    "A review comment (at least 3 characters) is required when approving a plan "
                    "where all recommendations were rejected."
                ),
            )

        # Update summary hours strictly against approved distinct modules.
        approved_hours = sum(
            (Decimal(str(r.module.duration_hours)) for r in approved_recs),
            Decimal("0.00"),
        ).quantize(Decimal("0.01"))

        full_hours = assignment.qualification.full_programme_hours
        saved_hours: Decimal | None = None
        if full_hours is not None and approved_recs:
            saved_hours = (Decimal(str(full_hours)) - approved_hours).quantize(Decimal("0.01"))

        updated_summary = dict(locked_plan.summary or {})
        updated_summary["approved_count"] = len(approved_recs)
        updated_summary["rejected_count"] = len(rejected_recs)
        updated_summary["total_recommended_hours"] = str(approved_hours)
        updated_summary["full_programme_hours"] = (
            str(full_hours) if full_hours is not None else None
        )
        updated_summary["training_saved_hours"] = (
            str(saved_hours) if saved_hours is not None else None
        )

        now = datetime.now(UTC)
        locked_plan.status = "APPROVED"
        locked_plan.reviewed_by = ctx.user.id
        locked_plan.reviewed_at = now
        locked_plan.approval_comment = clean_comment or None
        locked_plan.summary = updated_summary

        # Rule 2: Do NOT modify assignment.status during training plan approval.
        self.audit.log(
            actor_id=ctx.user.id,
            action="TRAINING_PLAN_APPROVED",
            entity="training_plan",
            entity_id=locked_plan.id,
            new={
                "assignment_id": assignment.id,
                "plan_number": locked_plan.plan_number,
                "approved_count": len(approved_recs),
                "rejected_count": len(rejected_recs),
            },
            ip=ctx.ip,
            device=ctx.device,
        )

        from app.modules.notifications.service import NotificationService

        NotificationService(self.db).create_notification(
            user_id=assignment.worker.user_id,
            notification_type="TRAINING_PLAN_AVAILABLE",
            title="Your suggested training is available",
            body="Your training plan update is ready to view in your worker portal.",
            entity_type="assessment_assignment",
            entity_id=str(assignment.id),
            created_at=now,
        )

        self.db.commit()
        loaded = self._load_plan_full(locked_plan.id)
        assert loaded is not None
        return self._to_plan_read(loaded)

    # ------------------------------------------------------------------
    # Worker Projection (Rules 3, 4, 6, 10)
    # ------------------------------------------------------------------

    def get_worker_training_plan(self, ctx: RequestContext) -> WorkerTrainingPlanRead | None:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Only workers can view their personal training plan.")

        profile = self.db.scalar(
            select(WorkerProfile).where(WorkerProfile.user_id == ctx.user.id)
        )
        if profile is None:
            raise NotFoundError("Worker profile not found.")

        approved_plan = self.db.scalar(
            select(TrainingPlan)
            .where(
                TrainingPlan.worker_id == profile.id,
                TrainingPlan.status == "APPROVED",
            )
            .options(
                selectinload(TrainingPlan.assignment).selectinload(
                    AssessmentAssignment.qualification
                ),
                selectinload(TrainingPlan.recommendations)
                .selectinload(TrainingRecommendation.module)
                .selectinload(TrainingModule.provider),
            )
            .order_by(TrainingPlan.reviewed_at.desc(), TrainingPlan.id.desc())
        )
        if approved_plan is None:
            return None

        # Lookup prerequisite titles cleanly by latest code if needed.
        prereq_codes: set[str] = set()
        approved_recs = [
            r for r in approved_plan.recommendations if r.decision == "APPROVED"
        ]
        for r in approved_recs:
            for pc in r.module.prerequisite_module_codes or []:
                prereq_codes.add(str(pc))

        prereq_title_by_code: dict[str, str] = {}
        if prereq_codes:
            prereq_mods = self.db.scalars(
                select(TrainingModule).where(
                    TrainingModule.code.in_(list(prereq_codes)),
                    TrainingModule.is_latest.is_(True),
                )
            ).all()
            prereq_title_by_code = {m.code: m.title for m in prereq_mods}

        completed_codes_set = {
            str(c)
            for c in self.db.scalars(
                select(TrainingEnrolment.module_code).where(
                    TrainingEnrolment.worker_id == profile.id,
                    TrainingEnrolment.status == "COMPLETED",
                )
            ).all()
        }
        today_ist = _today_ist()

        worker_modules: list[WorkerApprovedModuleRead] = []
        for rec in sorted(approved_recs, key=lambda x: (x.rank, x.id)):
            mod = rec.module
            prov = mod.provider
            addressed: list[str] = []
            seen_desc: set[str] = set()
            for cov in rec.covers or []:
                desc = str(cov.get("criterion_description") or "").strip()
                if desc and desc not in seen_desc:
                    seen_desc.add(desc)
                    addressed.append(desc)
            prereq_titles = [
                prereq_title_by_code.get(str(c), str(c))
                for c in (mod.prerequisite_module_codes or [])
            ]
            unmet_prereq_titles = [
                prereq_title_by_code.get(str(c), str(c))
                for c in (mod.prerequisite_module_codes or [])
                if str(c) not in completed_codes_set
            ]
            prereq_warnings: list[str] = []
            if mod.prerequisites_text and mod.prerequisites_text.strip():
                prereq_warnings.append(mod.prerequisites_text.strip())

            can_enrol = True
            blocked_reason: str | None = None
            if not mod.active or not prov.active:
                can_enrol = False
                blocked_reason = "This training module is no longer active."
            elif _is_production() and (mod.is_illustrative or prov.is_illustrative):
                can_enrol = False
                blocked_reason = "This training module is not available in production."
            elif mod.seats_available is not None and mod.seats_available <= 0:
                can_enrol = False
                blocked_reason = "No seats are currently available for this training module."
            elif mod.next_start_date is not None and mod.next_start_date < today_ist:
                can_enrol = False
                blocked_reason = "The start date for this training module has already passed."
            elif unmet_prereq_titles:
                can_enrol = False
                blocked_reason = (
                    "Complete prerequisite training before requesting enrolment: "
                    + ", ".join(unmet_prereq_titles)
                    + "."
                )

            worker_modules.append(
                WorkerApprovedModuleRead(
                    recommendation_id=rec.id,
                    title=mod.title,
                    description=mod.description,
                    duration_hours=mod.duration_hours,
                    mode=cast(TrainingMode, mod.mode),
                    languages=list(mod.languages or []),
                    provider_name=prov.name,
                    provider_city=prov.location,
                    prerequisites_text=mod.prerequisites_text,
                    prerequisite_titles=prereq_titles,
                    prerequisite_warnings=prereq_warnings,
                    availability_note=mod.availability_note,
                    resource_url=mod.resource_url,
                    can_enrol=can_enrol,
                    enrol_blocked_reason=blocked_reason,
                    headline="Suggested training to help you show this skill",
                    addressed_skills=addressed,
                    reason=_worker_reason_for(list(rec.reasons or [])),
                )
            )

        summary = approved_plan.summary or {}
        total_hours = Decimal(str(summary.get("total_recommended_hours", "0.00"))).quantize(
            Decimal("0.01")
        )
        saved_raw = summary.get("training_saved_hours")
        saved_hours = (
            Decimal(str(saved_raw)).quantize(Decimal("0.01"))
            if saved_raw is not None and worker_modules
            else None
        )

        raw_uncovered = summary.get("uncovered_gaps") or []
        uncovered_skills = [
            WorkerUncoveredSkillRead(
                criterion_description=str(ug.get("criterion_description") or ""),
                note="No training module is currently suggested for this skill.",
            )
            for ug in raw_uncovered
            if ug.get("criterion_description")
        ]

        message = (
            "Suggested training to help you show your skills."
            if worker_modules
            else "No suggested training yet."
        )

        return WorkerTrainingPlanRead(
            assignment_id=approved_plan.assignment_id,
            qualification_title=approved_plan.assignment.qualification.title,
            approved_at=approved_plan.reviewed_at or approved_plan.generated_at,
            message=message,
            disclaimer=NON_CERTIFYING_DISCLAIMER,
            total_recommended_hours=total_hours,
            training_saved_hours=saved_hours,
            training_saved_is_estimate=(saved_hours is not None),
            modules=worker_modules,
            uncovered_skills=uncovered_skills,
        )
