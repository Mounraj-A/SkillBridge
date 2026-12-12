"""Offline assessment package builder and ETag metadata service (P21)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.rbac import is_assessor_assigned_to_worker
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessorObservation,
)
from app.modules.assessments.offline_schemas import (
    OfflinePackageAssignmentRead,
    OfflinePackageCriterionRead,
    OfflinePackageObservationRead,
    OfflinePackageResponse,
    OfflinePackageResultRead,
    OfflinePackageTaskRead,
)
from app.modules.assessments.repository import AssessmentRepository
from app.modules.assessors.repository import AssessorRepository
from app.modules.audit.service import AuditService
from app.modules.qualifications.models import (
    PerformanceCriterion,
    QualificationNOS,
    Rubric,
)
from app.modules.qualifications.schemas import RubricLevelRead, RubricRead, ScoringType
from app.modules.workers.service import RequestContext

_OFFLINE_PACKAGE_VERSION = "p21-v1"
_OFFLINE_ELIGIBLE_STATUSES = frozenset({"SCHEDULED", "IN_PROGRESS"})


class OfflinePackageService:
    """
    Build minimal encrypted-storage-ready offline assessment packages strictly
    for the assigned assessor on SCHEDULED or IN_PROGRESS assignments.
    """

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = AssessmentRepository(db)
        self.assessor_repo = AssessorRepository(db)
        self.audit = AuditService(db)

    def _require_assigned_eligible_assessor(
        self, ctx: RequestContext, assignment_id: int
    ) -> AssessmentAssignment:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor may download offline packages.")

        assignment = self.repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")

        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
            raise ForbiddenError("You are not the assigned assessor for this assessment.")

        if not is_assessor_assigned_to_worker(
            self.db,
            assessor_user_id=ctx.user.id,
            worker_id=assignment.worker_id,
        ):
            raise ForbiddenError("Assessor assignment access denied.")

        if assignment.status not in _OFFLINE_ELIGIBLE_STATUSES:
            raise ConflictError(
                "Offline packages are only available for SCHEDULED or IN_PROGRESS "
                f"assignments (current status: {assignment.status})."
            )
        return assignment

    def _compute_etag(self, assignment: AssessmentAssignment) -> str:
        """
        Compute a deterministic ETag reflecting assignment metadata, pinned version,
        existing results versions/updates, and observation timestamps without serializing
        full rubric trees on HEAD requests.
        """
        res_summary = self.db.execute(
            select(
                AssessmentResult.criterion_id,
                AssessmentResult.version,
                AssessmentResult.updated_at,
            )
            .where(AssessmentResult.assignment_id == assignment.id)
            .order_by(AssessmentResult.criterion_id.asc())
        ).all()
        obs_agg = self.db.execute(
            select(
                func.count(AssessorObservation.id),
                func.max(AssessorObservation.id),
            ).where(AssessorObservation.assignment_id == assignment.id)
        ).one()

        worker_user = assignment.worker.user
        raw = json.dumps(
            {
                "pv": _OFFLINE_PACKAGE_VERSION,
                "aid": assignment.id,
                "av": assignment.version,
                "status": assignment.status,
                "qvid": assignment.qualification_version_id,
                "updated": assignment.updated_at.isoformat(),
                "wname": worker_user.name if worker_user else "",
                "wtrade": assignment.worker.trade or "",
                "res": [
                    [cid, ver, upd.isoformat() if upd else ""]
                    for cid, ver, upd in res_summary
                ],
                "obs": [int(obs_agg[0] or 0), int(obs_agg[1] or 0)],
            },
            sort_keys=True,
        ).encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()[:32]
        return f'"{digest}"'

    def get_head_metadata(
        self, ctx: RequestContext, assignment_id: int
    ) -> tuple[str, datetime, datetime]:
        assignment = self._require_assigned_eligible_assessor(ctx, assignment_id)
        now = datetime.now(UTC)
        expires_at = now + timedelta(days=settings.OFFLINE_PACKAGE_TTL_DAYS)
        etag = self._compute_etag(assignment)
        return etag, now, expires_at

    def get_offline_package(
        self, ctx: RequestContext, assignment_id: int
    ) -> OfflinePackageResponse:
        assignment = self._require_assigned_eligible_assessor(ctx, assignment_id)
        now = datetime.now(UTC)
        expires_at = now + timedelta(days=settings.OFFLINE_PACKAGE_TTL_DAYS)
        etag = self._compute_etag(assignment)

        nos_rows = list(
            self.db.scalars(
                select(QualificationNOS)
                .where(QualificationNOS.version_id == assignment.qualification_version_id)
                .options(
                    selectinload(QualificationNOS.criteria)
                    .selectinload(PerformanceCriterion.rubric)
                    .selectinload(Rubric.levels)
                )
                .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
            ).all()
        )
        task_by_nos = {t.nos_id: t for t in assignment.tasks}

        tasks_out: list[OfflinePackageTaskRead] = []
        criteria_count = 0
        for nos in nos_rows:
            task = task_by_nos.get(nos.id)
            if task is None:
                continue
            criteria_out: list[OfflinePackageCriterionRead] = []
            for crit in sorted(nos.criteria, key=lambda c: (c.sort_order, c.id)):
                criteria_count += 1
                rubric_out = (
                    RubricRead(
                        id=crit.rubric.id,
                        title=crit.rubric.title,
                        notes=crit.rubric.notes,
                        levels=[
                            RubricLevelRead.model_validate(lvl)
                            for lvl in sorted(
                                crit.rubric.levels, key=lambda lv: (lv.sort_order, lv.id)
                            )
                        ],
                    )
                    if crit.rubric is not None
                    else None
                )
                criteria_out.append(
                    OfflinePackageCriterionRead(
                        id=crit.id,
                        nos_id=crit.nos_id,
                        criterion_code=crit.criterion_code,
                        description=crit.description,
                        scoring_type=cast(ScoringType, crit.scoring_type),
                        max_score=crit.max_score,
                        required_level=crit.required_level,
                        mandatory=crit.mandatory,
                        safety_critical=crit.safety_critical,
                        allowed_outcomes=crit.allowed_outcomes,
                        sort_order=crit.sort_order,
                        rubric=rubric_out,
                    )
                )
            tasks_out.append(
                OfflinePackageTaskRead(
                    id=task.id,
                    nos_id=task.nos_id,
                    nos_code=task.nos_code,
                    title=task.title,
                    sort_order=task.sort_order,
                    criteria=criteria_out,
                )
            )

        existing_results = [
            OfflinePackageResultRead.model_validate(r, from_attributes=True)
            for r in self.db.scalars(
                select(AssessmentResult)
                .where(AssessmentResult.assignment_id == assignment.id)
                .order_by(AssessmentResult.criterion_id.asc())
            ).all()
        ]
        existing_observations = [
            OfflinePackageObservationRead.model_validate(o, from_attributes=True)
            for o in self.db.scalars(
                select(AssessorObservation)
                .where(AssessorObservation.assignment_id == assignment.id)
                .order_by(
                    AssessorObservation.created_at.asc(), AssessorObservation.id.asc()
                )
            ).all()
        ]

        worker_user = assignment.worker.user
        display_name = worker_user.name if worker_user is not None else "Assigned Candidate"
        assn_out = OfflinePackageAssignmentRead(
            id=assignment.id,
            status=assignment.status,
            mode=assignment.mode,
            scheduled_at=assignment.scheduled_at,
            duration_minutes=assignment.duration_minutes,
            venue=assignment.venue,
            instructions=assignment.instructions,
            qualification_id=assignment.qualification_id,
            qualification_code=assignment.qualification.code,
            qualification_title=assignment.qualification.title,
            qualification_version_id=assignment.qualification_version_id,
            qualification_version=assignment.qualification_version.version,
            worker_display_name=display_name,
            worker_trade=assignment.worker.trade,
        )

        # Audit log strictly IDs & counts (zero PII, zero note text).
        self.audit.log(
            actor_id=ctx.user.id,
            action="OFFLINE_PACKAGE_DOWNLOADED",
            entity="assessment_assignment",
            entity_id=assignment.id,
            new={
                "assignment_id": assignment.id,
                "tasks_count": len(tasks_out),
                "criteria_count": criteria_count,
                "results_count": len(existing_results),
                "observations_count": len(existing_observations),
                "etag": etag,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return OfflinePackageResponse(
            package_version=_OFFLINE_PACKAGE_VERSION,
            etag=etag,
            generated_at=now,
            expires_at=expires_at,
            ttl_days=settings.OFFLINE_PACKAGE_TTL_DAYS,
            assignment=assn_out,
            tasks=tasks_out,
            existing_results=existing_results,
            existing_observations=existing_observations,
        )
