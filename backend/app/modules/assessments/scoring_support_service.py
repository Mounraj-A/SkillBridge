"""
Service layer for P17 AI-assisted scoring support.

Architecture & Guarantees:
1. Automated checks (Group B) read ONLY data already visible to the assigned assessor on
   the assignment, use NO external model and ZERO network calls, and require active candidate
   AI consent ("automated review of assessment notes").
2. Read-only isolation: `_load_readonly_snapshot` executes inside its own dedicated DB
   session/connection whose FIRST SQL statement is `SET TRANSACTION READ ONLY`, returning
   plain dataclasses. The subsequent write transaction locks `assessment_assignments`
   (`SELECT ... FOR UPDATE`) and mutates ONLY `scoring_flags` and `audit_logs`.
3. Flags are purely advisory (`These are automated suggestions to help you review. You decide
   the result.`) and NEVER block saving scores, submitting assessments, or verifying evidence.
"""

from datetime import UTC, datetime, timedelta
from typing import Literal, cast

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.ai.scoring_support.rules import (
    ALL_FLAG_TYPES,
    AUTOMATED_FLAG_TYPES,
    SCORING_SUPPORT_ENGINE_VERSION,
    WORKFLOW_FLAG_TYPES,
    AssignmentAnalysisSnapshot,
    CandidateScoringFlag,
    CriterionSnapshot,
    EvidenceSnapshot,
    ObservationSnapshot,
    ResultSnapshot,
    RubricLevelSnapshot,
    analyze_assignment_snapshot,
)
from app.core.config import settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.rbac import ensure_worker_access
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessorObservation,
    ScoringFlag,
)
from app.modules.assessments.repository import AssessmentRepository
from app.modules.assessments.scoring_schemas import (
    ScoringAnalysisResponse,
    ScoringFlagDismissRequest,
    ScoringFlagListResponse,
    ScoringFlagRead,
)
from app.modules.assessors.repository import AssessorRepository
from app.modules.audit.service import AuditService
from app.modules.evidence.models import Evidence
from app.modules.governance.ai_logging import track_ai_call
from app.modules.qualifications.models import PerformanceCriterion, QualificationNOS, Rubric
from app.modules.users.models import User
from app.modules.workers.models import Consent
from app.modules.workers.service import RequestContext

ADVISORY_DISCLAIMER = (
    "These are automated suggestions to help you review. You decide the result."
)

_SEVERITY_RANK = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _flag_group(flag_type: str) -> Literal["WORKFLOW", "AUTOMATED"]:
    return "WORKFLOW" if flag_type in WORKFLOW_FLAG_TYPES else "AUTOMATED"


