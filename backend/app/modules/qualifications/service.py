import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import cast

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import (
    AppError,
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.modules.audit.service import AuditService
from app.modules.qualifications.importer import (
    parse_qualification_import,
    sanitize_spreadsheet_cell,
    validate_criterion_rules,
)
from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationPack,
    QualificationVersion,
    Rubric,
    RubricLevel,
)
from app.modules.qualifications.repository import QualificationRepository
from app.modules.qualifications.schemas import (
    CriterionInput,
    CriterionRead,
    EmbeddingStatus,
    EmbeddingStatusRead,
    ImportRowError,
    NOSInput,
    NOSRead,
    QualificationDetail,
    QualificationImportResponse,
    QualificationPackInput,
    QualificationPackRead,
    QualificationSummary,
    QualificationVersionDetail,
    QualificationVersionSummary,
    QualificationVersionUpdate,
    RubricRead,
    ScoringType,
    VersionStatus,
    WorkerCriterionRead,
    WorkerNOSRead,
    WorkerQualificationPackRead,
    WorkerQualificationRead,
    WorkerQualificationVersionRead,
)
from app.modules.workers.service import RequestContext
from app.workers.celery_app import celery_app

EmbeddingTaskDispatcher = Callable[[int, bool], None]


def default_embedding_dispatcher(version_id: int, force: bool = False) -> None:
    """Enqueue qualification criterion embedding computation onto the Celery 'ai' queue."""
    celery_app.send_task(
        "ai.compute_qualification_embeddings",
        args=[version_id, force],
        queue="ai",
    )


def require_ready_embeddings(version: QualificationVersion) -> None:
    """Guard for P9 matching: refuse qualification versions whose embeddings are not DONE."""
    if version.embedding_status != "DONE":
        raise ConflictError(
            f"Qualification version '{version.version}' embeddings are {version.embedding_status}; "
            "matching requires embedding_status=DONE."
        )
    criteria = [c for nos in version.nos_items for c in nos.criteria]
    if not criteria or any(c.embedding is None for c in criteria):
        raise ConflictError(
            f"Qualification version '{version.version}' has missing criterion embeddings."
        )


def _next_version_number(existing_versions: set[str], base_version: str) -> str:
    candidate = base_version.strip()
    match = re.match(r"^(.*?)(\d+)$", candidate)
    if match:
        prefix, num_str = match.group(1), match.group(2)
        num = int(num_str) + 1
        while f"{prefix}{num}" in existing_versions:
            num += 1
        return f"{prefix}{num}"
    suffix = 2
    while f"{candidate}-v{suffix}" in existing_versions:
        suffix += 1
    return f"{candidate}-v{suffix}"


def _to_criterion_read(c: PerformanceCriterion) -> CriterionRead:
    return CriterionRead(
        id=c.id,
        criterion_code=c.criterion_code,
        description=c.description,
        max_score=c.max_score,
        required_level=c.required_level,
        mandatory=c.mandatory,
        safety_critical=c.safety_critical,
        scoring_type=cast(ScoringType, c.scoring_type),
        allowed_outcomes=c.allowed_outcomes,
        has_embedding=c.embedding is not None,
        sort_order=c.sort_order,
        rubric=RubricRead.model_validate(c.rubric) if c.rubric is not None else None,
    )


def _to_version_detail(v: QualificationVersion) -> QualificationVersionDetail:
    return QualificationVersionDetail(
        id=v.id,
        qualification_id=v.qualification_id,
        version=v.version,
        status=cast(VersionStatus, v.status),
        is_active=v.is_active,
        effective_from=v.effective_from,
        effective_to=v.effective_to,
        retired_at=v.retired_at,
        embedding_status=cast(EmbeddingStatus, v.embedding_status),
        embedding_model=v.embedding_model,
        embedding_error=v.embedding_error,
        created_at=v.created_at,
        updated_at=v.updated_at,
        packs=[QualificationPackRead.model_validate(p) for p in v.packs],
        nos_items=[
            NOSRead(
                id=n.id,
                nos_code=n.nos_code,
                qp_id=n.qp_id,
                title=n.title,
                description=n.description,
                sort_order=n.sort_order,
                criteria=[_to_criterion_read(c) for c in n.criteria],
            )
            for n in v.nos_items
        ],
    )


