from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.ai.gap_detection import (
    NON_CERTIFYING_DISCLAIMER,
    GapAnalysisInput,
    GapCriterionInput,
    GapEvidenceSummaryInput,
    GapResultInput,
    GapRubricLevelInput,
    detect_skill_gaps,
    get_worker_reason_text,
    get_worker_status_label,
    summarize_evidence_statuses,
)
from app.core.exceptions import AppError, ConflictError, ForbiddenError, NotFoundError
from app.core.rbac import ensure_worker_access
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessmentStatusHistory,
)
from app.modules.assessments.repository import AssessmentRepository
from app.modules.assessments.state_machine import assert_valid_transition
from app.modules.assessors.repository import AssessorRepository
from app.modules.audit.service import AuditService
from app.modules.evidence.models import Evidence
from app.modules.governance.ai_logging import track_ai_call
from app.modules.qualifications.models import (
    PerformanceCriterion,
    QualificationNOS,
    QualificationVersion,
    Rubric,
)
from app.modules.skillgap.models import SkillGapResult, SkillGapRun
from app.modules.skillgap.schemas import (
    ApproveSkillGapRunRequest,
    AssessmentSkillGapsResponse,
    GapCriterionStatus,
    GapRunStatus,
    ReturnSkillGapRunRequest,
    SkillGapCriticalItemRead,
    SkillGapNosSummaryRead,
    SkillGapResultRead,
    SkillGapRunMetaRead,
    SkillGapRunRead,
    SkillGapRunSummaryRead,
    WorkerSkillGapCriterionRead,
    WorkerSkillGapNosGroupRead,
    WorkerSkillGapReportRead,
)
from app.modules.workers.models import WorkerProfile
from app.modules.workers.service import RequestContext