class ScoringSupportService:
    """Read-isolated advisory scoring support analysis and assessor flag action service."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.assessment_repo = AssessmentRepository(db)
        self.assessor_repo = AssessorRepository(db)
        self.audit = AuditService(db)

    def _require_assigned_assessor_writable(
        self, ctx: RequestContext, assignment: AssessmentAssignment
    ) -> None:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can run or act on scoring flags.")
        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
            raise ForbiddenError("You are not the assigned assessor for this assessment.")
        if assignment.status not in ("IN_PROGRESS", "SUBMITTED_BY_ASSESSOR"):
            raise ConflictError(
                "Scoring support actions are only permitted while the assessment is "
                f"IN_PROGRESS or SUBMITTED_BY_ASSESSOR (current status: {assignment.status})."
            )
        ensure_worker_access(
            self.db,
            actor=ctx.user,
            worker_user_id=assignment.worker.user_id,
            worker_id=assignment.worker_id,
        )

    def _require_viewer_access(
        self, ctx: RequestContext, assignment: AssessmentAssignment
    ) -> None:
        if ctx.user.role == "WORKER":
            raise ForbiddenError("Workers cannot view scoring support flags.")
        if ctx.user.role == "ADMIN":
            return
        if ctx.user.role == "ASSESSOR":
            assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
            if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
                raise ForbiddenError("You are not the assigned assessor for this assessment.")
            if assignment.status in {"APPROVED", "REJECTED"}:
                cutoff = datetime.now(UTC) - timedelta(
                    days=settings.ASSESSOR_POST_COMPLETION_READ_DAYS
                )
                if _to_utc(assignment.updated_at) < cutoff:
                    raise ForbiddenError(
                        "Post-completion read-only window for this assessment has expired."
                    )
            ensure_worker_access(
                self.db,
                actor=ctx.user,
                worker_user_id=assignment.worker.user_id,
                worker_id=assignment.worker_id,
            )
            return
        raise ForbiddenError("Insufficient permissions to view scoring flags.")

    def _load_readonly_snapshot(self, assignment_id: int) -> AssignmentAnalysisSnapshot:
        """
        Execute the entire read phase inside an isolated ``SET TRANSACTION READ ONLY``
        session on the underlying engine, returning pure frozen dataclasses.
        """
        engine = self.db.get_bind()
        ro_session_maker = sessionmaker(
            bind=engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
        with ro_session_maker() as ro_db:
            ro_db.execute(text("SET TRANSACTION READ ONLY"))
            try:
                assn = ro_db.scalar(
                    select(AssessmentAssignment)
                    .where(AssessmentAssignment.id == assignment_id)
                    .options(selectinload(AssessmentAssignment.worker))
                )
                if assn is None:
                    raise NotFoundError("Assessment assignment not found.")

                worker_user_id = assn.worker.user_id if assn.worker is not None else 0
                latest_ai_consent = ro_db.scalar(
                    select(Consent)
                    .where(
                        Consent.user_id == worker_user_id,
                        Consent.consent_type == "AI",
                    )
                    .order_by(Consent.created_at.desc(), Consent.id.desc())
                    .limit(1)
                )
                ai_consent_granted = bool(
                    latest_ai_consent is not None and latest_ai_consent.granted
                )

                nos_rows = list(
                    ro_db.scalars(
                        select(QualificationNOS)
                        .where(QualificationNOS.version_id == assn.qualification_version_id)
                        .options(
                            selectinload(QualificationNOS.criteria)
                            .selectinload(PerformanceCriterion.rubric)
                            .selectinload(Rubric.levels)
                        )
                        .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
                    ).all()
                )
                criteria_snaps: list[CriterionSnapshot] = []
                for nos in nos_rows:
                    for c in sorted(nos.criteria, key=lambda item: (item.sort_order, item.id)):
                        rub_levels: tuple[RubricLevelSnapshot, ...] = ()
                        if c.rubric is not None:
                            rub_levels = tuple(
                                RubricLevelSnapshot(
                                    label=lvl.label,
                                    score_value=lvl.score_value,
                                    outcome_value=lvl.outcome_value,
                                    description=lvl.description,
                                    sort_order=lvl.sort_order,
                                )
                                for lvl in sorted(
                                    c.rubric.levels, key=lambda item: (item.sort_order, item.id)
                                )
                            )
                        criteria_snaps.append(
                            CriterionSnapshot(
                                criterion_id=c.id,
                                criterion_code=c.criterion_code,
                                nos_code=nos.nos_code,
                                description=c.description,
                                scoring_type=c.scoring_type,
                                max_score=c.max_score,
                                required_level=c.required_level,
                                mandatory=c.mandatory,
                                safety_critical=c.safety_critical,
                                allowed_outcomes=tuple(c.allowed_outcomes or ()),
                                sort_order=c.sort_order,
                                rubric_id=c.rubric.id if c.rubric is not None else None,
                                rubric_title=c.rubric.title if c.rubric is not None else None,
                                rubric_levels=rub_levels,
                            )
                        )

                results = list(
                    ro_db.scalars(
                        select(AssessmentResult).where(
                            AssessmentResult.assignment_id == assignment_id
                        )
                    ).all()
                )
                results_by_crit = {
                    r.criterion_id: ResultSnapshot(
                        criterion_id=r.criterion_id,
                        score=r.score,
                        outcome=r.outcome,
                        observation=r.observation,
                        is_borderline=r.is_borderline,
                        needs_more_evidence=r.needs_more_evidence,
                        client_id=str(r.client_id) if r.client_id else None,
                        device_id=r.device_id,
                        created_at=r.created_at,
                    )
                    for r in results
                }

                observations = list(
                    ro_db.scalars(
                        select(AssessorObservation)
                        .where(
                            AssessorObservation.assignment_id == assignment_id,
                            AssessorObservation.criterion_id.is_not(None),
                        )
                        .order_by(
                            AssessorObservation.created_at.asc(),
                            AssessorObservation.id.asc(),
                        )
                    ).all()
                )
                obs_by_crit: dict[int, list[ObservationSnapshot]] = {}
                for obs in observations:
                    if obs.criterion_id is not None:
                        obs_by_crit.setdefault(obs.criterion_id, []).append(
                            ObservationSnapshot(criterion_id=obs.criterion_id, text=obs.text)
                        )

                evidences = list(
                    ro_db.scalars(
                        select(Evidence).where(Evidence.assignment_id == assignment_id)
                    ).all()
                )
                ev_by_crit: dict[int, list[EvidenceSnapshot]] = {}
                for ev in evidences:
                    ev_by_crit.setdefault(ev.criterion_id, []).append(
                        EvidenceSnapshot(
                            evidence_id=ev.id,
                            criterion_id=ev.criterion_id,
                            status=ev.status,
                        )
                    )

                return AssignmentAnalysisSnapshot(
                    assignment_id=assn.id,
                    assignment_status=assn.status,
                    qualification_version_id=assn.qualification_version_id,
                    worker_user_id=worker_user_id,
                    ai_consent_granted=ai_consent_granted,
                    criteria=tuple(criteria_snaps),
                    results_by_criterion=results_by_crit,
                    observations_by_criterion={
                        k: tuple(v) for k, v in obs_by_crit.items()
                    },
                    evidence_by_criterion={
                        k: tuple(v) for k, v in ev_by_crit.items()
                    },
                )
            finally:
                ro_db.rollback()

    def _hydrate_flags(
        self,
        flags: list[ScoringFlag],
        *,
        assignment_version_id: int,
    ) -> list[ScoringFlagRead]:
        nos_rows = list(
            self.db.scalars(
                select(QualificationNOS)
                .where(QualificationNOS.version_id == assignment_version_id)
                .options(selectinload(QualificationNOS.criteria))
                .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
            ).all()
        )
        crit_order: dict[int, tuple[int, int, str]] = {}
        seq = 0
        for nos in nos_rows:
            for c in sorted(nos.criteria, key=lambda x: (x.sort_order, x.id)):
                crit_order[c.id] = (seq, c.id, c.criterion_code)
                seq += 1

        actor_ids = {f.acted_by for f in flags if f.acted_by is not None}
        actor_names: dict[int, str] = {}
        if actor_ids:
            rows = self.db.execute(
                select(User.id, User.name).where(User.id.in_(list(actor_ids)))
            ).all()
            actor_names = {int(r[0]): str(r[1]) for r in rows}

        sorted_flags = sorted(
            flags,
            key=lambda f: (
                _SEVERITY_RANK.get(f.severity, 99),
                crit_order.get(f.criterion_id or -1, (999999, 999999, ""))[0],
                f.flag_type,
                f.id,
            ),
        )
        out: list[ScoringFlagRead] = []
        for f in sorted_flags:
            crit_code = crit_order[f.criterion_id][2] if f.criterion_id in crit_order else None
            out.append(
                ScoringFlagRead(
                    id=f.id,
                    assignment_id=f.assignment_id,
                    criterion_id=f.criterion_id,
                    criterion_code=crit_code,
                    flag_type=f.flag_type,
                    group=_flag_group(f.flag_type),
                    severity=cast(Literal["HIGH", "MEDIUM", "LOW"], f.severity),
                    explanation=f.explanation,
                    evidence_ids=[int(x) for x in (f.evidence_ids or [])],
                    confidence=f.confidence,
                    input_fingerprint=f.input_fingerprint,
                    engine_version=f.engine_version,
                    status=cast(
                        Literal["OPEN", "ACKNOWLEDGED", "DISMISSED", "RESOLVED"],
                        f.status,
                    ),
                    resolution_reason=f.resolution_reason,
                    acted_by=f.acted_by,
                    acted_by_name=actor_names.get(f.acted_by) if f.acted_by else None,
                    acted_at=f.acted_at,
                    created_at=f.created_at,
                    updated_at=f.updated_at,
                )
            )
        return out

    def analyze_assignment(
        self, ctx: RequestContext, assignment_id: int
    ) -> ScoringAnalysisResponse:
        # Step 1: validate permissions first, then load snapshot in read-only transaction.
        assn_check = self.assessment_repo.get_by_id(assignment_id)
        if assn_check is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_writable(ctx, assn_check)

        with track_ai_call("scoring_support", db=self.db):
            snapshot = self._load_readonly_snapshot(assignment_id)
            engine_ver = (
                settings.SCORING_SUPPORT_ENGINE_VERSION or SCORING_SUPPORT_ENGINE_VERSION
            )
            analysis = analyze_assignment_snapshot(
                snapshot,
                min_identical_criteria=settings.SCORING_PATTERN_MIN_CRITERIA,
                min_interval_seconds=settings.SCORING_PATTERN_MIN_INTERVAL_SEC,
                engine_version=engine_ver,
            )

        # Step 2: lock assignment row in write transaction & upsert ONLY scoring_flags + audit_logs.
        locked_assignment = self.assessment_repo.get_by_id_for_update(assignment_id)
        if locked_assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_writable(ctx, locked_assignment)

        now = datetime.now(UTC)
        candidates: list[CandidateScoringFlag] = [
            *analysis.workflow_flags,
            *analysis.automated_flags,
        ]
        candidate_keys = {(c.criterion_id, c.flag_type) for c in candidates}

        existing_rows = list(
            self.db.scalars(
                select(ScoringFlag)
                .where(ScoringFlag.assignment_id == assignment_id)
                .with_for_update(of=ScoringFlag)
            ).all()
        )
        existing_by_key = {(r.criterion_id, r.flag_type): r for r in existing_rows}

        opened_count = 0
        unchanged_count = 0
        resolved_count = 0

        for cand in candidates:
            existing = existing_by_key.get((cand.criterion_id, cand.flag_type))
            if existing is None:
                next_status = "OPEN"
                next_reason: str | None = None
                next_acted_by: int | None = None
                next_acted_at: datetime | None = None
                opened_count += 1
            elif (
                existing.status == "RESOLVED"
                or existing.input_fingerprint != cand.input_fingerprint
            ):
                # Reopen to OPEN when resolved condition reappears or inputs meaningfully changed.
                next_status = "OPEN"
                next_reason = None
                next_acted_by = None
                next_acted_at = None
                opened_count += 1
            else:
                # Unchanged inputs preserve ACKNOWLEDGED / DISMISSED / OPEN status.
                next_status = existing.status
                next_reason = existing.resolution_reason
                next_acted_by = existing.acted_by
                next_acted_at = existing.acted_at
                unchanged_count += 1

            stmt = pg_insert(ScoringFlag).values(
                assignment_id=assignment_id,
                criterion_id=cand.criterion_id,
                flag_type=cand.flag_type,
                severity=cand.severity,
                explanation=cand.explanation,
                evidence_ids=list(cand.evidence_ids),
                confidence=cand.confidence,
                input_fingerprint=cand.input_fingerprint,
                engine_version=cand.engine_version,
                status=next_status,
                resolution_reason=next_reason,
                acted_by=next_acted_by,
                acted_at=next_acted_at,
                created_at=now,
                updated_at=now,
            )
            upsert_stmt = stmt.on_conflict_do_update(
                constraint="uq_scoring_flags_key",
                set_={
                    "severity": stmt.excluded.severity,
                    "explanation": stmt.excluded.explanation,
                    "evidence_ids": stmt.excluded.evidence_ids,
                    "confidence": stmt.excluded.confidence,
                    "input_fingerprint": stmt.excluded.input_fingerprint,
                    "engine_version": stmt.excluded.engine_version,
                    "status": next_status,
                    "resolution_reason": next_reason,
                    "acted_by": next_acted_by,
                    "acted_at": next_acted_at,
                    "updated_at": now,
                },
            )
            self.db.execute(upsert_stmt)

        # Conditions no longer active become RESOLVED (never deleted).
        for row in existing_rows:
            key = (row.criterion_id, row.flag_type)
            if key in candidate_keys:
                continue
            # Preserve group B dismissal history separately or resolve cleanly on revoked consent
            if row.flag_type in AUTOMATED_FLAG_TYPES and not snapshot.ai_consent_granted:
                if row.status != "RESOLVED":
                    row.status = "RESOLVED"
                    row.updated_at = now
                    resolved_count += 1
            elif row.status != "RESOLVED":
                row.status = "RESOLVED"
                row.updated_at = now
                resolved_count += 1

        self.db.flush()
        all_rows = list(
            self.db.scalars(
                select(ScoringFlag).where(ScoringFlag.assignment_id == assignment_id)
            ).all()
        )

        # Audit counts only — NEVER store personal data, notes, or scores in audit logs.
        self.audit.log(
            actor_id=ctx.user.id,
            action="SCORING_ANALYSIS_RUN",
            entity="assessment_assignment",
            entity_id=assignment_id,
            new={
                "engine_version": analysis.engine_version,
                "automated_status": analysis.automated_status,
                "workflow_flag_count": len(analysis.workflow_flags),
                "automated_flag_count": len(analysis.automated_flags),
                "opened_or_reopened": opened_count,
                "unchanged": unchanged_count,
                "resolved": resolved_count,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        # Return active non-resolved flags grouped by workflow vs automated.
        hydrated = self._hydrate_flags(
            all_rows,
            assignment_version_id=locked_assignment.qualification_version_id,
        )
        workflow_out = [
            f for f in hydrated if f.group == "WORKFLOW" and f.status != "RESOLVED"
        ]
        automated_out = (
            [f for f in hydrated if f.group == "AUTOMATED" and f.status != "RESOLVED"]
            if snapshot.ai_consent_granted
            else []
        )

        return ScoringAnalysisResponse(
            assignment_id=assignment_id,
            assignment_status=locked_assignment.status,
            engine_version=analysis.engine_version,
            automated_status=cast(
                Literal["COMPLETED", "CONSENT_REQUIRED"],
                analysis.automated_status,
            ),
            automated_error_code=(
                "CONSENT_REQUIRED" if not snapshot.ai_consent_granted else None
            ),
            automated_message=(
                "Active candidate AI consent is required for automated review of assessment notes "
                "and patterns. Workflow checks remain available."
                if not snapshot.ai_consent_granted
                else None
            ),
            ai_consent_granted=snapshot.ai_consent_granted,
            advisory_disclaimer=ADVISORY_DISCLAIMER,
            workflow_flags=workflow_out,
            automated_flags=automated_out,
            counts={
                "workflow_active": len(workflow_out),
                "automated_active": len(automated_out),
                "high_open": sum(
                    1
                    for f in (*workflow_out, *automated_out)
                    if f.severity == "HIGH" and f.status == "OPEN"
                ),
                "resolved_total": sum(1 for f in hydrated if f.status == "RESOLVED"),
            },
        )

    def list_flags(
        self,
        ctx: RequestContext,
        assignment_id: int,
        *,
        status: str | None = None,
        severity: str | None = None,
        criterion_id: int | None = None,
    ) -> ScoringFlagListResponse:
        assignment = self.assessment_repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_viewer_access(ctx, assignment)

        worker_user_id = assignment.worker.user_id if assignment.worker is not None else 0
        latest_ai = self.db.scalar(
            select(Consent)
            .where(Consent.user_id == worker_user_id, Consent.consent_type == "AI")
            .order_by(Consent.created_at.desc(), Consent.id.desc())
            .limit(1)
        )
        ai_consent_granted = bool(latest_ai is not None and latest_ai.granted)

        stmt = select(ScoringFlag).where(ScoringFlag.assignment_id == assignment_id)
        if status is not None:
            stmt = stmt.where(ScoringFlag.status == status)
        if severity is not None:
            stmt = stmt.where(ScoringFlag.severity == severity)
        if criterion_id is not None:
            stmt = stmt.where(ScoringFlag.criterion_id == criterion_id)
        if not ai_consent_granted:
            stmt = stmt.where(ScoringFlag.flag_type.in_(list(WORKFLOW_FLAG_TYPES)))

        rows = list(self.db.scalars(stmt).all())
        hydrated = self._hydrate_flags(
            rows, assignment_version_id=assignment.qualification_version_id
        )
        return ScoringFlagListResponse(
            assignment_id=assignment_id,
            ai_consent_granted=ai_consent_granted,
            automated_status="COMPLETED" if ai_consent_granted else "CONSENT_REQUIRED",
            advisory_disclaimer=ADVISORY_DISCLAIMER,
            items=hydrated,
        )

    def list_open_high_flags_for_checklist(
        self, assignment: AssessmentAssignment
    ) -> list[ScoringFlagRead]:
        """Internal assessor/admin checklist helper for OPEN HIGH flags (never for workers)."""
        rows = list(
            self.db.scalars(
                select(ScoringFlag).where(
                    ScoringFlag.assignment_id == assignment.id,
                    ScoringFlag.status == "OPEN",
                    ScoringFlag.severity == "HIGH",
                    ScoringFlag.flag_type.in_(list(ALL_FLAG_TYPES)),
                )
            ).all()
        )
        if not rows:
            return []
        return self._hydrate_flags(
            rows, assignment_version_id=assignment.qualification_version_id
        )

    def acknowledge_flag(self, ctx: RequestContext, flag_id: int) -> ScoringFlagRead:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can acknowledge scoring flags.")
        flag = self.db.scalar(
            select(ScoringFlag)
            .where(ScoringFlag.id == flag_id)
            .with_for_update(of=ScoringFlag)
        )
        if flag is None:
            raise NotFoundError("Scoring flag not found.")

        assignment = self.assessment_repo.get_by_id(flag.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_writable(ctx, assignment)

        if flag.status == "RESOLVED":
            raise ConflictError("Resolved scoring flags cannot be acknowledged.")
        if flag.status == "ACKNOWLEDGED":
            return self._hydrate_flags(
                [flag], assignment_version_id=assignment.qualification_version_id
            )[0]

        now = datetime.now(UTC)
        old_status = flag.status
        flag.status = "ACKNOWLEDGED"
        flag.resolution_reason = None
        flag.acted_by = ctx.user.id
        flag.acted_at = now
        flag.updated_at = now

        self.audit.log(
            actor_id=ctx.user.id,
            action="SCORING_FLAG_ACKNOWLEDGED",
            entity="scoring_flag",
            entity_id=flag.id,
            old={"status": old_status},
            new={
                "status": "ACKNOWLEDGED",
                "assignment_id": flag.assignment_id,
                "flag_type": flag.flag_type,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(flag)
        return self._hydrate_flags(
            [flag], assignment_version_id=assignment.qualification_version_id
        )[0]

    def dismiss_flag(
        self,
        ctx: RequestContext,
        flag_id: int,
        payload: ScoringFlagDismissRequest,
    ) -> ScoringFlagRead:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can dismiss scoring flags.")
        flag = self.db.scalar(
            select(ScoringFlag)
            .where(ScoringFlag.id == flag_id)
            .with_for_update(of=ScoringFlag)
        )
        if flag is None:
            raise NotFoundError("Scoring flag not found.")

        assignment = self.assessment_repo.get_by_id(flag.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_assigned_assessor_writable(ctx, assignment)

        if flag.status == "RESOLVED":
            raise ConflictError("Resolved scoring flags cannot be dismissed.")
        if flag.status == "DISMISSED" and (flag.resolution_reason or "") == payload.reason:
            return self._hydrate_flags(
                [flag], assignment_version_id=assignment.qualification_version_id
            )[0]

        now = datetime.now(UTC)
        old_status = flag.status
        flag.status = "DISMISSED"
        flag.resolution_reason = payload.reason
        flag.acted_by = ctx.user.id
        flag.acted_at = now
        flag.updated_at = now

        self.audit.log(
            actor_id=ctx.user.id,
            action="SCORING_FLAG_DISMISSED",
            entity="scoring_flag",
            entity_id=flag.id,
            old={"status": old_status},
            new={
                "status": "DISMISSED",
                "assignment_id": flag.assignment_id,
                "flag_type": flag.flag_type,
                "reason_length": len(payload.reason),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(flag)
        return self._hydrate_flags(
            [flag], assignment_version_id=assignment.qualification_version_id
        )[0]