def _to_worker_read(qual: Qualification) -> WorkerQualificationRead:
    active = next((v for v in qual.versions if v.is_active and v.status == "ACTIVE"), None)
    if active is None:
        raise NotFoundError("Active qualification not found")
    return WorkerQualificationRead(
        id=qual.id,
        code=qual.code,
        title=qual.title,
        nsqf_level=qual.nsqf_level,
        sector=qual.sector,
        is_illustrative=qual.is_illustrative,
        active_version=WorkerQualificationVersionRead(
            id=active.id,
            version=active.version,
            effective_from=active.effective_from,
            effective_to=active.effective_to,
            packs=[WorkerQualificationPackRead.model_validate(p) for p in active.packs],
            nos_items=[
                WorkerNOSRead(
                    id=n.id,
                    nos_code=n.nos_code,
                    title=n.title,
                    description=n.description,
                    sort_order=n.sort_order,
                    criteria=[
                        WorkerCriterionRead.model_validate(c) for c in n.criteria
                    ],
                )
                for n in active.nos_items
            ],
        ),
    )


def _populate_version_tree(
    version_obj: QualificationVersion,
    *,
    packs: list[QualificationPackInput],
    nos_items: list[NOSInput],
) -> tuple[int, int]:
    """Attach packs, NOS, criteria, and rubrics to a QualificationVersion."""
    pack_map: dict[str, QualificationPack] = {}
    for p in packs:
        pack = QualificationPack(
            qp_code=p.qp_code,
            title=p.title,
            description=p.description,
        )
        version_obj.packs.append(pack)
        pack_map[p.qp_code] = pack

    criteria_count = 0
    rubric_count = 0
    for nos_idx, n in enumerate(nos_items, start=1):
        linked_pack = pack_map.get(n.qp_code) if n.qp_code else None
        nos_obj = QualificationNOS(
            nos_code=n.nos_code,
            pack=linked_pack,
            title=n.title,
            description=n.description,
            sort_order=n.sort_order or nos_idx,
        )
        version_obj.nos_items.append(nos_obj)

        for c_idx, c in enumerate(n.criteria, start=1):
            criteria_count += 1
            crit_obj = PerformanceCriterion(
                criterion_code=c.criterion_code,
                description=c.description,
                max_score=c.max_score,
                required_level=c.required_level,
                mandatory=c.mandatory,
                safety_critical=c.safety_critical,
                scoring_type=c.scoring_type,
                allowed_outcomes=c.allowed_outcomes,
                embedding=None,
                sort_order=c.sort_order or c_idx,
            )
            nos_obj.criteria.append(crit_obj)
            if c.rubric is not None:
                rubric_count += 1
                rubric_obj = Rubric(title=c.rubric.title, notes=c.rubric.notes)
                crit_obj.rubric = rubric_obj
                for lvl_idx, lvl in enumerate(c.rubric.levels, start=1):
                    rubric_obj.levels.append(
                        RubricLevel(
                            label=lvl.label,
                            score_value=lvl.score_value,
                            outcome_value=lvl.outcome_value,
                            description=lvl.description,
                            sort_order=lvl.sort_order or lvl_idx,
                        )
                    )
    return criteria_count, rubric_count