class SkillGapService:
    """Service layer for P18 rule-based skill-gap analysis, review, and worker reporting."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.assessment_repo = AssessmentRepository(db)
        self.assessor_repo = AssessorRepository(db)
        self.audit = AuditService(db)

    def _require_assigned_assessor_write(
        self, ctx: RequestContext, assignment: AssessmentAssignment
    ) -> None:
        # Admin is strictly read-only across all skill-gap review actions.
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
            raise ForbiddenError("Workers cannot view internal skill-gap review runs.")
        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
            raise ForbiddenError("You are not the assigned assessor for this assessment.")
        ensure_worker_access(
            self.db,
            actor=ctx.user,
            worker_user_id=assignment.worker.user_id,
            worker_id=assignment.worker_id,
        )

    def _load_run_full(self, run_id: int) -> SkillGapRun | None:
        stmt = (
            select(SkillGapRun)
            .where(SkillGapRun.id == run_id)
            .execution_options(populate_existing=True)
            .options(
                selectinload(SkillGapRun.assignment).selectinload(AssessmentAssignment.worker),
                selectinload(SkillGapRun.qualification),
                selectinload(SkillGapRun.qualification_version),
                selectinload(SkillGapRun.results).selectinload(SkillGapResult.criterion),
                selectinload(SkillGapRun.results).selectinload(SkillGapResult.nos),
            )
        )
        return self.db.scalar(stmt)

    def _build_gap_input(self, assignment: AssessmentAssignment) -> GapAnalysisInput:
        q_ver = self.db.scalar(
            select(QualificationVersion)
            .where(QualificationVersion.id == assignment.qualification_version_id)
            .execution_options(populate_existing=True)
            .options(
                selectinload(QualificationVersion.qualification),
                selectinload(QualificationVersion.nos_items)
                .selectinload(QualificationNOS.criteria)
                .selectinload(PerformanceCriterion.rubric)
                .selectinload(Rubric.levels),
            )
        )
        if q_ver is None:
            raise NotFoundError("Pinned qualification version not found.")

        criteria_inputs: list[GapCriterionInput] = []
        for nos in sorted(q_ver.nos_items, key=lambda n: (n.sort_order, n.id)):
            for c in sorted(nos.criteria, key=lambda cr: (cr.sort_order, cr.id)):
                levels = tuple(
                    GapRubricLevelInput(
                        level_id=lvl.id,
                        label=lvl.label,
                        score_value=lvl.score_value,
                        outcome_value=lvl.outcome_value,
                        sort_order=lvl.sort_order,
                    )
                    for lvl in (c.rubric.levels if c.rubric else [])
                )
                criteria_inputs.append(
                    GapCriterionInput(
                        criterion_id=c.id,
                        criterion_code=c.criterion_code,
                        description=c.description,
                        nos_id=nos.id,
                        nos_code=nos.nos_code,
                        nos_title=nos.title,
                        scoring_type=c.scoring_type,
                        max_score=c.max_score,
                        required_level=c.required_level,
                        mandatory=c.mandatory,
                        safety_critical=c.safety_critical,
                        allowed_outcomes=tuple(c.allowed_outcomes or ()),
                        rubric_levels=levels,
                        sort_order=c.sort_order,
                    )
                )

        # Explicitly NEVER reads scoring_flags (P17).
        res_rows = self.db.scalars(
            select(AssessmentResult).where(AssessmentResult.assignment_id == assignment.id)
        ).all()
        results_by_criterion = {
            r.criterion_id: GapResultInput(
                criterion_id=r.criterion_id,
                score=r.score,
                outcome=r.outcome,
                observation=r.observation,
                needs_more_evidence=r.needs_more_evidence,
            )
            for r in res_rows
        }

        ev_rows = self.db.execute(
            select(Evidence.id, Evidence.criterion_id, Evidence.status).where(
                Evidence.assignment_id == assignment.id
            )
        ).all()
        ev_grouped: dict[int, list[tuple[int, str]]] = defaultdict(list)
        for ev_id, crit_id, ev_status in ev_rows:
            if crit_id is not None:
                ev_grouped[int(crit_id)].append((int(ev_id), str(ev_status)))
        evidence_by_criterion: dict[int, GapEvidenceSummaryInput] = {
            cid: summarize_evidence_statuses(pairs) for cid, pairs in ev_grouped.items()
        }

        return GapAnalysisInput(
            qualification_version_id=q_ver.id,
            qualification_version=q_ver.version,
            qualification_code=q_ver.qualification.code,
            qualification_title=q_ver.qualification.title,
            criteria=tuple(criteria_inputs),
            results_by_criterion=results_by_criterion,
            evidence_by_criterion=evidence_by_criterion,
        )

    def _to_run_read(self, run: SkillGapRun) -> SkillGapRunRead:
        result_reads: list[SkillGapResultRead] = []
        critical_items: list[SkillGapCriticalItemRead] = []
        nos_meta: dict[int, tuple[str, str]] = {}
        nos_counts: dict[int, dict[str, int]] = defaultdict(
            lambda: {
                "total": 0,
                "DEMONSTRATED": 0,
                "PARTIALLY_DEMONSTRATED": 0,
                "GAP_IDENTIFIED": 0,
                "PENDING_VERIFICATION": 0,
            }
        )

        ordered_rows = sorted(run.results, key=lambda r: (r.nos_id, r.sort_order, r.id))
        for row in ordered_rows:
            status_lit = cast(GapCriterionStatus, row.status)
            result_reads.append(
                SkillGapResultRead(
                    id=row.id,
                    run_id=row.run_id,
                    criterion_id=row.criterion_id,
                    criterion_code=row.criterion.criterion_code,
                    criterion_description=row.criterion.description,
                    nos_id=row.nos_id,
                    nos_code=row.nos.nos_code,
                    nos_title=row.nos.title,
                    scoring_type=row.criterion.scoring_type,
                    status=status_lit,
                    is_mandatory=row.is_mandatory,
                    is_safety_critical=row.is_safety_critical,
                    critical=row.critical,
                    critical_reason=row.critical_reason,
                    data_quality_warning=row.data_quality_warning,
                    required_level=row.required_level,
                    assessed_score=row.assessed_score,
                    assessed_outcome=row.assessed_outcome,
                    rubric_level_label=row.rubric_level_label,
                    verified_evidence_ids=[int(x) for x in (row.verified_evidence_ids or [])],
                    worker_reason_code=row.worker_reason_code,
                    explanation=row.explanation,
                )
            )
            if row.critical and row.critical_reason:
                critical_items.append(
                    SkillGapCriticalItemRead(
                        criterion_id=row.criterion_id,
                        criterion_code=row.criterion.criterion_code,
                        nos_code=row.nos.nos_code,
                        status=status_lit,
                        is_mandatory=row.is_mandatory,
                        is_safety_critical=row.is_safety_critical,
                        critical_reason=row.critical_reason,
                    )
                )
            nos_meta[row.nos_id] = (row.nos.nos_code, row.nos.title)
            nc = nos_counts[row.nos_id]
            nc["total"] += 1
            nc[row.status] += 1

        nos_summaries = [
            SkillGapNosSummaryRead(
                nos_id=nid,
                nos_code=nos_meta[nid][0],
                nos_title=nos_meta[nid][1],
                total_criteria=nos_counts[nid]["total"],
                demonstrated_count=nos_counts[nid]["DEMONSTRATED"],
                partially_demonstrated_count=nos_counts[nid]["PARTIALLY_DEMONSTRATED"],
                gap_identified_count=nos_counts[nid]["GAP_IDENTIFIED"],
                pending_verification_count=nos_counts[nid]["PENDING_VERIFICATION"],
            )
            for nid in nos_meta
        ]

        return SkillGapRunRead(
            id=run.id,
            assignment_id=run.assignment_id,
            assignment_status=run.assignment.status,
            worker_id=run.worker_id,
            qualification_id=run.qualification_id,
            qualification_version_id=run.qualification_version_id,
            qualification_version=run.qualification_version.version,
            qualification_code=run.qualification.code,
            qualification_title=run.qualification.title,
            run_number=run.run_number,
            status=cast(GapRunStatus, run.status),
            engine_version=run.engine_version,
            input_fingerprint=run.input_fingerprint,
            generated_by=run.generated_by,
            generated_at=run.generated_at,
            approved_by=run.approved_by,
            approved_at=run.approved_at,
            approval_comment=run.approval_comment,
            acknowledge_pending=run.acknowledge_pending,
            returned_by=run.returned_by,
            returned_at=run.returned_at,
            return_comment=run.return_comment,
            summary=SkillGapRunSummaryRead(
                total_criteria=run.total_criteria,
                demonstrated_count=run.demonstrated_count,
                partially_demonstrated_count=run.partially_demonstrated_count,
                gap_identified_count=run.gap_identified_count,
                pending_verification_count=run.pending_verification_count,
                data_quality_warning_count=run.data_quality_warning_count,
                critical_items=critical_items,
                nos_summaries=nos_summaries,
            ),
            results=result_reads,
            disclaimer=NON_CERTIFYING_DISCLAIMER,
        )

    def _to_run_meta(self, run: SkillGapRun) -> SkillGapRunMetaRead:
        return SkillGapRunMetaRead(
            id=run.id,
            assignment_id=run.assignment_id,
            run_number=run.run_number,
            status=cast(GapRunStatus, run.status),
            engine_version=run.engine_version,
            input_fingerprint=run.input_fingerprint,
            total_criteria=run.total_criteria,
            demonstrated_count=run.demonstrated_count,
            partially_demonstrated_count=run.partially_demonstrated_count,
            gap_identified_count=run.gap_identified_count,
            pending_verification_count=run.pending_verification_count,
            data_quality_warning_count=run.data_quality_warning_count,
            generated_at=run.generated_at,
            approved_at=run.approved_at,
            returned_at=run.returned_at,
        )

    def analyze_assignment(self, ctx: RequestContext, assignment_id: int) -> SkillGapRunRead:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError(
                "Only the assigned assessor can run rule-based skill-gap analysis."
            )

        # Lock assignment row to prevent duplicate concurrent draft creation.
        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == assignment_id)
            .execution_options(populate_existing=True)
            .options(selectinload(AssessmentAssignment.worker))
            .with_for_update()
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_write(ctx, assignment)

        # Allowed ONLY in SUBMITTED_BY_ASSESSOR or UNDER_REVIEW (never after GAP_ANALYSIS_DONE).
        if assignment.status not in ("SUBMITTED_BY_ASSESSOR", "UNDER_REVIEW"):
            raise ConflictError(
                "Skill-gap analysis can only run while the assessment is "
                f"SUBMITTED_BY_ASSESSOR or UNDER_REVIEW (current status: {assignment.status})."
            )

        existing_approved = self.db.scalar(
            select(SkillGapRun.id).where(
                SkillGapRun.assignment_id == assignment.id,
                SkillGapRun.status == "APPROVED",
            )
        )
        if existing_approved is not None:
            raise ConflictError(
                "An approved skill-gap run already exists for this assignment; "
                "changes require a later correction or reassessment workflow."
            )

        gap_input = self._build_gap_input(assignment)
        with track_ai_call("skill_gap", db=self.db):
            output = detect_skill_gaps(gap_input)

        existing_runs = self.db.scalars(
            select(SkillGapRun)
            .where(SkillGapRun.assignment_id == assignment.id)
            .execution_options(populate_existing=True)
            .order_by(SkillGapRun.run_number.desc(), SkillGapRun.id.desc())
        ).all()

        latest = existing_runs[0] if existing_runs else None
        now = datetime.now(UTC)

        # Unchanged inputs return the existing active DRAFT run without inserting a duplicate.
        if (
            latest is not None
            and latest.status == "DRAFT"
            and latest.input_fingerprint == output.input_fingerprint
        ):
            if assignment.status == "SUBMITTED_BY_ASSESSOR":
                assert_valid_transition(assignment.status, "UNDER_REVIEW")
                assignment.status = "UNDER_REVIEW"
                assignment.updated_at = now
                self.assessment_repo.add_history(
                    AssessmentStatusHistory(
                        assignment_id=assignment.id,
                        from_status="SUBMITTED_BY_ASSESSOR",
                        to_status="UNDER_REVIEW",
                        actor_id=ctx.user.id,
                        reason="Assessment moved under review for rule-based skill-gap check",
                        at=now,
                    )
                )
                self.db.commit()
            loaded_existing = self._load_run_full(latest.id)
            assert loaded_existing is not None
            return self._to_run_read(loaded_existing)

        # Supersede any prior DRAFT runs (never delete; RETURNED runs stay RETURNED).
        for prev in existing_runs:
            if prev.status == "DRAFT":
                prev.status = "SUPERSEDED"

        next_run_number = (latest.run_number + 1) if latest is not None else 1
        new_run = SkillGapRun(
            assignment_id=assignment.id,
            worker_id=assignment.worker_id,
            qualification_id=assignment.qualification_id,
            qualification_version_id=assignment.qualification_version_id,
            run_number=next_run_number,
            status="DRAFT",
            engine_version=output.engine_version,
            input_fingerprint=output.input_fingerprint,
            total_criteria=output.total_criteria,
            demonstrated_count=output.demonstrated_count,
            partially_demonstrated_count=output.partially_demonstrated_count,
            gap_identified_count=output.gap_identified_count,
            pending_verification_count=output.pending_verification_count,
            data_quality_warning_count=output.data_quality_warning_count,
            generated_by=ctx.user.id,
            generated_at=now,
        )
        self.db.add(new_run)
        self.db.flush()

        for item in output.results:
            self.db.add(
                SkillGapResult(
                    run_id=new_run.id,
                    assignment_id=assignment.id,
                    criterion_id=item.criterion_id,
                    nos_id=item.nos_id,
                    status=item.status,
                    is_mandatory=item.is_mandatory,
                    is_safety_critical=item.is_safety_critical,
                    critical=item.critical,
                    critical_reason=item.critical_reason,
                    data_quality_warning=item.data_quality_warning,
                    required_level=item.required_level,
                    assessed_score=item.assessed_score,
                    assessed_outcome=item.assessed_outcome,
                    rubric_level_label=item.rubric_level_label,
                    verified_evidence_ids=list(item.verified_evidence_ids),
                    worker_reason_code=item.worker_reason_code,
                    explanation=item.explanation,
                    sort_order=item.sort_order,
                    created_at=now,
                )
            )

        if assignment.status == "SUBMITTED_BY_ASSESSOR":
            assert_valid_transition(assignment.status, "UNDER_REVIEW")
            assignment.status = "UNDER_REVIEW"
            assignment.updated_at = now
            self.assessment_repo.add_history(
                AssessmentStatusHistory(
                    assignment_id=assignment.id,
                    from_status="SUBMITTED_BY_ASSESSOR",
                    to_status="UNDER_REVIEW",
                    actor_id=ctx.user.id,
                    reason="Rule-based skill-gap analysis generated",
                    at=now,
                )
            )

        self.audit.log(
            actor_id=ctx.user.id,
            action="SKILL_GAP_ANALYSIS_RUN",
            entity="skill_gap_run",
            entity_id=new_run.id,
            new={
                "assignment_id": assignment.id,
                "run_number": new_run.run_number,
                "total_criteria": output.total_criteria,
                "demonstrated_count": output.demonstrated_count,
                "partially_demonstrated_count": output.partially_demonstrated_count,
                "gap_identified_count": output.gap_identified_count,
                "pending_verification_count": output.pending_verification_count,
                "critical_count": len(output.critical_items),
                "data_quality_warning_count": output.data_quality_warning_count,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        loaded = self._load_run_full(new_run.id)
        assert loaded is not None
        return self._to_run_read(loaded)

    def get_run(self, ctx: RequestContext, run_id: int) -> SkillGapRunRead:
        run = self._load_run_full(run_id)
        if run is None:
            raise NotFoundError("Skill-gap run not found.")
        self._require_assessor_or_admin_read(ctx, run.assignment)
        return self._to_run_read(run)

    def list_for_assignment(
        self, ctx: RequestContext, assignment_id: int
    ) -> AssessmentSkillGapsResponse:
        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == assignment_id)
            .options(
                selectinload(AssessmentAssignment.worker),
                selectinload(AssessmentAssignment.qualification),
                selectinload(AssessmentAssignment.qualification_version),
            )
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assessor_or_admin_read(ctx, assignment)

        runs = self.db.scalars(
            select(SkillGapRun)
            .where(SkillGapRun.assignment_id == assignment.id)
            .order_by(SkillGapRun.run_number.desc(), SkillGapRun.id.desc())
        ).all()

        latest_read: SkillGapRunRead | None = None
        if runs:
            full = self._load_run_full(runs[0].id)
            if full is not None:
                latest_read = self._to_run_read(full)

        return AssessmentSkillGapsResponse(
            assignment_id=assignment.id,
            assignment_status=assignment.status,
            qualification_code=assignment.qualification.code,
            qualification_title=assignment.qualification.title,
            qualification_version=assignment.qualification_version.version,
            latest_run=latest_read,
            runs=[self._to_run_meta(r) for r in runs],
        )

    def approve_run(
        self,
        ctx: RequestContext,
        run_id: int,
        payload: ApproveSkillGapRunRequest,
    ) -> SkillGapRunRead:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can approve a skill-gap run.")

        locked_run = self.db.scalar(
            select(SkillGapRun)
            .where(SkillGapRun.id == run_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if locked_run is None:
            raise NotFoundError("Skill-gap run not found.")

        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == locked_run.assignment_id)
            .execution_options(populate_existing=True)
            .options(selectinload(AssessmentAssignment.worker))
            .with_for_update()
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_write(ctx, assignment)

        # Idempotent replay if this run is already APPROVED.
        if locked_run.status == "APPROVED":
            loaded_approved = self._load_run_full(locked_run.id)
            assert loaded_approved is not None
            return self._to_run_read(loaded_approved)

        if locked_run.status != "DRAFT":
            raise ConflictError(
                f"Only DRAFT skill-gap runs can be approved (current status: {locked_run.status})."
            )

        if assignment.status not in ("SUBMITTED_BY_ASSESSOR", "UNDER_REVIEW"):
            raise ConflictError(
                "Skill-gap run cannot be approved while assignment is in status "
                f"'{assignment.status}'."
            )

        existing_approved = self.db.scalar(
            select(SkillGapRun.id).where(
                SkillGapRun.assignment_id == assignment.id,
                SkillGapRun.status == "APPROVED",
            )
        )
        if existing_approved is not None:
            raise ConflictError(
                "Another approved skill-gap run already exists for this assignment."
            )

        run_results = self.db.scalars(
            select(SkillGapResult)
            .where(SkillGapResult.run_id == locked_run.id)
            .options(selectinload(SkillGapResult.criterion))
            .order_by(SkillGapResult.sort_order.asc(), SkillGapResult.id.asc())
        ).all()
        pending_rows = [r for r in run_results if r.status == "PENDING_VERIFICATION"]
        clean_comment = (payload.comment or "").strip()

        if pending_rows:
            if not payload.acknowledge_pending:
                raise AppError(
                    status_code=409,
                    code="PENDING_VERIFICATION_ITEMS",
                    message=(
                        "Skill-gap run still has PENDING_VERIFICATION items. Set "
                        "acknowledge_pending=true with a comment to approve anyway."
                    ),
                    details={
                        "pending_criteria": [
                            {
                                "criterion_id": r.criterion_id,
                                "criterion_code": r.criterion.criterion_code,
                            }
                            for r in pending_rows
                        ]
                    },
                )
            if len(clean_comment) < 3:
                raise AppError(
                    status_code=422,
                    code="VALIDATION_ERROR",
                    message=(
                        "Provide an approval comment (at least 3 characters) when approving "
                        "with pending verification items."
                    ),
                )

        now = datetime.now(UTC)
        if assignment.status == "SUBMITTED_BY_ASSESSOR":
            assert_valid_transition(assignment.status, "UNDER_REVIEW")
            assignment.status = "UNDER_REVIEW"
            self.assessment_repo.add_history(
                AssessmentStatusHistory(
                    assignment_id=assignment.id,
                    from_status="SUBMITTED_BY_ASSESSOR",
                    to_status="UNDER_REVIEW",
                    actor_id=ctx.user.id,
                    reason="Moved under review during skill-gap approval",
                    at=now,
                )
            )

        assert_valid_transition(assignment.status, "GAP_ANALYSIS_DONE")
        assignment.status = "GAP_ANALYSIS_DONE"
        assignment.updated_at = now
        self.assessment_repo.add_history(
            AssessmentStatusHistory(
                assignment_id=assignment.id,
                from_status="UNDER_REVIEW",
                to_status="GAP_ANALYSIS_DONE",
                actor_id=ctx.user.id,
                reason="Rule-based skill-gap report approved by assessor",
                at=now,
            )
        )

        locked_run.status = "APPROVED"
        locked_run.approved_by = ctx.user.id
        locked_run.approved_at = now
        locked_run.approval_comment = clean_comment or None
        locked_run.acknowledge_pending = bool(payload.acknowledge_pending)

        # Audit entry records counts and criterion IDs only (never raw observations/PII).
        self.audit.log(
            actor_id=ctx.user.id,
            action="SKILL_GAP_RUN_APPROVED",
            entity="skill_gap_run",
            entity_id=locked_run.id,
            new={
                "assignment_id": assignment.id,
                "run_number": locked_run.run_number,
                "acknowledge_pending": bool(payload.acknowledge_pending),
                "pending_count": len(pending_rows),
                "pending_criterion_ids": [r.criterion_id for r in pending_rows],
                "demonstrated_count": locked_run.demonstrated_count,
                "partially_demonstrated_count": locked_run.partially_demonstrated_count,
                "gap_identified_count": locked_run.gap_identified_count,
            },
            ip=ctx.ip,
            device=ctx.device,
        )

        # Minimal number-free worker notification.
        from app.modules.notifications.service import NotificationService

        NotificationService(self.db).create_notification(
            user_id=assignment.worker.user_id,
            notification_type="SKILL_GAP_REPORT_READY",
            title="Skill summary available",
            body=(
                "Your competency and skill summary is ready to view in your worker portal. "
                + NON_CERTIFYING_DISCLAIMER
            ),
            entity_type="assessment_assignment",
            entity_id=str(assignment.id),
            created_at=now,
        )

        self.db.commit()
        loaded = self._load_run_full(locked_run.id)
        assert loaded is not None
        return self._to_run_read(loaded)

    def return_run(
        self,
        ctx: RequestContext,
        run_id: int,
        payload: ReturnSkillGapRunRequest,
    ) -> SkillGapRunRead:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can return a skill-gap run.")

        locked_run = self.db.scalar(
            select(SkillGapRun)
            .where(SkillGapRun.id == run_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if locked_run is None:
            raise NotFoundError("Skill-gap run not found.")

        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == locked_run.assignment_id)
            .execution_options(populate_existing=True)
            .options(selectinload(AssessmentAssignment.worker))
            .with_for_update()
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_write(ctx, assignment)

        if locked_run.status != "DRAFT":
            raise ConflictError(
                f"Only DRAFT skill-gap runs can be returned (current status: {locked_run.status})."
            )
        if assignment.status not in ("SUBMITTED_BY_ASSESSOR", "UNDER_REVIEW"):
            raise ConflictError(
                f"Cannot return skill-gap run when assignment is '{assignment.status}'."
            )

        now = datetime.now(UTC)
        if assignment.status == "SUBMITTED_BY_ASSESSOR":
            assert_valid_transition(assignment.status, "UNDER_REVIEW")
            assignment.status = "UNDER_REVIEW"
            assignment.updated_at = now
            self.assessment_repo.add_history(
                AssessmentStatusHistory(
                    assignment_id=assignment.id,
                    from_status="SUBMITTED_BY_ASSESSOR",
                    to_status="UNDER_REVIEW",
                    actor_id=ctx.user.id,
                    reason="Returned for evidence verification review",
                    at=now,
                )
            )

        clean_comment = (payload.comment or "").strip()
        locked_run.status = "RETURNED"
        locked_run.returned_by = ctx.user.id
        locked_run.returned_at = now
        locked_run.return_comment = clean_comment or None

        self.audit.log(
            actor_id=ctx.user.id,
            action="SKILL_GAP_RUN_RETURNED",
            entity="skill_gap_run",
            entity_id=locked_run.id,
            new={
                "assignment_id": assignment.id,
                "run_number": locked_run.run_number,
                "pending_count": locked_run.pending_verification_count,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        loaded = self._load_run_full(locked_run.id)
        assert loaded is not None
        return self._to_run_read(loaded)

    def list_for_worker(self, ctx: RequestContext) -> list[WorkerSkillGapReportRead]:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Only workers can access their personal skill-gap reports.")

        profile = self.db.scalar(
            select(WorkerProfile).where(WorkerProfile.user_id == ctx.user.id)
        )
        if profile is None:
            raise NotFoundError("Worker profile not found.")

        approved_runs = self.db.scalars(
            select(SkillGapRun)
            .where(
                SkillGapRun.worker_id == profile.id,
                SkillGapRun.status == "APPROVED",
            )
            .options(
                selectinload(SkillGapRun.qualification),
                selectinload(SkillGapRun.results).selectinload(SkillGapResult.criterion),
                selectinload(SkillGapRun.results).selectinload(SkillGapResult.nos),
            )
            .order_by(SkillGapRun.approved_at.desc(), SkillGapRun.id.desc())
        ).all()

        reports: list[WorkerSkillGapReportRead] = []
        for run in approved_runs:
            nos_order: list[int] = []
            nos_titles: dict[int, str] = {}
            nos_items: dict[int, list[WorkerSkillGapCriterionRead]] = defaultdict(list)

            ordered = sorted(run.results, key=lambda r: (r.nos_id, r.sort_order, r.id))
            for r in ordered:
                if r.nos_id not in nos_titles:
                    nos_order.append(r.nos_id)
                    nos_titles[r.nos_id] = r.nos.title

                status_lit = cast(GapCriterionStatus, r.status)
                nos_items[r.nos_id].append(
                    WorkerSkillGapCriterionRead(
                        criterion_id=r.criterion_id,
                        criterion_description=r.criterion.description,
                        status=status_lit,
                        status_label=get_worker_status_label(r.status),
                        is_required_item=bool(r.is_mandatory or r.is_safety_critical),
                        worker_reason=get_worker_reason_text(r.worker_reason_code),
                    )
                )

            reports.append(
                WorkerSkillGapReportRead(
                    assignment_id=run.assignment_id,
                    qualification_title=run.qualification.title,
                    approved_at=run.approved_at or run.generated_at,
                    disclaimer=NON_CERTIFYING_DISCLAIMER,
                    nos_groups=[
                        WorkerSkillGapNosGroupRead(
                            nos_id=nid,
                            nos_title=nos_titles[nid],
                            items=nos_items[nid],
                        )
                        for nid in nos_order
                    ],
                )
            )
        return reports
