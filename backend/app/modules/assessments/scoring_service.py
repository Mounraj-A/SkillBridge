import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import settings
from app.core.exceptions import (
    AppError,
    ConflictError,
    ConsentRequiredError,
    ForbiddenError,
    NotFoundError,
)
from app.core.rbac import ensure_worker_access
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentCorrection,
    AssessmentIdentityCheck,
    AssessmentResult,
    AssessmentStatusHistory,
    AssessmentTask,
    AssessorObservation,
)
from app.modules.assessments.repository import AssessmentRepository
from app.modules.assessments.scoring_schemas import (
    AssessmentCorrectionRead,
    AssessmentIdentityCheckRead,
    AssessmentResultRead,
    AssessorObservationRead,
    ChecklistCriterionRead,
    ChecklistProgressSummary,
    ChecklistResponse,
    ChecklistTaskRead,
    CorrectionCreateRequest,
    MissingCriterionInfo,
    ObservationCreateRequest,
    ResultFlagsRequest,
    ResultUpsertRequest,
    StartAssessmentRequest,
    SubmitAssessmentRequest,
)
from app.modules.assessments.scoring_support_service import ScoringSupportService
from app.modules.assessments.state_machine import assert_valid_transition
from app.modules.assessors.repository import AssessorRepository
from app.modules.audit.service import AuditService
from app.modules.evidence.models import Evidence
from app.modules.evidence.state_machine import (
    is_usable_evidence_status,
    is_verified_evidence_status,
)
from app.modules.qualifications.models import (
    PerformanceCriterion,
    QualificationNOS,
    Rubric,
)
from app.modules.qualifications.schemas import RubricLevelRead, RubricRead, ScoringType
from app.modules.users.models import Role, User
from app.modules.workers.repository import WorkerRepository
from app.modules.workers.service import RequestContext

_SCORE_QUANT = Decimal(10) ** -settings.SCORE_DECIMAL_PLACES
_OBSERVATION_MAX_LENGTH = 1000


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _normalize_decimal(value: Decimal | None, *, field_name: str = "score") -> Decimal | None:
    if value is None:
        return None
    if not value.is_finite():
        raise AppError(422, "VALIDATION_ERROR", f"{field_name} must be a finite number.")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -settings.SCORE_DECIMAL_PLACES:
        raise AppError(
            422,
            "VALIDATION_ERROR",
            f"{field_name} supports at most {settings.SCORE_DECIMAL_PLACES} decimal places.",
        )
    return value.quantize(_SCORE_QUANT)


def _decimal_str(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None


def _result_snapshot(row: AssessmentResult) -> dict[str, Any]:
    return {
        "score": _decimal_str(row.score),
        "outcome": row.outcome,
        "observation": row.observation,
        "is_borderline": row.is_borderline,
        "needs_more_evidence": row.needs_more_evidence,
        "version": row.version,
    }


def _validate_value_for_criterion(
    criterion: PerformanceCriterion,
    *,
    score: Decimal | None,
    outcome: str | None,
    observation: str | None,
) -> tuple[Decimal | None, str | None, str | None]:
    clean_obs = observation.strip() if observation and observation.strip() else None
    clean_outcome = outcome.strip() if outcome and outcome.strip() else None
    score_dec = _normalize_decimal(score)

    if clean_outcome == "NOT_ASSESSED":
        # NOT_ASSESSED is strictly for non-mandatory, non-safety_critical criteria with a reason.
        # Downstream gap engine MUST treat NOT_ASSESSED as PENDING_VERIFICATION (never gap or pass).
        if criterion.mandatory or criterion.safety_critical:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Criterion '{criterion.criterion_code}' is mandatory or safety-critical "
                "and cannot be marked NOT_ASSESSED.",
            )
        if score_dec is not None:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "Numeric score must be omitted when marking a criterion NOT_ASSESSED.",
            )
        if not clean_obs or len(clean_obs) < 3:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "Provide a reason (at least 3 characters) in observation for NOT_ASSESSED.",
            )
        return None, "NOT_ASSESSED", clean_obs

    st = criterion.scoring_type
    if st == "NUMERIC":
        if clean_outcome is not None:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                (
                    f"Criterion '{criterion.criterion_code}' is NUMERIC and does not accept "
                    f"outcome '{clean_outcome}'."
                ),
            )
        if score_dec is None:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Criterion '{criterion.criterion_code}' requires a numeric score.",
            )
        max_s = (
            Decimal(str(criterion.max_score)).quantize(_SCORE_QUANT)
            if criterion.max_score is not None
            else Decimal("0")
        )
        if score_dec < Decimal("0") or score_dec > max_s:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                (
                    f"Score {score_dec} out of allowed range [0, {max_s}] "
                    f"for '{criterion.criterion_code}'."
                ),
            )
        if criterion.rubric and criterion.rubric.levels:
            allowed_levels = {
                Decimal(str(lvl.score_value)).quantize(_SCORE_QUANT)
                for lvl in criterion.rubric.levels
                if lvl.score_value is not None
            }
            if allowed_levels and score_dec not in allowed_levels:
                sorted_levels = ", ".join(str(x.normalize()) for x in sorted(allowed_levels))
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    f"Score {score_dec} must match one of the rubric levels ({sorted_levels}).",
                )
        return score_dec, None, clean_obs

    if st == "CATEGORICAL":
        if score_dec is not None:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                (
                    f"Criterion '{criterion.criterion_code}' is CATEGORICAL and does not "
                    "accept numeric scores."
                ),
            )
        allowed = list(criterion.allowed_outcomes or [])
        if not clean_outcome or clean_outcome not in allowed:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Outcome must be one of {allowed} for '{criterion.criterion_code}'.",
            )
        return None, clean_outcome, clean_obs

    if st == "PASS_FAIL":
        if score_dec is not None:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                (
                    f"Criterion '{criterion.criterion_code}' is PASS_FAIL and does not "
                    "accept numeric scores."
                ),
            )
        if clean_outcome not in {"PASS", "FAIL"}:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Outcome must be PASS or FAIL for '{criterion.criterion_code}'.",
            )
        return None, clean_outcome, clean_obs

    raise AppError(422, "VALIDATION_ERROR", f"Unsupported scoring_type '{st}'.")