class QualificationService:
    """Business logic for qualification import, versioning, lifecycle, and embeddings."""

    def __init__(
        self,
        db: Session,
        *,
        dispatcher: EmbeddingTaskDispatcher = default_embedding_dispatcher,
    ) -> None:
        self.db = db
        self.repo = QualificationRepository(db)
        self.audit = AuditService(db)
        self.dispatcher = dispatcher

    def list_for_user(
        self, ctx: RequestContext
    ) -> list[QualificationSummary] | list[WorkerQualificationRead]:
        if ctx.user.role == "WORKER":
            quals = self.repo.list_qualifications_with_active_details()
            return [_to_worker_read(q) for q in quals]
        quals = self.repo.list_qualifications(active_only=False)
        return [
            QualificationSummary(
                id=q.id,
                code=q.code,
                title=q.title,
                nsqf_level=q.nsqf_level,
                sector=q.sector,
                full_programme_hours=q.full_programme_hours,
                status=q.status,
                is_illustrative=q.is_illustrative,
                created_at=q.created_at,
                updated_at=q.updated_at,
                versions=[QualificationVersionSummary.model_validate(v) for v in q.versions],
            )
            for q in quals
        ]

    def get_detail_for_user(
        self, ctx: RequestContext, qualification_id: int
    ) -> QualificationDetail | WorkerQualificationRead:
        qual = self.repo.get_qualification_by_id(qualification_id, include_details=True)
        if qual is None:
            raise NotFoundError("Qualification not found")
        if ctx.user.role == "WORKER":
            return _to_worker_read(qual)
        return QualificationDetail(
            id=qual.id,
            code=qual.code,
            title=qual.title,
            nsqf_level=qual.nsqf_level,
            sector=qual.sector,
            full_programme_hours=qual.full_programme_hours,
            status=qual.status,
            is_illustrative=qual.is_illustrative,
            created_at=qual.created_at,
            updated_at=qual.updated_at,
            versions=[_to_version_detail(v) for v in qual.versions],
        )

    def import_qualification(
        self,
        ctx: RequestContext,
        *,
        filename: str | None,
        content: bytes,
        dry_run: bool = False,
    ) -> QualificationImportResponse:
        parsed, errors = parse_qualification_import(filename=filename, content=content)
        fmt = "csv" if (filename or "").lower().endswith(".csv") else "json"

        existing_qual = (
            self.repo.get_qualification_by_code(parsed.code) if parsed is not None else None
        )
        duplicate_version = (
            existing_qual is not None
            and parsed is not None
            and self.repo.get_version_by_number(existing_qual.id, parsed.version) is not None
        )

        if duplicate_version and parsed is not None:
            if dry_run:
                errors.append(
                    ImportRowError(
                        row=1,
                        field="version",
                        message=(
                            f"Qualification '{parsed.code}' version '{parsed.version}' "
                            "already exists; cannot overwrite an existing version."
                        ),
                    )
                )
            else:
                raise ConflictError(
                    f"Qualification '{parsed.code}' version '{parsed.version}' already exists."
                )

        if errors or parsed is None:
            if dry_run:
                return QualificationImportResponse(
                    dry_run=True,
                    valid=False,
                    format=fmt,
                    qualification_code=parsed.code if parsed else None,
                    version=parsed.version if parsed else None,
                    summary={},
                    errors=errors,
                )
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "Qualification import validation failed",
                details={"errors": [e.model_dump() for e in errors]},
            )

        summary = {
            "packs": len(parsed.packs),
            "nos": len(parsed.nos_items),
            "criteria": sum(len(n.criteria) for n in parsed.nos_items),
            "rubrics": sum(1 for n in parsed.nos_items for c in n.criteria if c.rubric is not None),
        }

        if dry_run:
            return QualificationImportResponse(
                dry_run=True,
                valid=True,
                format=parsed.fmt,
                qualification_code=parsed.code,
                version=parsed.version,
                summary=summary,
                errors=[],
            )

        if existing_qual is None:
            qual = Qualification(
                code=parsed.code,
                title=parsed.title,
                nsqf_level=parsed.nsqf_level,
                sector=parsed.sector,
                status="ACTIVE",
                is_illustrative=parsed.is_illustrative,
            )
            self.repo.add_qualification(qual)
        else:
            qual = existing_qual

        version_obj = QualificationVersion(
            qualification_id=qual.id,
            version=parsed.version,
            status="DRAFT",
            is_active=False,
            embedding_status="PENDING",
            embedding_model=settings.SBERT_MODEL_NAME,
            embedding_error=None,
        )
        _populate_version_tree(version_obj, packs=parsed.packs, nos_items=parsed.nos_items)
        self.repo.add_version(version_obj)

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALIFICATION_IMPORTED",
            entity="qualification_version",
            entity_id=version_obj.id,
            old=None,
            new={
                "qualification_code": qual.code,
                "version": version_obj.version,
                "status": version_obj.status,
                "is_illustrative": qual.is_illustrative,
                **summary,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(version_obj)

        # Dispatch Celery task strictly AFTER commit so worker reads committed rows.
        self.dispatcher(version_obj.id, False)

        return QualificationImportResponse(
            dry_run=False,
            valid=True,
            format=parsed.fmt,
            qualification_code=qual.code,
            version=version_obj.version,
            version_id=version_obj.id,
            version_status=cast(VersionStatus, version_obj.status),
            embedding_status=cast(EmbeddingStatus, version_obj.embedding_status),
            summary=summary,
            errors=[],
        )

    def _validate_and_sanitize_version_update(
        self, payload: QualificationVersionUpdate
    ) -> tuple[list[QualificationPackInput], list[NOSInput]]:
        clean_packs = [
            QualificationPackInput(
                qp_code=sanitize_spreadsheet_cell(p.qp_code.strip()),
                title=sanitize_spreadsheet_cell(p.title.strip()),
                description=(
                    sanitize_spreadsheet_cell(p.description.strip()) if p.description else None
                ),
            )
            for p in payload.packs
        ]
        pack_codes = {p.qp_code for p in clean_packs}
        clean_nos: list[NOSInput] = []
        all_errors: list[ImportRowError] = []
        seen_nos: set[str] = set()
        row = 0

        for nos_idx, n in enumerate(payload.nos_items, start=1):
            nos_code = sanitize_spreadsheet_cell(n.nos_code.strip())
            if nos_code in seen_nos:
                all_errors.append(
                    ImportRowError(
                        row=nos_idx, field="nos_code", message=f"Duplicate nos_code '{nos_code}'."
                    )
                )
            seen_nos.add(nos_code)
            qp_ref = sanitize_spreadsheet_cell(n.qp_code.strip()) if n.qp_code else None
            if qp_ref and pack_codes and qp_ref not in pack_codes:
                all_errors.append(
                    ImportRowError(
                        row=nos_idx, field="qp_code", message=f"Unknown qp_code '{qp_ref}'."
                    )
                )
            criteria_list: list[CriterionInput] = []
            for c in n.criteria:
                row += 1
                crit, errs = validate_criterion_rules(
                    criterion_code=c.criterion_code,
                    description=c.description,
                    scoring_type=c.scoring_type,
                    max_score=c.max_score,
                    required_level=c.required_level,
                    mandatory=c.mandatory,
                    safety_critical=c.safety_critical,
                    allowed_outcomes=c.allowed_outcomes,
                    sort_order=c.sort_order,
                    rubric=c.rubric,
                    row=row,
                )
                all_errors.extend(errs)
                if crit is not None:
                    criteria_list.append(crit)

            clean_nos.append(
                NOSInput(
                    nos_code=nos_code,
                    qp_code=qp_ref,
                    title=sanitize_spreadsheet_cell(n.title.strip()),
                    description=(
                        sanitize_spreadsheet_cell(n.description.strip())
                        if n.description
                        else None
                    ),
                    sort_order=n.sort_order or nos_idx,
                    criteria=criteria_list if criteria_list else n.criteria,
                )
            )

        if all_errors:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "Version payload validation failed",
                details={"errors": [e.model_dump() for e in all_errors]},
            )
        return clean_packs, clean_nos

    def update_version(
        self,
        ctx: RequestContext,
        qualification_id: int,
        version_id: int,
        payload: QualificationVersionUpdate,
    ) -> QualificationVersionDetail:
        qual = self.repo.get_qualification_for_update(qualification_id)
        if qual is None:
            raise NotFoundError("Qualification not found")
        version_obj = self.repo.get_version(version_id, qualification_id=qualification_id)
        if version_obj is None:
            raise NotFoundError("Qualification version not found")

        clean_packs, clean_nos = self._validate_and_sanitize_version_update(payload)

        if version_obj.status == "DRAFT":
            old_snapshot = {
                "version_id": version_obj.id,
                "version": version_obj.version,
                "status": version_obj.status,
                "nos_count": len(version_obj.nos_items),
            }
            version_obj.effective_from = payload.effective_from
            version_obj.packs.clear()
            version_obj.nos_items.clear()
            self.db.flush()
            _populate_version_tree(version_obj, packs=clean_packs, nos_items=clean_nos)
            version_obj.embedding_status = "PENDING"
            version_obj.embedding_model = settings.SBERT_MODEL_NAME
            version_obj.embedding_error = None
            version_obj.updated_at = datetime.now(UTC)
            self.audit.log(
                actor_id=ctx.user.id,
                action="QUALIFICATION_VERSION_UPDATED",
                entity="qualification_version",
                entity_id=version_obj.id,
                old=old_snapshot,
                new={
                    "version": version_obj.version,
                    "status": version_obj.status,
                    "nos_count": len(clean_nos),
                },
                ip=ctx.ip,
                device=ctx.device,
            )
            self.db.commit()
            target_id = version_obj.id
        else:
            # ACTIVE or RETIRED versions are immutable; edits create a new DRAFT copy.
            existing_numbers = {v.version for v in qual.versions}
            next_num = (
                sanitize_spreadsheet_cell(payload.new_version.strip())
                if payload.new_version
                else _next_version_number(existing_numbers, version_obj.version)
            )
            if next_num in existing_numbers:
                raise ConflictError(f"Version '{next_num}' already exists for this qualification.")

            new_draft = QualificationVersion(
                qualification_id=qual.id,
                version=next_num,
                status="DRAFT",
                is_active=False,
                effective_from=payload.effective_from,
                embedding_status="PENDING",
                embedding_model=settings.SBERT_MODEL_NAME,
                embedding_error=None,
            )
            _populate_version_tree(new_draft, packs=clean_packs, nos_items=clean_nos)
            self.repo.add_version(new_draft)
            self.audit.log(
                actor_id=ctx.user.id,
                action="QUALIFICATION_VERSION_COPIED_AS_DRAFT",
                entity="qualification_version",
                entity_id=new_draft.id,
                old={
                    "source_version_id": version_obj.id,
                    "source_version": version_obj.version,
                    "source_status": version_obj.status,
                },
                new={
                    "new_version_id": new_draft.id,
                    "version": new_draft.version,
                    "status": "DRAFT",
                    "nos_count": len(clean_nos),
                },
                ip=ctx.ip,
                device=ctx.device,
            )
            self.db.commit()
            target_id = new_draft.id

        self.dispatcher(target_id, False)
        refreshed = self.repo.get_version(target_id, qualification_id=qualification_id)
        if refreshed is None:
            raise NotFoundError("Qualification version not found after save")
        return _to_version_detail(refreshed)

    def activate_version(
        self, ctx: RequestContext, qualification_id: int, version_id: int
    ) -> QualificationVersionDetail:
        # Row lock on Qualification ensures atomic switch under single-active index.
        qual = self.repo.get_qualification_for_update(qualification_id)
        if qual is None:
            raise NotFoundError("Qualification not found")

        version_obj = self.repo.get_version(version_id, qualification_id=qualification_id)
        if version_obj is None:
            raise NotFoundError("Qualification version not found")

        if qual.is_illustrative and settings.ENVIRONMENT.strip().lower() == "production":
            raise ForbiddenError(
                "Illustrative qualifications cannot be activated in production."
            )
        if version_obj.status == "RETIRED":
            raise ConflictError(
                "Retired versions cannot be re-activated; edit the version to create a new DRAFT."
            )
        if version_obj.status == "ACTIVE":
            raise ConflictError("Qualification version is already ACTIVE.")
        if version_obj.embedding_status != "DONE":
            raise ConflictError(
                f"Cannot activate version while embedding_status is "
                f"{version_obj.embedding_status}; embeddings must be DONE."
            )

        now = datetime.now(UTC)
        prior_active = self.repo.get_active_version(qualification_id)
        old_state: dict[str, object] = {
            "target_version_id": version_obj.id,
            "target_status": version_obj.status,
            "previous_active_version_id": prior_active.id if prior_active else None,
            "previous_active_version": prior_active.version if prior_active else None,
        }

        if prior_active is not None and prior_active.id != version_obj.id:
            prior_active.is_active = False
            prior_active.status = "RETIRED"
            prior_active.effective_to = now
            prior_active.retired_at = now
            prior_active.updated_at = now
            self.db.flush()

        version_obj.status = "ACTIVE"
        version_obj.is_active = True
        version_obj.effective_from = version_obj.effective_from or now
        version_obj.effective_to = None
        version_obj.retired_at = None
        version_obj.updated_at = now

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALIFICATION_VERSION_ACTIVATED",
            entity="qualification_version",
            entity_id=version_obj.id,
            old=old_state,
            new={
                "version": version_obj.version,
                "status": version_obj.status,
                "is_active": version_obj.is_active,
                "effective_from": version_obj.effective_from.isoformat(),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        refreshed = self.repo.get_version(version_obj.id, qualification_id=qualification_id)
        if refreshed is None:
            raise NotFoundError("Qualification version not found")
        return _to_version_detail(refreshed)

    def retire_version(
        self, ctx: RequestContext, qualification_id: int, version_id: int
    ) -> QualificationVersionDetail:
        qual = self.repo.get_qualification_for_update(qualification_id)
        if qual is None:
            raise NotFoundError("Qualification not found")
        version_obj = self.repo.get_version(version_id, qualification_id=qualification_id)
        if version_obj is None:
            raise NotFoundError("Qualification version not found")
        if version_obj.status == "RETIRED":
            raise BadRequestError("Qualification version is already retired.")

        now = datetime.now(UTC)
        old_state = {
            "version": version_obj.version,
            "status": version_obj.status,
            "is_active": version_obj.is_active,
            "effective_to": (
                version_obj.effective_to.isoformat() if version_obj.effective_to else None
            ),
        }

        version_obj.is_active = False
        version_obj.status = "RETIRED"
        version_obj.effective_to = now
        version_obj.retired_at = now
        version_obj.updated_at = now

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALIFICATION_VERSION_RETIRED",
            entity="qualification_version",
            entity_id=version_obj.id,
            old=old_state,
            new={
                "version": version_obj.version,
                "status": "RETIRED",
                "is_active": False,
                "effective_to": now.isoformat(),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        refreshed = self.repo.get_version(version_obj.id, qualification_id=qualification_id)
        if refreshed is None:
            raise NotFoundError("Qualification version not found")
        return _to_version_detail(refreshed)

    def get_embedding_status(
        self, qualification_id: int, version_id: int
    ) -> EmbeddingStatusRead:
        version_obj = self.repo.get_version(version_id, qualification_id=qualification_id)
        if version_obj is None:
            raise NotFoundError("Qualification version not found")
        criteria = [c for nos in version_obj.nos_items for c in nos.criteria]
        embedded_count = sum(1 for c in criteria if c.embedding is not None)
        return EmbeddingStatusRead(
            version_id=version_obj.id,
            qualification_id=version_obj.qualification_id,
            version=version_obj.version,
            status=cast(VersionStatus, version_obj.status),
            embedding_status=cast(EmbeddingStatus, version_obj.embedding_status),
            embedding_model=version_obj.embedding_model,
            embedding_error=version_obj.embedding_error,
            total_criteria=len(criteria),
            embedded_criteria=embedded_count,
        )

    def retry_embeddings(
        self, ctx: RequestContext, qualification_id: int, version_id: int
    ) -> EmbeddingStatusRead:
        version_obj = self.repo.get_version(version_id, qualification_id=qualification_id)
        if version_obj is None:
            raise NotFoundError("Qualification version not found")

        old_status = version_obj.embedding_status
        version_obj.embedding_status = "PENDING"
        version_obj.embedding_model = settings.SBERT_MODEL_NAME
        version_obj.embedding_error = None
        version_obj.updated_at = datetime.now(UTC)

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALIFICATION_EMBEDDINGS_RETRY_REQUESTED",
            entity="qualification_version",
            entity_id=version_obj.id,
            old={"embedding_status": old_status},
            new={
                "embedding_status": "PENDING",
                "embedding_model": settings.SBERT_MODEL_NAME,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        # Enqueue AFTER commit.
        self.dispatcher(version_obj.id, True)
        return self.get_embedding_status(qualification_id, version_id)