validate_value_for_criterion = _validate_value_for_criterion


class PracticalScoringService:
    """Service for starting practical assessments, checklist scoring, submit, and corrections."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.assessment_repo = AssessmentRepository(db)
        self.assessor_repo = AssessorRepository(db)
        self.worker_repo = WorkerRepository(db)
        self.audit = AuditService(db)

    def _require_assigned_assessor_write(
        self, ctx: RequestContext, assignment: AssessmentAssignment
    ) -> None:
        # Admins and Workers are strictly denied write access (403).
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError(
                "Only the assigned assessor can perform practical assessment actions."
            )
        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
            raise ForbiddenError("You are not the assigned assessor for this assessment.")
        if assignment.status == "CANCELLED":
            raise ForbiddenError("Cancelled assessments cannot be accessed or modified.")
        ensure_worker_access(
            self.db,
            actor=ctx.user,
            worker_user_id=assignment.worker.user_id,
            worker_id=assignment.worker_id,
        )

    def _require_checklist_read(
        self, ctx: RequestContext, assignment: AssessmentAssignment
    ) -> None:
        if ctx.user.role == "ADMIN":
            return
        if ctx.user.role == "ASSESSOR":
            assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
            if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
                raise ForbiddenError("You are not the assigned assessor for this assessment.")
            if assignment.status == "CANCELLED":
                raise ForbiddenError("Cancelled assessment checklists are inaccessible.")
            ensure_worker_access(
                self.db,
                actor=ctx.user,
                worker_user_id=assignment.worker.user_id,
                worker_id=assignment.worker_id,
            )
            return
        raise ForbiddenError("Workers cannot view assessor scoring checklists.")

    def _load_pinned_tree(
        self, assignment: AssessmentAssignment
    ) -> tuple[dict[int, AssessmentTask], dict[int, PerformanceCriterion], list[QualificationNOS]]:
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
        criterion_map: dict[int, PerformanceCriterion] = {}
        for nos in nos_rows:
            for c in nos.criteria:
                criterion_map[c.id] = c
        return task_by_nos, criterion_map, nos_rows

    def _resolve_pinned_criterion_and_task(
        self, assignment: AssessmentAssignment, criterion_id: int
    ) -> tuple[PerformanceCriterion, AssessmentTask]:
        task_by_nos, criterion_map, _nos = self._load_pinned_tree(assignment)
        criterion = criterion_map.get(criterion_id)
        if criterion is None:
            raise NotFoundError(
                "Criterion does not belong to this assignment's pinned qualification version."
            )
        task = task_by_nos.get(criterion.nos_id)
        if task is None:
            raise NotFoundError("Assessment task for this criterion was not found on assignment.")
        return criterion, task

    def _build_checklist(self, assignment: AssessmentAssignment) -> ChecklistResponse:
        task_by_nos, _crit_map, nos_rows = self._load_pinned_tree(assignment)
        results = self.db.scalars(
            select(AssessmentResult).where(AssessmentResult.assignment_id == assignment.id)
        ).all()
        result_by_crit = {r.criterion_id: r for r in results}

        observations = self.db.scalars(
            select(AssessorObservation)
            .where(AssessorObservation.assignment_id == assignment.id)
            .order_by(AssessorObservation.created_at.asc(), AssessorObservation.id.asc())
        ).all()
        obs_by_crit: dict[int, list[AssessorObservationRead]] = {}
        obs_by_task: dict[int, list[AssessorObservationRead]] = {}
        for obs in observations:
            item = AssessorObservationRead.model_validate(obs)
            if obs.criterion_id is not None:
                obs_by_crit.setdefault(obs.criterion_id, []).append(item)
            else:
                obs_by_task.setdefault(obs.task_id, []).append(item)

        corrections = self.db.scalars(
            select(AssessmentCorrection)
            .where(AssessmentCorrection.assignment_id == assignment.id)
            .order_by(AssessmentCorrection.created_at.desc(), AssessmentCorrection.id.desc())
        ).all()
        identity_check = self.db.scalar(
            select(AssessmentIdentityCheck)
            .where(AssessmentIdentityCheck.assignment_id == assignment.id)
            .order_by(
                AssessmentIdentityCheck.confirmed_at.desc(), AssessmentIdentityCheck.id.desc()
            )
            .limit(1)
        )

        # Group evidence strictly by evidence.criterion_id; cross-criterion segments on
        # other evidence items are informational only and do not count toward completeness.
        ev_rows = list(
            self.db.scalars(
                select(Evidence).where(Evidence.assignment_id == assignment.id)
            ).all()
        )
        ev_by_crit: dict[int, list[Evidence]] = {}
        for ev in ev_rows:
            ev_by_crit.setdefault(ev.criterion_id, []).append(ev)

        total_criteria = 0
        entered_criteria = 0
        mandatory_total = 0
        mandatory_entered = 0
        safety_total = 0
        safety_entered = 0
        needs_evidence_items: list[MissingCriterionInfo] = []
        # P18 gap engine will treat scored results with no VERIFIED evidence as
        # PENDING_VERIFICATION rather than verified competence.
        unverified_scored_items: list[MissingCriterionInfo] = []

        tasks_out: list[ChecklistTaskRead] = []
        for nos in nos_rows:
            task = task_by_nos.get(nos.id)
            if task is None:
                continue
            criteria_out: list[ChecklistCriterionRead] = []
            for c in nos.criteria:
                total_criteria += 1
                res = result_by_crit.get(c.id)
                has_entry = res is not None and (res.score is not None or res.outcome is not None)
                is_assessed_value = res is not None and (
                    res.outcome != "NOT_ASSESSED"
                    and (res.score is not None or res.outcome is not None)
                )
                if has_entry:
                    entered_criteria += 1
                if c.mandatory:
                    mandatory_total += 1
                    if is_assessed_value:
                        mandatory_entered += 1
                if c.safety_critical:
                    safety_total += 1
                    if is_assessed_value:
                        safety_entered += 1
                if res is not None and res.needs_more_evidence:
                    needs_evidence_items.append(
                        MissingCriterionInfo(
                            criterion_id=c.id,
                            criterion_code=c.criterion_code,
                            nos_code=nos.nos_code,
                            mandatory=c.mandatory,
                            safety_critical=c.safety_critical,
                            description=c.description,
                        )
                    )

                crit_evs = ev_by_crit.get(c.id, [])
                usable_count = sum(1 for e in crit_evs if is_usable_evidence_status(e.status))
                verified_count = sum(
                    1 for e in crit_evs if is_verified_evidence_status(e.status)
                )
                pending_ver_count = sum(
                    1 for e in crit_evs if e.status == "PENDING_VERIFICATION"
                )
                rejected_ev_count = sum(1 for e in crit_evs if e.status == "REJECTED")
                add_req_count = sum(
                    1 for e in crit_evs if e.status == "ADDITIONAL_EVIDENCE_REQUIRED"
                )

                if is_assessed_value and verified_count == 0:
                    unverified_scored_items.append(
                        MissingCriterionInfo(
                            criterion_id=c.id,
                            criterion_code=c.criterion_code,
                            nos_code=nos.nos_code,
                            mandatory=c.mandatory,
                            safety_critical=c.safety_critical,
                            description=c.description,
                        )
                    )

                rubric_out = (
                    RubricRead(
                        id=c.rubric.id,
                        title=c.rubric.title,
                        notes=c.rubric.notes,
                        levels=[RubricLevelRead.model_validate(lvl) for lvl in c.rubric.levels],
                    )
                    if c.rubric is not None
                    else None
                )
                criteria_out.append(
                    ChecklistCriterionRead(
                        id=c.id,
                        criterion_code=c.criterion_code,
                        description=c.description,
                        scoring_type=cast(ScoringType, c.scoring_type),
                        max_score=c.max_score,
                        required_level=c.required_level,
                        mandatory=c.mandatory,
                        safety_critical=c.safety_critical,
                        allowed_outcomes=c.allowed_outcomes,
                        sort_order=c.sort_order,
                        rubric=rubric_out,
                        result=AssessmentResultRead.model_validate(res) if res else None,
                        observations=obs_by_crit.get(c.id, []),
                        usable_evidence_count=usable_count,
                        verified_evidence_count=verified_count,
                        pending_verification_count=pending_ver_count,
                        rejected_evidence_count=rejected_ev_count,
                        additional_evidence_required_count=add_req_count,
                        has_usable_evidence=usable_count > 0,
                        has_verified_evidence=verified_count > 0,
                    )
                )

            tasks_out.append(
                ChecklistTaskRead(
                    id=task.id,
                    nos_id=task.nos_id,
                    nos_code=task.nos_code,
                    title=task.title,
                    sort_order=task.sort_order,
                    criteria=criteria_out,
                    task_observations=obs_by_task.get(task.id, []),
                )
            )

        open_high_flags = ScoringSupportService(self.db).list_open_high_flags_for_checklist(
            assignment
        )

        return ChecklistResponse(
            assignment_id=assignment.id,
            status=assignment.status,
            version=assignment.version,
            mode=assignment.mode,
            scheduled_at=assignment.scheduled_at,
            started_at=assignment.started_at,
            submitted_at=assignment.submitted_at,
            worker_name=assignment.worker.user.name,
            qualification_id=assignment.qualification_id,
            qualification_code=assignment.qualification.code,
            qualification_title=assignment.qualification.title,
            qualification_version_id=assignment.qualification_version_id,
            qualification_version=assignment.qualification_version.version,
            is_illustrative=assignment.qualification.is_illustrative,
            identity_check=(
                AssessmentIdentityCheckRead.model_validate(identity_check)
                if identity_check is not None
                else None
            ),
            progress=ChecklistProgressSummary(
                total_criteria=total_criteria,
                entered_criteria=entered_criteria,
                mandatory_total=mandatory_total,
                mandatory_entered=mandatory_entered,
                safety_critical_total=safety_total,
                safety_critical_entered=safety_entered,
                needs_more_evidence_count=len(needs_evidence_items),
                needs_more_evidence_criteria=needs_evidence_items,
                unverified_scored_criteria_count=len(unverified_scored_items),
                unverified_scored_criteria=unverified_scored_items,
                open_high_flags_count=len(open_high_flags),
                open_high_flags=open_high_flags,
            ),
            tasks=tasks_out,
            corrections=[AssessmentCorrectionRead.model_validate(corr) for corr in corrections],
        )

    def start_assessment(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: StartAssessmentRequest,
    ) -> ChecklistResponse:
        # Lock assignment row via SELECT ... FOR UPDATE to prevent concurrent double-starts.
        assignment = self.assessment_repo.get_by_id_for_update(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")

        self._require_assigned_assessor_write(ctx, assignment)
        assert_valid_transition(assignment.status, "IN_PROGRESS")

        if assignment.scheduled_at is None:
            raise ConflictError(
                "Assessment is not scheduled yet. Please request a reschedule before starting."
            )

        # Window uses server UTC time only; no client timestamps accepted or override allowed.
        now = datetime.now(UTC)
        scheduled_utc = _to_utc(assignment.scheduled_at)
        win_start = scheduled_utc - timedelta(
            minutes=settings.ASSESSMENT_START_WINDOW_MINUTES_BEFORE
        )
        win_end = scheduled_utc + timedelta(minutes=settings.ASSESSMENT_START_WINDOW_MINUTES_AFTER)
        if now < win_start or now > win_end:
            raise ConflictError(
                "Current server time is outside the assessment start window. "
                "Please ask an administrator or use Schedule to reschedule this assessment."
            )

        if not self.worker_repo.has_active_consent(assignment.worker.user_id, "MEDIA"):
            raise ConsentRequiredError(
                message="Worker's active MEDIA consent is required before starting assessment.",
                details={"missing_consents": ["MEDIA"]},
            )

        check = AssessmentIdentityCheck(
            assignment_id=assignment.id,
            checked_by=ctx.user.id,
            method=payload.method,
            note=payload.note,
            confirmed_at=now,
        )
        self.db.add(check)

        old_status = assignment.status
        assignment.status = "IN_PROGRESS"
        assignment.started_at = now
        assignment.updated_at = now

        self.assessment_repo.add_history(
            AssessmentStatusHistory(
                assignment_id=assignment.id,
                from_status=old_status,
                to_status="IN_PROGRESS",
                actor_id=ctx.user.id,
                reason=f"Practical assessment started ({payload.method} identity check confirmed)",
                at=now,
            )
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSMENT_STARTED",
            entity="assessment_assignment",
            entity_id=assignment.id,
            old={"status": old_status},
            new={
                "status": "IN_PROGRESS",
                "identity_check_method": payload.method,
                "started_at": now.isoformat(),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        try:
            self.db.commit()
        except StaleDataError as exc:
            self.db.rollback()
            raise ConflictError("Assessment was modified concurrently. Please reload.") from exc

        refreshed = self.assessment_repo.get_by_id(assignment.id)
        assert refreshed is not None
        return self._build_checklist(refreshed)

    def get_checklist(self, ctx: RequestContext, assignment_id: int) -> ChecklistResponse:
        assignment = self.assessment_repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")
        self._require_checklist_read(ctx, assignment)
        return self._build_checklist(assignment)

    def apply_result_in_tx(
        self,
        ctx: RequestContext,
        assignment: AssessmentAssignment,
        criterion: PerformanceCriterion,
        task: AssessmentTask,
        *,
        score: Decimal | None,
        outcome: str | None,
        observation: str | None,
        version: int | None,
        client_id: uuid.UUID | None,
        device_id: str | None,
        flags_override: tuple[bool, bool] | None = None,
        audit_extra: dict[str, Any] | None = None,
    ) -> AssessmentResult:
        """
        Shared transactional score/outcome upsert used by both online PUT and P22 sync.
        Does NOT commit so callers can run inside savepoints or commit directly.
        """
        if assignment.status != "IN_PROGRESS":
            raise ConflictError(
                f"Scores cannot be modified while assessment is '{assignment.status}'. "
                "Editing is only allowed during IN_PROGRESS."
            )

        score_dec, clean_outcome, clean_obs = _validate_value_for_criterion(
            criterion,
            score=score,
            outcome=outcome,
            observation=observation,
        )

        existing = self.db.scalar(
            select(AssessmentResult).where(
                AssessmentResult.assignment_id == assignment.id,
                AssessmentResult.criterion_id == criterion.id,
            )
        )
        now = datetime.now(UTC)
        clean_device = device_id.strip() if device_id else None

        if existing is None:
            if version is not None and version != 0:
                raise ConflictError("Result version mismatch: no existing result on server.")
            row = AssessmentResult(
                assignment_id=assignment.id,
                criterion_id=criterion.id,
                task_id=task.id,
                score=score_dec,
                outcome=clean_outcome,
                observation=clean_obs,
                is_borderline=flags_override[0] if flags_override is not None else False,
                needs_more_evidence=flags_override[1] if flags_override is not None else False,
                entered_by=ctx.user.id,
                client_id=client_id,
                device_id=clean_device,
                created_at=now,
                updated_at=now,
            )
            self.db.add(row)
            self.db.flush()
            new_audit: dict[str, Any] = {
                "assignment_id": assignment.id,
                "criterion_id": criterion.id,
                **_result_snapshot(row),
            }
            if audit_extra:
                new_audit.update(audit_extra)
            self.audit.log(
                actor_id=ctx.user.id,
                action="ASSESSMENT_RESULT_CREATED",
                entity="assessment_result",
                entity_id=row.id,
                old=None,
                new=new_audit,
                ip=ctx.ip,
                device=ctx.device,
            )
        else:
            if version is None or version != existing.version:
                raise ConflictError(
                    "Score was updated concurrently on the server (version mismatch).",
                    details={
                        "server_result": AssessmentResultRead.model_validate(existing).model_dump(
                            mode="json"
                        )
                    },
                )
            old_snap = _result_snapshot(existing)
            existing.score = score_dec
            existing.outcome = clean_outcome
            existing.observation = clean_obs
            if flags_override is not None:
                existing.is_borderline = flags_override[0]
                existing.needs_more_evidence = flags_override[1]
            existing.entered_by = ctx.user.id
            if device_id is not None:
                existing.device_id = clean_device or None
            existing.updated_at = now
            self.db.flush()
            row = existing
            upd_audit = _result_snapshot(row)
            if audit_extra:
                upd_audit.update(audit_extra)
            self.audit.log(
                actor_id=ctx.user.id,
                action="ASSESSMENT_RESULT_UPDATED",
                entity="assessment_result",
                entity_id=row.id,
                old=old_snap,
                new=upd_audit,
                ip=ctx.ip,
                device=ctx.device,
            )
        return row

    def apply_flags_in_tx(
        self,
        ctx: RequestContext,
        assignment: AssessmentAssignment,
        criterion: PerformanceCriterion,
        task: AssessmentTask,
        *,
        is_borderline: bool,
        needs_more_evidence: bool,
        version: int | None,
        client_id: uuid.UUID | None = None,
        device_id: str | None = None,
    ) -> AssessmentResult:
        """Shared transactional flags update (does not commit)."""
        if assignment.status != "IN_PROGRESS":
            raise ConflictError("Flags can only be modified while assessment is IN_PROGRESS.")

        existing = self.db.scalar(
            select(AssessmentResult).where(
                AssessmentResult.assignment_id == assignment.id,
                AssessmentResult.criterion_id == criterion.id,
            )
        )
        now = datetime.now(UTC)

        if existing is None:
            if version is not None and version != 0:
                raise ConflictError("Result version mismatch: no existing result on server.")
            row = AssessmentResult(
                assignment_id=assignment.id,
                criterion_id=criterion.id,
                task_id=task.id,
                score=None,
                outcome=None,
                observation=None,
                is_borderline=is_borderline,
                needs_more_evidence=needs_more_evidence,
                entered_by=ctx.user.id,
                client_id=client_id,
                device_id=device_id.strip() if device_id else None,
                created_at=now,
                updated_at=now,
            )
            self.db.add(row)
            self.db.flush()
            old_snap = None
        else:
            if version is None or version != existing.version:
                raise ConflictError(
                    "Flags were modified concurrently (version mismatch).",
                    details={
                        "server_result": AssessmentResultRead.model_validate(existing).model_dump(
                            mode="json"
                        )
                    },
                )
            old_snap = _result_snapshot(existing)
            existing.is_borderline = is_borderline
            existing.needs_more_evidence = needs_more_evidence
            if device_id is not None:
                existing.device_id = device_id.strip() or None
            existing.updated_at = now
            self.db.flush()
            row = existing

        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSMENT_RESULT_FLAGS_UPDATED",
            entity="assessment_result",
            entity_id=row.id,
            old=old_snap,
            new=_result_snapshot(row),
            ip=ctx.ip,
            device=ctx.device,
        )
        return row

    def apply_observation_in_tx(
        self,
        ctx: RequestContext,
        assignment: AssessmentAssignment,
        task: AssessmentTask,
        criterion: PerformanceCriterion | None,
        *,
        text: str,
        client_id: uuid.UUID | None = None,
        device_id: str | None = None,
    ) -> AssessorObservation:
        """Shared transactional observation append with length & cap checks (does not commit)."""
        if assignment.status != "IN_PROGRESS":
            raise ConflictError("Observations can only be added while assessment is IN_PROGRESS.")

        clean_text = text.strip()
        if not clean_text:
            raise AppError(422, "VALIDATION_ERROR", "Observation text must not be blank.")
        if len(clean_text) > _OBSERVATION_MAX_LENGTH:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Observation text must not exceed {_OBSERVATION_MAX_LENGTH} characters.",
            )

        if criterion is not None and criterion.nos_id != task.nos_id:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "Criterion does not belong to the specified task's NOS.",
            )

        existing_count = (
            self.db.scalar(
                select(func.count(AssessorObservation.id)).where(
                    AssessorObservation.assignment_id == assignment.id
                )
            )
            or 0
        )
        if existing_count >= settings.MAX_OBSERVATIONS_PER_ASSIGNMENT:
            raise ConflictError(
                f"Maximum of {settings.MAX_OBSERVATIONS_PER_ASSIGNMENT} observations reached."
            )

        obs = AssessorObservation(
            assignment_id=assignment.id,
            task_id=task.id,
            criterion_id=criterion.id if criterion is not None else None,
            text=clean_text,
            author_id=ctx.user.id,
            client_id=client_id,
            device_id=device_id.strip() if device_id else None,
            created_at=datetime.now(UTC),
        )
        self.db.add(obs)
        self.db.flush()
        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSOR_OBSERVATION_ADDED",
            entity="assessor_observation",
            entity_id=obs.id,
            old=None,
            new={
                "assignment_id": assignment.id,
                "task_id": task.id,
                "criterion_id": obs.criterion_id,
                "text_length": len(obs.text),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        return obs

    def apply_correction_in_tx(
        self,
        ctx: RequestContext,
        assignment: AssessmentAssignment,
        criterion: PerformanceCriterion,
        *,
        new_score: Decimal | None,
        new_outcome: str | None,
        reason: str,
        audit_extra: dict[str, Any] | None = None,
    ) -> AssessmentCorrection:
        """Shared transactional post-submit correction creation (does not commit)."""
        if assignment.status != "SUBMITTED_BY_ASSESSOR":
            raise ConflictError("Correction requests are only allowed after assessment submission.")

        result = self.db.scalar(
            select(AssessmentResult).where(
                AssessmentResult.assignment_id == assignment.id,
                AssessmentResult.criterion_id == criterion.id,
            )
        )
        if result is None:
            raise NotFoundError("Existing assessment result not found for this criterion.")

        clean_reason = reason.strip()
        if len(clean_reason) < 3:
            raise AppError(
                422, "VALIDATION_ERROR", "Correction reason must be at least 3 characters."
            )
        if len(clean_reason) > _OBSERVATION_MAX_LENGTH:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Correction reason must not exceed {_OBSERVATION_MAX_LENGTH} characters.",
            )

        new_score_dec, new_outcome_val, _ = _validate_value_for_criterion(
            criterion,
            score=new_score,
            outcome=new_outcome,
            observation=clean_reason,
        )

        old_val = {
            "score": _decimal_str(result.score),
            "outcome": result.outcome,
            "observation": result.observation,
        }
        new_val = {
            "score": _decimal_str(new_score_dec),
            "outcome": new_outcome_val,
        }

        correction = AssessmentCorrection(
            assignment_id=assignment.id,
            result_id=result.id,
            old_value=old_val,
            new_value=new_val,
            reason=clean_reason,
            requested_by=ctx.user.id,
            approved_by=None,
            status="PENDING",
            created_at=datetime.now(UTC),
        )
        self.db.add(correction)
        self.db.flush()

        new_audit: dict[str, Any] = {
            "assignment_id": assignment.id,
            "result_id": result.id,
            **new_val,
            "reason": clean_reason,
        }
        if audit_extra:
            new_audit.update(audit_extra)
        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSMENT_CORRECTION_REQUESTED",
            entity="assessment_correction",
            entity_id=correction.id,
            old=old_val,
            new=new_audit,
            ip=ctx.ip,
            device=ctx.device,
        )

        # Route into P25 maker-checker correction_requests workflow when none is PENDING.
        from app.modules.governance.models import CorrectionRequest

        existing_cr_id = self.db.scalar(
            select(CorrectionRequest.id).where(
                CorrectionRequest.subject_type == "RESULT",
                CorrectionRequest.subject_id == result.id,
                CorrectionRequest.status == "PENDING",
            )
        )
        if existing_cr_id is None:
            expiry_days = max(1, settings.CORRECTION_EXPIRY_DAYS)
            self.db.add(
                CorrectionRequest(
                    subject_type="RESULT",
                    subject_id=result.id,
                    assignment_id=assignment.id,
                    requested_by=ctx.user.id,
                    reason=clean_reason,
                    proposed_change={
                        **new_val,
                        "assessment_correction_id": correction.id,
                        "criterion_id": criterion.id,
                    },
                    original_snapshot={
                        **old_val,
                        "version": result.version,
                        "criterion_code": criterion.criterion_code,
                    },
                    status="PENDING",
                    expires_at=datetime.now(UTC) + timedelta(days=expiry_days),
                )
            )
        return correction

    def upsert_result(
        self,
        ctx: RequestContext,
        assignment_id: int,
        criterion_id: int,
        payload: ResultUpsertRequest,
    ) -> AssessmentResultRead:
        assignment = self.assessment_repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")
        self._require_assigned_assessor_write(ctx, assignment)

        criterion, task = self._resolve_pinned_criterion_and_task(assignment, criterion_id)
        if assignment.status != "IN_PROGRESS":
            raise ConflictError(
                f"Scores cannot be modified while assessment is '{assignment.status}'. "
                "Editing is only allowed during IN_PROGRESS."
            )

        score_dec, clean_outcome, clean_obs = _validate_value_for_criterion(
            criterion,
            score=payload.score,
            outcome=payload.outcome,
            observation=payload.observation,
        )

        # Strict client_id semantics: same client_id + same payload -> replay existing row;
        # same client_id + different payload -> 409.
        if payload.client_id is not None:
            by_cid = self.db.scalar(
                select(AssessmentResult).where(
                    AssessmentResult.assignment_id == assignment.id,
                    AssessmentResult.client_id == payload.client_id,
                )
            )
            if by_cid is not None:
                existing_tuple = (
                    by_cid.criterion_id,
                    by_cid.score.quantize(_SCORE_QUANT) if by_cid.score is not None else None,
                    by_cid.outcome,
                    by_cid.observation,
                )
                incoming_tuple = (criterion.id, score_dec, clean_outcome, clean_obs)
                if existing_tuple == incoming_tuple:
                    return AssessmentResultRead.model_validate(by_cid)
                raise ConflictError(
                    "client_id was already used with a different payload.",
                    details={
                        "server_result": AssessmentResultRead.model_validate(by_cid).model_dump(
                            mode="json"
                        )
                    },
                )

        row = self.apply_result_in_tx(
            ctx,
            assignment,
            criterion,
            task,
            score=payload.score,
            outcome=payload.outcome,
            observation=payload.observation,
            version=payload.version,
            client_id=payload.client_id,
            device_id=payload.device_id,
        )

        try:
            self.db.commit()
        except StaleDataError as exc:
            self.db.rollback()
            raise ConflictError("Score was updated concurrently. Please reload.") from exc

        self.db.refresh(row)
        return AssessmentResultRead.model_validate(row)

    def update_flags(
        self,
        ctx: RequestContext,
        assignment_id: int,
        criterion_id: int,
        payload: ResultFlagsRequest,
    ) -> AssessmentResultRead:
        assignment = self.assessment_repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")
        self._require_assigned_assessor_write(ctx, assignment)

        criterion, task = self._resolve_pinned_criterion_and_task(assignment, criterion_id)
        row = self.apply_flags_in_tx(
            ctx,
            assignment,
            criterion,
            task,
            is_borderline=payload.is_borderline,
            needs_more_evidence=payload.needs_more_evidence,
            version=payload.version,
        )
        try:
            self.db.commit()
        except StaleDataError as exc:
            self.db.rollback()
            raise ConflictError("Flags were modified concurrently. Please reload.") from exc

        self.db.refresh(row)
        return AssessmentResultRead.model_validate(row)

    def add_observation(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: ObservationCreateRequest,
    ) -> AssessorObservationRead:
        assignment = self.assessment_repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")
        self._require_assigned_assessor_write(ctx, assignment)

        if assignment.status != "IN_PROGRESS":
            raise ConflictError("Observations can only be added while assessment is IN_PROGRESS.")

        task_by_nos, criterion_map, _nos = self._load_pinned_tree(assignment)
        task_by_id = {t.id: t for t in assignment.tasks}
        task = task_by_id.get(payload.task_id)
        if task is None or task.nos_id not in task_by_nos:
            raise NotFoundError("Task does not belong to this assessment assignment.")

        criterion: PerformanceCriterion | None = None
        if payload.criterion_id is not None:
            criterion = criterion_map.get(payload.criterion_id)
            if criterion is None:
                raise NotFoundError(
                    "Criterion does not belong to this assignment's pinned qualification version."
                )

        obs = self.apply_observation_in_tx(
            ctx,
            assignment,
            task,
            criterion,
            text=payload.text,
        )
        self.db.commit()
        self.db.refresh(obs)
        return AssessorObservationRead.model_validate(obs)

    def submit_assessment(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: SubmitAssessmentRequest | None = None,
    ) -> ChecklistResponse:
        # Lock assignment row via SELECT ... FOR UPDATE.
        assignment = self.assessment_repo.get_by_id_for_update(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")
        self._require_assigned_assessor_write(ctx, assignment)

        # Repeated submit returns submitted checklist without duplicate history/audit/notifs.
        if assignment.status == "SUBMITTED_BY_ASSESSOR" and assignment.submitted_at is not None:
            return self._build_checklist(assignment)

        if payload and payload.version is not None and assignment.version != payload.version:
            raise ConflictError(
                "Assessment assignment was modified concurrently. Please reload and retry submit."
            )

        assert_valid_transition(assignment.status, "SUBMITTED_BY_ASSESSOR")

        _task_by_nos, _crit_map, nos_rows = self._load_pinned_tree(assignment)
        results = self.db.scalars(
            select(AssessmentResult).where(AssessmentResult.assignment_id == assignment.id)
        ).all()
        result_by_crit = {r.criterion_id: r for r in results}

        missing: list[MissingCriterionInfo] = []
        for nos in nos_rows:
            for c in nos.criteria:
                res = result_by_crit.get(c.id)
                if res is None:
                    missing.append(
                        MissingCriterionInfo(
                            criterion_id=c.id,
                            criterion_code=c.criterion_code,
                            nos_code=nos.nos_code,
                            mandatory=c.mandatory,
                            safety_critical=c.safety_critical,
                            description=c.description,
                        )
                    )
                    continue

                if c.mandatory or c.safety_critical:
                    if res.outcome == "NOT_ASSESSED" or (res.score is None and res.outcome is None):
                        missing.append(
                            MissingCriterionInfo(
                                criterion_id=c.id,
                                criterion_code=c.criterion_code,
                                nos_code=nos.nos_code,
                                mandatory=c.mandatory,
                                safety_critical=c.safety_critical,
                                description=c.description,
                            )
                        )
                else:
                    is_explicit_na = res.outcome == "NOT_ASSESSED" and bool(
                        res.observation and len(res.observation.strip()) >= 3
                    )
                    has_value = res.score is not None or (
                        res.outcome is not None and res.outcome != "NOT_ASSESSED"
                    )
                    if not (has_value or is_explicit_na):
                        missing.append(
                            MissingCriterionInfo(
                                criterion_id=c.id,
                                criterion_code=c.criterion_code,
                                nos_code=nos.nos_code,
                                mandatory=c.mandatory,
                                safety_critical=c.safety_critical,
                                description=c.description,
                            )
                        )

        if missing:
            raise AppError(
                status_code=422,
                code="INCOMPLETE_ASSESSMENT",
                message=(
                    "Every criterion in the pinned qualification version must be scored, "
                    "or optional criteria must be explicitly marked NOT_ASSESSED with a reason."
                ),
                details={"missing_criteria": [m.model_dump() for m in missing]},
            )

        now = datetime.now(UTC)
        old_status = assignment.status
        assignment.status = "SUBMITTED_BY_ASSESSOR"
        assignment.submitted_at = now
        assignment.updated_at = now

        self.assessment_repo.add_history(
            AssessmentStatusHistory(
                assignment_id=assignment.id,
                from_status=old_status,
                to_status="SUBMITTED_BY_ASSESSOR",
                actor_id=ctx.user.id,
                reason="Practical assessment submitted by assessor",
                at=now,
            )
        )

        # Minimal notifications for worker & active admins (ZERO scores, observations, or flags).
        from app.modules.notifications.service import NotificationService

        nsvc = NotificationService(self.db)
        qual_code = assignment.qualification.code
        nsvc.create_notification(
            user_id=assignment.worker.user_id,
            notification_type="ASSESSMENT_SUBMITTED",
            title="Assessment submitted",
            body=(
                f"Your practical assessment #{assignment.id} ({qual_code}) "
                "has been submitted for review."
            ),
            entity_type="assessment_assignment",
            entity_id=str(assignment.id),
        )
        admin_ids = self.db.scalars(
            select(User.id)
            .join(Role, User.role_id == Role.id)
            .where(Role.name == "ADMIN", User.status == "ACTIVE")
        ).all()
        for admin_id in admin_ids:
            nsvc.create_notification(
                user_id=admin_id,
                notification_type="ASSESSMENT_SUBMITTED",
                title="Assessment submitted",
                body=f"Assessor submitted practical assessment #{assignment.id} ({qual_code}).",
                entity_type="assessment_assignment",
                entity_id=str(assignment.id),
            )

        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSMENT_SUBMITTED",
            entity="assessment_assignment",
            entity_id=assignment.id,
            old={"status": old_status},
            new={
                "status": "SUBMITTED_BY_ASSESSOR",
                "submitted_at": now.isoformat(),
                "criteria_count": len(result_by_crit),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        try:
            self.db.commit()
        except StaleDataError as exc:
            self.db.rollback()
            raise ConflictError("Assessment was updated concurrently. Please reload.") from exc

        refreshed = self.assessment_repo.get_by_id(assignment.id)
        assert refreshed is not None
        # Note: submit response intentionally mirrors ChecklistResponse including
        # `progress.unverified_scored_criteria` so callers see any unverified criteria;
        # P18's gap engine will treat scored results with no VERIFIED evidence as
        # PENDING_VERIFICATION.
        return self._build_checklist(refreshed)

    def request_correction(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: CorrectionCreateRequest,
    ) -> AssessmentCorrectionRead:
        """
        Record a post-submit correction request (status=PENDING) preserving old_value.

        Note: The approver decision workflow is implemented in a later phase; this
        method never mutates `assessment_results`.
        """
        assignment = self.assessment_repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")
        self._require_assigned_assessor_write(ctx, assignment)

        if assignment.status != "SUBMITTED_BY_ASSESSOR":
            raise ConflictError("Correction requests are only allowed after assessment submission.")

        criterion, _task = self._resolve_pinned_criterion_and_task(assignment, payload.criterion_id)
        correction = self.apply_correction_in_tx(
            ctx,
            assignment,
            criterion,
            new_score=payload.new_score,
            new_outcome=payload.new_outcome,
            reason=payload.reason,
        )
        self.db.commit()
        self.db.refresh(correction)
        return AssessmentCorrectionRead.model_validate(correction)
