from __future__ import annotations

import hashlib
import logging
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.rbac import ensure_worker_access
from app.core.security import constant_time_compare, hash_token
from app.core.storage import ObjectStorage, get_object_storage
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessmentStatusHistory,
    AssessorObservation,
)
from app.modules.assessments.state_machine import assert_valid_transition
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.service import AuditService
from app.modules.evidence.models import Evidence, EvidenceVerification
from app.modules.qualifications.models import Qualification, QualificationVersion
from app.modules.quality.models import ReviewerAssignment
from app.modules.reports.models import (
    AssessmentReport,
    AwardingReviewerAssignment,
    ReportDecision,
    VerificationToken,
)
from app.modules.reports.pdf_renderer import render_report_pdf
from app.modules.reports.schemas import (
    AdminReportRowRead,
    AdminReviewerUserRead,
    AssessmentReportDetailRead,
    AssessmentReportSummaryRead,
    AssessmentReportsWorkspaceRead,
    AssignReviewerRequest,
    AwardingReviewerAssignmentRead,
    PdfStatus,
    PublicVerifyReportRead,
    ReportDecisionRead,
    ReportDecisionRequest,
    ReportDecisionValue,
    ReportDownloadUrlRead,
    ReportStatus,
    ReportSubmitRequest,
    ReviewerQueueItemRead,
    TokenRevokeResponse,
    WorkerReportItemRead,
)
from app.modules.reports.snapshot import (
    NEUTRAL_DECISION_PUBLIC_LABELS,
    NEUTRAL_DECISION_WORKER_LABELS,
    REPORT_DISCLAIMER,
    ReportCriterionInput,
    ReportEvidenceRefInput,
    ReportObservationInput,
    ReportSnapshotInput,
    ReportTrainingItemInput,
    apply_decision_to_snapshots,
    build_report_snapshots,
    sanitize_plain_text,
)
from app.modules.skillgap.models import SkillGapResult, SkillGapRun
from app.modules.training.models import (
    TrainingEnrolment,
    TrainingEnrolmentEvent,
    TrainingPlan,
    TrainingRecommendation,
)
from app.modules.users.models import User
from app.modules.workers.models import WorkerProfile
from app.modules.workers.service import RequestContext

logger = logging.getLogger("skillbridge.reports")

_DEFAULT_UNIFORM_VERIFY_ERR = "Verification record not found, expired, or revoked."


def _default_pdf_dispatcher(report_id: int) -> None:
    from app.workers.report_tasks import generate_report_pdf_task

    generate_report_pdf_task.delay(report_id)


class ReportService:
    """Official assessment reporting, approval decisions, signed downloads, and verification."""

    def __init__(
        self,
        db: Session,
        *,
        storage: ObjectStorage | None = None,
        pdf_dispatcher: Callable[[int], None] | None = None,
    ) -> None:
        self.db = db
        self.audit = AuditService(db)
        self._storage = storage
        self.pdf_dispatcher = pdf_dispatcher or _default_pdf_dispatcher

    @property
    def storage(self) -> ObjectStorage:
        if self._storage is None:
            self._storage = get_object_storage()
        return self._storage

    # ------------------------------------------------------------------
    # Access & Conflict-of-Interest helpers
    # ------------------------------------------------------------------

    def _get_assignment_or_404(
        self, assignment_id: int, *, lock: bool = False
    ) -> AssessmentAssignment:
        stmt = (
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == assignment_id)
            .options(
                selectinload(AssessmentAssignment.worker).selectinload(WorkerProfile.user),
                selectinload(AssessmentAssignment.assessor).selectinload(AssessorProfile.user),
                selectinload(AssessmentAssignment.qualification),
                selectinload(AssessmentAssignment.qualification_version),
            )
        )
        if lock:
            stmt = stmt.with_for_update()
        row = self.db.scalar(stmt)
        if row is None:
            raise NotFoundError("Assessment assignment not found")
        return row

    def _require_assigned_assessor(
        self, assignment: AssessmentAssignment, user_id: int
    ) -> None:
        assessor_user_id = assignment.assessor.user_id if assignment.assessor else None
        if assessor_user_id != user_id:
            raise ForbiddenError("You are not the assigned assessor for this assessment")

    def _check_coi_reason(
        self, assignment: AssessmentAssignment, reviewer_user_id: int
    ) -> str | None:
        """
        Evaluate configurable conflict-of-interest exclusions against `assignment`.
        Returns a descriptive reason string when a COI exists, otherwise `None`.
        """
        excluded = settings.report_coi_excluded_roles_set

        if (
            "ASSESSOR" in excluded
            and assignment.assessor
            and assignment.assessor.user_id == reviewer_user_id
        ):
            return "Reviewer was the assessor on this assessment"

        if "EVIDENCE_VERIFIER" in excluded:
            verifier_hit = self.db.scalar(
                select(EvidenceVerification.id)
                .join(Evidence, EvidenceVerification.evidence_id == Evidence.id)
                .where(
                    Evidence.assignment_id == assignment.id,
                    EvidenceVerification.verifier_id == reviewer_user_id,
                )
                .limit(1)
            )
            if verifier_hit is not None:
                return "Reviewer verified evidence for this assessment"

        if "CONSISTENCY_REVIEWER" in excluded:
            study_hit = self.db.scalar(
                select(ReviewerAssignment.id)
                .where(
                    ReviewerAssignment.assignment_id == assignment.id,
                    ReviewerAssignment.reviewer_id == reviewer_user_id,
                )
                .limit(1)
            )
            if study_hit is not None:
                return "Reviewer participated in the P20 consistency study for this assessment"

        if "TRAINING_REVIEWER" in excluded:
            plan_hit = self.db.scalar(
                select(TrainingPlan.id)
                .where(
                    TrainingPlan.assignment_id == assignment.id,
                    TrainingPlan.reviewed_by == reviewer_user_id,
                )
                .limit(1)
            )
            if plan_hit is not None:
                return "Reviewer approved or reviewed training plans for this assessment"

            rec_hit = self.db.scalar(
                select(TrainingRecommendation.id)
                .join(TrainingPlan, TrainingRecommendation.plan_id == TrainingPlan.id)
                .where(
                    TrainingPlan.assignment_id == assignment.id,
                    TrainingRecommendation.decided_by == reviewer_user_id,
                )
                .limit(1)
            )
            if rec_hit is not None:
                return "Reviewer acted on training recommendations for this assessment"

            enrol_hit = self.db.scalar(
                select(TrainingEnrolmentEvent.id)
                .join(
                    TrainingEnrolment,
                    TrainingEnrolmentEvent.enrolment_id == TrainingEnrolment.id,
                )
                .join(
                    TrainingRecommendation,
                    TrainingEnrolment.plan_recommendation_id
                    == TrainingRecommendation.id,
                )
                .join(TrainingPlan, TrainingRecommendation.plan_id == TrainingPlan.id)
                .where(
                    TrainingPlan.assignment_id == assignment.id,
                    TrainingEnrolmentEvent.actor_id == reviewer_user_id,
                    TrainingEnrolmentEvent.role != "WORKER",
                )
                .limit(1)
            )
            if enrol_hit is not None:
                return "Reviewer confirmed or acted on training enrolments for this assessment"

        return None

    def _require_reviewer_access(
        self, assignment: AssessmentAssignment, reviewer_user_id: int
    ) -> AwardingReviewerAssignment:
        ra = self.db.scalar(
            select(AwardingReviewerAssignment).where(
                AwardingReviewerAssignment.assignment_id == assignment.id,
                AwardingReviewerAssignment.reviewer_user_id == reviewer_user_id,
                AwardingReviewerAssignment.active.is_(True),
            )
        )
        if ra is None:
            raise ForbiddenError("You are not assigned as an awarding reviewer for this assessment")
        coi = self._check_coi_reason(assignment, reviewer_user_id)
        if coi is not None:
            raise ForbiddenError(f"Conflict of interest detected: {coi}")
        return ra

    def _count_active_reviewers(self, assignment_id: int) -> int:
        return int(
            self.db.scalar(
                select(func.count(AwardingReviewerAssignment.id)).where(
                    AwardingReviewerAssignment.assignment_id == assignment_id,
                    AwardingReviewerAssignment.active.is_(True),
                )
            )
            or 0
        )

    def _list_assigned_reviewers_read(
        self, assignment_id: int
    ) -> list[AwardingReviewerAssignmentRead]:
        rows = self.db.scalars(
            select(AwardingReviewerAssignment)
            .where(AwardingReviewerAssignment.assignment_id == assignment_id)
            .options(selectinload(AwardingReviewerAssignment.reviewer_user))
            .order_by(AwardingReviewerAssignment.id.asc())
        ).all()
        return [
            AwardingReviewerAssignmentRead(
                id=r.id,
                assignment_id=r.assignment_id,
                reviewer_user_id=r.reviewer_user_id,
                reviewer_name=r.reviewer_user.name if r.reviewer_user else "",
                reviewer_email=r.reviewer_user.email if r.reviewer_user else None,
                active=r.active,
                created_at=r.created_at,
                deactivated_at=r.deactivated_at,
            )
            for r in rows
        ]

    def _to_summary(
        self,
        report: AssessmentReport,
        assignment: AssessmentAssignment,
    ) -> AssessmentReportSummaryRead:
        active_rev_count = self._count_active_reviewers(assignment.id)
        awaiting_rev = (
            report.status == "SUBMITTED"
            and assignment.status == "AWAITING_FINAL_DECISION"
            and active_rev_count == 0
        )
        dec = (
            ReportDecisionRead.model_validate(report.decision_record)
            if report.decision_record
            else None
        )
        return AssessmentReportSummaryRead(
            id=report.id,
            assignment_id=report.assignment_id,
            assignment_status=assignment.status,
            version=report.version,
            status=cast(ReportStatus, report.status),
            pdf_status=cast(PdfStatus, report.pdf_status),
            failure_reason=report.failure_reason,
            content_hash=report.content_hash,
            pdf_sha256=report.pdf_sha256,
            worker_pdf_sha256=report.worker_pdf_sha256,
            template_version=report.template_version,
            engine_version=report.engine_version,
            generated_at=report.generated_at,
            submitted_at=report.submitted_at,
            submission_acknowledged=report.submission_acknowledged,
            awaiting_reviewer_assignment=awaiting_rev,
            decision=dec,
            disclaimer=REPORT_DISCLAIMER,
        )

    def _to_detail(
        self,
        report: AssessmentReport,
        assignment: AssessmentAssignment,
    ) -> AssessmentReportDetailRead:
        base = self._to_summary(report, assignment)
        return AssessmentReportDetailRead(
            **base.model_dump(),
            source_ids=report.source_ids,
            reviewer_snapshot=report.reviewer_snapshot,
            assigned_reviewers=self._list_assigned_reviewers_read(assignment.id),
        )

    def _notify_assigned_reviewers(
        self,
        *,
        assignment_id: int,
        notification_type: str,
        title: str,
        body: str,
        report_id: int,
    ) -> None:
        reviewer_ids = list(
            self.db.scalars(
                select(AwardingReviewerAssignment.reviewer_user_id).where(
                    AwardingReviewerAssignment.assignment_id == assignment_id,
                    AwardingReviewerAssignment.active.is_(True),
                )
            ).all()
        )
        from app.modules.notifications.service import NotificationService

        nsvc = NotificationService(self.db)
        for uid in reviewer_ids:
            nsvc.create_notification(
                user_id=uid,
                notification_type=notification_type,
                title=title,
                body=body,
                entity_type="assessment_report",
                entity_id=str(report_id),
            )

    # ------------------------------------------------------------------
    # Report snapshot assembly & generation
    # ------------------------------------------------------------------

    def _build_snapshot_input(
        self, assignment: AssessmentAssignment
    ) -> ReportSnapshotInput:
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
                "An APPROVED skill-gap run is required before generating a report"
            )

        results_rows = list(
            self.db.scalars(
                select(AssessmentResult).where(
                    AssessmentResult.assignment_id == assignment.id
                )
            ).all()
        )
        results_by_crit = {r.criterion_id: r for r in results_rows}

        # Load VERIFIED evidence only (IDs, type, status, timestamp — never storage keys or URLs).
        ev_rows = list(
            self.db.scalars(
                select(Evidence)
                .where(
                    Evidence.assignment_id == assignment.id,
                    Evidence.status == "VERIFIED",
                )
                .order_by(Evidence.id.asc())
            ).all()
        )
        ver_by_ev: dict[int, datetime] = {}
        if ev_rows:
            ev_ids = [ev.id for ev in ev_rows]
            ver_rows = list(
                self.db.scalars(
                    select(EvidenceVerification)
                    .where(
                        EvidenceVerification.evidence_id.in_(ev_ids),
                        EvidenceVerification.decision == "VERIFIED",
                    )
                    .order_by(EvidenceVerification.created_at.asc())
                ).all()
            )
            for v in ver_rows:
                ver_by_ev[v.evidence_id] = v.created_at
        ev_by_crit: dict[int, list[ReportEvidenceRefInput]] = {}
        for ev in ev_rows:
            v_dt = ver_by_ev.get(ev.id)
            ev_by_crit.setdefault(ev.criterion_id, []).append(
                ReportEvidenceRefInput(
                    evidence_id=ev.id,
                    evidence_type=ev.type,
                    verification_status=ev.status,
                    verified_at=v_dt.isoformat() if v_dt else None,
                )
            )

        criteria_inputs: list[ReportCriterionInput] = []
        for gr in sorted(
            approved_gap_run.results, key=lambda r: (r.sort_order, r.criterion_id)
        ):
            res = results_by_crit.get(gr.criterion_id)
            criteria_inputs.append(
                ReportCriterionInput(
                    criterion_id=gr.criterion_id,
                    criterion_code=gr.criterion.criterion_code,
                    criterion_description=gr.criterion.description,
                    nos_id=gr.nos_id,
                    nos_code=gr.nos.nos_code,
                    nos_title=gr.nos.title,
                    scoring_type=gr.criterion.scoring_type,
                    mandatory=gr.is_mandatory,
                    safety_critical=gr.is_safety_critical,
                    recorded_score=res.score if res else None,
                    recorded_outcome=res.outcome if res else None,
                    rubric_level_label=gr.rubric_level_label,
                    result_version=res.version if res else None,
                    competency_status=gr.status,
                    worker_reason_code=gr.worker_reason_code,
                    explanation=gr.explanation,
                    data_quality_warning=gr.data_quality_warning,
                    sort_order=gr.sort_order,
                    verified_evidence_refs=tuple(ev_by_crit.get(gr.criterion_id, [])),
                )
            )

        obs_rows = list(
            self.db.scalars(
                select(AssessorObservation)
                .where(AssessorObservation.assignment_id == assignment.id)
                .order_by(AssessorObservation.id.asc())
            ).all()
        )
        obs_inputs = tuple(
            ReportObservationInput(
                observation_id=o.id,
                task_id=o.task_id,
                criterion_id=o.criterion_id,
                text=o.text,
                created_at=o.created_at.isoformat(),
            )
            for o in obs_rows
        )

        # Approved training plan (APPROVED recommendations only)
        approved_plan = self.db.scalar(
            select(TrainingPlan)
            .where(
                TrainingPlan.assignment_id == assignment.id,
                TrainingPlan.status == "APPROVED",
            )
            .options(
                selectinload(TrainingPlan.recommendations).selectinload(
                    TrainingRecommendation.module
                )
            )
        )
        tr_inputs: list[ReportTrainingItemInput] = []
        if approved_plan is not None:
            for rec in approved_plan.recommendations:
                if rec.decision != "APPROVED":
                    continue
                mod = rec.module
                prov_name = mod.provider.name if mod.provider else "Approved Provider"
                tr_inputs.append(
                    ReportTrainingItemInput(
                        recommendation_id=rec.id,
                        module_code=mod.code,
                        module_revision=mod.revision,
                        module_title=mod.title,
                        provider_name=prov_name,
                        duration_hours=str(mod.duration_hours),
                        mode=mod.mode,
                        decision_reason=rec.decision_reason,
                    )
                )

        hist_rows = list(
            self.db.scalars(
                select(AssessmentStatusHistory)
                .where(AssessmentStatusHistory.assignment_id == assignment.id)
                .order_by(AssessmentStatusHistory.at.asc(), AssessmentStatusHistory.id.asc())
            ).all()
        )
        approval_history = tuple(
            {
                "from_status": h.from_status,
                "to_status": h.to_status,
                "reason": h.reason,
                "at": h.at.isoformat(),
            }
            for h in hist_rows
        )

        qual: Qualification = assignment.qualification
        qver: QualificationVersion = assignment.qualification_version
        worker_user = assignment.worker.user if assignment.worker else None
        assessor_user = assignment.assessor.user if assignment.assessor else None

        return ReportSnapshotInput(
            assignment_id=assignment.id,
            assignment_mode=assignment.mode,
            assignment_venue=assignment.venue,
            scheduled_at=assignment.scheduled_at.isoformat() if assignment.scheduled_at else None,
            started_at=assignment.started_at.isoformat() if assignment.started_at else None,
            submitted_at=assignment.submitted_at.isoformat() if assignment.submitted_at else None,
            worker_display_name=(
                worker_user.name if worker_user else f"Worker #{assignment.worker_id}"
            ),
            worker_trade=assignment.worker.trade if assignment.worker else None,
            worker_preferred_language=(
                assignment.worker.preferred_language if assignment.worker else "en"
            ),
            assessor_display_name=assessor_user.name if assessor_user else "Assigned Assessor",
            qualification_id=qual.id,
            qualification_code=qual.code,
            qualification_title=qual.title,
            qualification_version_id=qver.id,
            qualification_version=qver.version,
            nsqf_level=qual.nsqf_level,
            is_illustrative=qual.is_illustrative,
            gap_run_id=approved_gap_run.id,
            gap_run_number=approved_gap_run.run_number,
            gap_engine_version=approved_gap_run.engine_version,
            gap_approved_at=(
                approved_gap_run.approved_at.isoformat() if approved_gap_run.approved_at else None
            ),
            gap_acknowledge_pending=approved_gap_run.acknowledge_pending,
            gap_approval_comment=approved_gap_run.approval_comment,
            total_criteria=approved_gap_run.total_criteria,
            demonstrated_count=approved_gap_run.demonstrated_count,
            partially_demonstrated_count=approved_gap_run.partially_demonstrated_count,
            gap_identified_count=approved_gap_run.gap_identified_count,
            pending_verification_count=approved_gap_run.pending_verification_count,
            data_quality_warning_count=approved_gap_run.data_quality_warning_count,
            criteria=tuple(criteria_inputs),
            observations=obs_inputs,
            training_plan_id=approved_plan.id if approved_plan else None,
            training_recommendations=tuple(tr_inputs),
            approval_history=approval_history,
            template_version=settings.REPORT_TEMPLATE_VERSION,
            max_criteria=settings.REPORT_MAX_CRITERIA,
            max_observations=settings.REPORT_MAX_OBSERVATIONS,
            observation_max_length=settings.REPORT_OBSERVATION_TEXT_MAX_LENGTH,
        )

    def generate_report(
        self, ctx: RequestContext, assignment_id: int
    ) -> AssessmentReportDetailRead:
        assignment = self._get_assignment_or_404(assignment_id, lock=True)
        self._require_assigned_assessor(assignment, ctx.user.id)

        if assignment.status != "GAP_ANALYSIS_DONE":
            raise ConflictError(
                "Reports can only be generated when status is GAP_ANALYSIS_DONE "
                f"(current: {assignment.status})"
            )

        snap_in = self._build_snapshot_input(assignment)
        try:
            built = build_report_snapshots(snap_in)
        except ValueError as exc:
            raise BadRequestError(str(exc)) from exc

        existing_matching = self.db.scalar(
            select(AssessmentReport)
            .where(
                AssessmentReport.assignment_id == assignment.id,
                AssessmentReport.content_hash == built.content_hash,
                AssessmentReport.status.in_(("DRAFT", "SUBMITTED")),
            )
            .options(selectinload(AssessmentReport.decision_record))
            .order_by(AssessmentReport.version.desc())
        )
        if existing_matching is not None:
            return self._to_detail(existing_matching, assignment)

        # Mark prior DRAFT versions SUPERSEDED (immutable history preserved).
        prior_drafts = list(
            self.db.scalars(
                select(AssessmentReport).where(
                    AssessmentReport.assignment_id == assignment.id,
                    AssessmentReport.status == "DRAFT",
                )
            ).all()
        )
        for pd in prior_drafts:
            pd.status = "SUPERSEDED"

        max_ver = (
            self.db.scalar(
                select(func.max(AssessmentReport.version)).where(
                    AssessmentReport.assignment_id == assignment.id
                )
            )
            or 0
        )
        now = datetime.now(UTC)
        report = AssessmentReport(
            assignment_id=assignment.id,
            version=int(max_ver) + 1,
            status="DRAFT",
            source_ids=built.source_ids,
            reviewer_snapshot=built.reviewer_snapshot,
            worker_snapshot=built.worker_snapshot,
            content_hash=built.content_hash,
            template_version=settings.REPORT_TEMPLATE_VERSION,
            engine_version=settings.REPORT_ENGINE_VERSION,
            generated_by=ctx.user.id,
            generated_at=now,
            pdf_status="PENDING",
        )
        self.db.add(report)
        self.db.flush()

        self.audit.log(
            actor_id=ctx.user.id,
            action="REPORT_GENERATED",
            entity="assessment_report",
            entity_id=report.id,
            new={
                "assignment_id": assignment.id,
                "version": report.version,
                "content_hash": report.content_hash,
                "evidence_count": built.source_ids.get("evidence_count", 0),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(report)

        self.pdf_dispatcher(report.id)
        # Re-read in case dispatcher ran eagerly in-process during tests.
        self.db.expire(report)
        refreshed = self.db.scalar(
            select(AssessmentReport)
            .where(AssessmentReport.id == report.id)
            .options(selectinload(AssessmentReport.decision_record))
        )
        assert refreshed is not None
        return self._to_detail(refreshed, assignment)

    def process_report_pdf(self, report_id: int) -> None:
        """Render reviewer PDF in worker context, upload to MinIO, and update pdf_status."""
        report = self.db.scalar(
            select(AssessmentReport).where(AssessmentReport.id == report_id)
        )
        if report is None:
            return
        try:
            pdf_bytes = render_report_pdf(
                audience="REVIEWER",
                report_id=report.id,
                version=report.version,
                content_hash=report.content_hash,
                snapshot=report.reviewer_snapshot,
                generated_at=report.generated_at,
                is_final=(report.status == "FINAL"),
                verify_url=None,
            )
            pdf_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
            key = self.storage.upload_bytes(
                prefix="reports/reviewer",
                extension=".pdf",
                content=pdf_bytes,
                content_type="application/pdf",
            )
            report.pdf_storage_key = key
            report.pdf_sha256 = pdf_sha256
            report.pdf_status = "READY"
            report.failure_reason = None
            report.updated_at = datetime.now(UTC)
            self.db.commit()
        except Exception as exc:
            logger.exception("Failed rendering report PDF", extra={"report_id": report_id})
            report.pdf_status = "FAILED"
            report.failure_reason = str(exc)[:300]
            report.updated_at = datetime.now(UTC)
            self.db.commit()

    def retry_pdf(
        self, ctx: RequestContext, report_id: int
    ) -> AssessmentReportDetailRead:
        report = self.db.scalar(
            select(AssessmentReport)
            .where(AssessmentReport.id == report_id)
            .options(selectinload(AssessmentReport.decision_record))
            .with_for_update()
        )
        if report is None:
            raise NotFoundError("Report not found")
        assignment = self._get_assignment_or_404(report.assignment_id)

        if ctx.user.role == "ASSESSOR":
            self._require_assigned_assessor(assignment, ctx.user.id)
        elif ctx.user.role != "ADMIN":
            raise ForbiddenError(
                "Only the assigned assessor or admin may retry report PDF rendering"
            )

        if report.pdf_status != "FAILED":
            raise ConflictError("PDF retry is only available when pdf_status is FAILED")

        report.pdf_status = "PENDING"
        report.failure_reason = None
        report.updated_at = datetime.now(UTC)
        self.audit.log(
            actor_id=ctx.user.id,
            action="REPORT_PDF_RETRY_REQUESTED",
            entity="assessment_report",
            entity_id=report.id,
            new={"assignment_id": assignment.id, "version": report.version},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        self.pdf_dispatcher(report.id)
        self.db.expire(report)
        refreshed = self.db.scalar(
            select(AssessmentReport)
            .where(AssessmentReport.id == report.id)
            .options(selectinload(AssessmentReport.decision_record))
        )
        assert refreshed is not None
        return self._to_detail(refreshed, assignment)

    # ------------------------------------------------------------------
    # Submit, Withdraw, and Official Decision
    # ------------------------------------------------------------------

    def submit_report(
        self, ctx: RequestContext, report_id: int, payload: ReportSubmitRequest
    ) -> AssessmentReportDetailRead:
        if not payload.acknowledge:
            raise BadRequestError(
                "Assessor acknowledgement confirming completeness and accuracy is required"
            )

        pre_report = self.db.scalar(
            select(AssessmentReport).where(AssessmentReport.id == report_id)
        )
        if pre_report is None:
            raise NotFoundError("Report not found")

        assignment = self._get_assignment_or_404(pre_report.assignment_id, lock=True)
        self._require_assigned_assessor(assignment, ctx.user.id)

        report = self.db.scalar(
            select(AssessmentReport)
            .where(AssessmentReport.id == report_id)
            .options(selectinload(AssessmentReport.decision_record))
            .with_for_update()
        )
        assert report is not None

        if (
            payload.expected_version is not None
            and report.version != payload.expected_version
        ):
            raise ConflictError("Report version mismatch; refresh and retry")

        # Idempotent replay check
        if (
            report.status == "SUBMITTED"
            and report.submitted_by == ctx.user.id
            and assignment.status == "AWAITING_FINAL_DECISION"
        ):
            return self._to_detail(report, assignment)

        if assignment.status != "GAP_ANALYSIS_DONE":
            raise ConflictError(
                f"Cannot submit report when assignment status is {assignment.status}"
            )
        if report.status != "DRAFT":
            raise ConflictError(
                f"Only a DRAFT report can be submitted (current status: {report.status})"
            )
        if report.pdf_status != "READY" or not report.pdf_storage_key:
            raise ConflictError("Report PDF must be READY before submitting for decision")

        # Supersede any older submitted rows cleanly
        old_submitted = list(
            self.db.scalars(
                select(AssessmentReport).where(
                    AssessmentReport.assignment_id == assignment.id,
                    AssessmentReport.status == "SUBMITTED",
                    AssessmentReport.id != report.id,
                )
            ).all()
        )
        for old in old_submitted:
            old.status = "SUPERSEDED"

        now = datetime.now(UTC)
        assert_valid_transition(assignment.status, "AWAITING_FINAL_DECISION")
        prev_status = assignment.status
        assignment.status = "AWAITING_FINAL_DECISION"
        assignment.updated_at = now
        self.db.add(
            AssessmentStatusHistory(
                assignment_id=assignment.id,
                from_status=prev_status,
                to_status="AWAITING_FINAL_DECISION",
                actor_id=ctx.user.id,
                reason=f"Report #{report.id} v{report.version} submitted for final decision",
                at=now,
            )
        )

        report.status = "SUBMITTED"
        report.submitted_by = ctx.user.id
        report.submitted_at = now
        report.submission_acknowledged = True
        report.updated_at = now

        # Minimal notification to assigned reviewer pool (NO worker name or outcome).
        self._notify_assigned_reviewers(
            assignment_id=assignment.id,
            notification_type="REPORT_AWAITING_REVIEW",
            title="Report awaiting review",
            body="A report is awaiting your review.",
            report_id=report.id,
        )

        self.audit.log(
            actor_id=ctx.user.id,
            action="REPORT_SUBMITTED",
            entity="assessment_report",
            entity_id=report.id,
            new={
                "assignment_id": assignment.id,
                "version": report.version,
                "from_status": prev_status,
                "to_status": "AWAITING_FINAL_DECISION",
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(report)
        return self._to_detail(report, assignment)

    def withdraw_report(
        self, ctx: RequestContext, report_id: int
    ) -> AssessmentReportDetailRead:
        pre_report = self.db.scalar(
            select(AssessmentReport).where(AssessmentReport.id == report_id)
        )
        if pre_report is None:
            raise NotFoundError("Report not found")

        assignment = self._get_assignment_or_404(pre_report.assignment_id, lock=True)
        self._require_assigned_assessor(assignment, ctx.user.id)

        report = self.db.scalar(
            select(AssessmentReport)
            .where(AssessmentReport.id == report_id)
            .options(selectinload(AssessmentReport.decision_record))
            .with_for_update()
        )
        assert report is not None

        existing_decision = self.db.scalar(
            select(ReportDecision.id).where(ReportDecision.assignment_id == assignment.id)
        )
        if existing_decision is not None:
            raise ConflictError(
                "Cannot withdraw report after an official decision has been recorded"
            )

        if report.status != "SUBMITTED" or assignment.status != "AWAITING_FINAL_DECISION":
            raise ConflictError(
                "Only a SUBMITTED report awaiting final decision can be withdrawn "
                f"(status: {report.status}, assignment: {assignment.status})"
            )

        now = datetime.now(UTC)
        assert_valid_transition(assignment.status, "GAP_ANALYSIS_DONE")
        assignment.status = "GAP_ANALYSIS_DONE"
        assignment.updated_at = now
        self.db.add(
            AssessmentStatusHistory(
                assignment_id=assignment.id,
                from_status="AWAITING_FINAL_DECISION",
                to_status="GAP_ANALYSIS_DONE",
                actor_id=ctx.user.id,
                reason=f"Report #{report.id} v{report.version} withdrawn before decision",
                at=now,
            )
        )

        report.status = "SUPERSEDED"
        report.updated_at = now

        self._notify_assigned_reviewers(
            assignment_id=assignment.id,
            notification_type="REPORT_WITHDRAWN",
            title="Report withdrawn before review",
            body="A submitted report awaiting review was withdrawn by the assessor.",
            report_id=report.id,
        )

        self.audit.log(
            actor_id=ctx.user.id,
            action="REPORT_WITHDRAWN",
            entity="assessment_report",
            entity_id=report.id,
            new={
                "assignment_id": assignment.id,
                "version": report.version,
                "report_status": "SUPERSEDED",
                "assignment_status": "GAP_ANALYSIS_DONE",
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(report)
        return self._to_detail(report, assignment)

    def record_decision(
        self, ctx: RequestContext, report_id: int, payload: ReportDecisionRequest
    ) -> AssessmentReportDetailRead:
        if ctx.user.role != "AWARDING_REVIEWER":
            raise ForbiddenError("Only AWARDING_REVIEWER accounts may record final decisions")

        pre_report = self.db.scalar(
            select(AssessmentReport).where(AssessmentReport.id == report_id)
        )
        if pre_report is None:
            raise NotFoundError("Report not found")

        assignment = self._get_assignment_or_404(pre_report.assignment_id, lock=True)
        self._require_reviewer_access(assignment, ctx.user.id)

        report = self.db.scalar(
            select(AssessmentReport)
            .where(AssessmentReport.id == report_id)
            .options(selectinload(AssessmentReport.decision_record))
            .with_for_update()
        )
        assert report is not None

        existing_decision = self.db.scalar(
            select(ReportDecision).where(ReportDecision.assignment_id == assignment.id)
        )
        if existing_decision is not None:
            if (
                existing_decision.report_id == report.id
                and existing_decision.decided_by == ctx.user.id
                and existing_decision.decision == payload.decision
            ):
                return self._to_detail(report, assignment)
            raise ConflictError(
                "An official decision has already been recorded for this assessment"
            )

        if report.version != payload.expected_version:
            raise ConflictError("Report version is stale; refresh before deciding")

        if assignment.status != "AWAITING_FINAL_DECISION" or report.status != "SUBMITTED":
            raise ConflictError(
                "Report cannot be decided in state "
                f"(report={report.status}, assignment={assignment.status})"
            )

        cleaned_comment = sanitize_plain_text(
            payload.comment, max_length=settings.REPORT_INTERNAL_COMMENT_MAX_LENGTH
        )
        if (
            payload.decision in ("REJECTED", "REASSESSMENT_REQUIRED")
            and (not cleaned_comment or len(cleaned_comment) < 3)
        ):
            raise BadRequestError(
                "A written comment is required for REJECTED or REASSESSMENT_REQUIRED decisions"
            )

        if payload.comment_for_worker is not None:
            raw_wc = payload.comment_for_worker
            if "<" in raw_wc or ">" in raw_wc:
                raise BadRequestError("Worker comment must be plain text without HTML tags")
        cleaned_worker_comment = sanitize_plain_text(
            payload.comment_for_worker,
            max_length=settings.REPORT_WORKER_COMMENT_MAX_LENGTH,
        )

        now = datetime.now(UTC)
        assert_valid_transition(assignment.status, payload.decision)
        assignment.status = payload.decision
        assignment.updated_at = now
        self.db.add(
            AssessmentStatusHistory(
                assignment_id=assignment.id,
                from_status="AWAITING_FINAL_DECISION",
                to_status=payload.decision,
                actor_id=ctx.user.id,
                reason=f"Official decision recorded on report #{report.id} v{report.version}",
                at=now,
            )
        )

        decision_row = ReportDecision(
            report_id=report.id,
            assignment_id=assignment.id,
            decision=payload.decision,
            comment=cleaned_comment,
            comment_for_worker=cleaned_worker_comment,
            decided_by=ctx.user.id,
            decided_at=now,
            decider_role=ctx.user.role,
        )
        self.db.add(decision_row)

        next_reviewer_snap, next_worker_snap = apply_decision_to_snapshots(
            reviewer_snapshot=report.reviewer_snapshot,
            worker_snapshot=report.worker_snapshot,
            decision=payload.decision,
            decided_at=now.isoformat(),
            decider_display_name=ctx.user.name,
            internal_comment=cleaned_comment,
            comment_for_worker=cleaned_worker_comment,
        )
        report.status = "FINAL"
        report.reviewer_snapshot = next_reviewer_snap
        report.worker_snapshot = next_worker_snap
        report.updated_at = now

        # Generate 256-bit cryptographic verification token stored STRICTLY as SHA-256 hash.
        raw_token = secrets.token_urlsafe(32)
        token_row = VerificationToken(
            report_id=report.id,
            token_hash=hash_token(raw_token),
            created_at=now,
            expires_at=now + timedelta(days=settings.REPORT_VERIFY_TOKEN_EXPIRE_DAYS),
            use_count=0,
        )
        self.db.add(token_row)
        self.db.flush()

        verify_url = f"{settings.REPORT_PUBLIC_VERIFY_BASE_URL.rstrip('/')}/{raw_token}"
        prior_rev_sha = report.pdf_sha256

        # Render both FINAL PDFs (with QR code) in memory using `raw_token` so the token
        # never touches DB columns or Celery Redis queues.
        final_rev_bytes = render_report_pdf(
            audience="REVIEWER",
            report_id=report.id,
            version=report.version,
            content_hash=report.content_hash,
            snapshot=next_reviewer_snap,
            generated_at=report.generated_at,
            is_final=True,
            verify_url=verify_url,
            prior_pdf_sha256=prior_rev_sha,
        )
        final_rev_sha = hashlib.sha256(final_rev_bytes).hexdigest()
        final_rev_key = self.storage.upload_bytes(
            prefix="reports/reviewer",
            extension=".pdf",
            content=final_rev_bytes,
            content_type="application/pdf",
        )

        final_worker_bytes = render_report_pdf(
            audience="WORKER",
            report_id=report.id,
            version=report.version,
            content_hash=report.content_hash,
            snapshot=next_worker_snap,
            generated_at=report.generated_at,
            is_final=True,
            verify_url=verify_url,
            prior_pdf_sha256=final_rev_sha,
        )
        final_worker_sha = hashlib.sha256(final_worker_bytes).hexdigest()
        final_worker_key = self.storage.upload_bytes(
            prefix="reports/worker",
            extension=".pdf",
            content=final_worker_bytes,
            content_type="application/pdf",
        )

        report.pdf_storage_key = final_rev_key
        report.pdf_sha256 = final_rev_sha
        report.worker_pdf_storage_key = final_worker_key
        report.worker_pdf_sha256 = final_worker_sha
        report.pdf_status = "READY"
        report.failure_reason = None

        # Notify worker neutrally with NO outcome or comment inside notification text.
        if assignment.worker and assignment.worker.user_id:
            from app.modules.notifications.service import NotificationService

            NotificationService(self.db).create_notification(
                user_id=assignment.worker.user_id,
                notification_type="REPORT_DECISION_RECORDED",
                title="Assessment decision recorded",
                body="A decision on your assessment has been recorded.",
                entity_type="assessment_assignment",
                entity_id=str(assignment.id),
            )

        self.audit.log(
            actor_id=ctx.user.id,
            action="REPORT_DECIDED",
            entity="assessment_report",
            entity_id=report.id,
            new={
                "assignment_id": assignment.id,
                "decision_id": decision_row.id,
                "decision": payload.decision,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="VERIFICATION_TOKEN_CREATED",
            entity="verification_token",
            entity_id=token_row.id,
            new={"report_id": report.id, "expires_at": token_row.expires_at.isoformat()},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(report)
        return self._to_detail(report, assignment)

    # ------------------------------------------------------------------
    # Read / Query / Downloads
    # ------------------------------------------------------------------

    def get_assessment_workspace(
        self, ctx: RequestContext, assignment_id: int
    ) -> AssessmentReportsWorkspaceRead:
        assignment = self._get_assignment_or_404(assignment_id)
        if ctx.user.role == "ASSESSOR":
            self._require_assigned_assessor(assignment, ctx.user.id)
        elif ctx.user.role == "AWARDING_REVIEWER":
            self._require_reviewer_access(assignment, ctx.user.id)
            if assignment.status not in {
                "AWAITING_FINAL_DECISION",
                "APPROVED",
                "REJECTED",
                "REASSESSMENT_REQUIRED",
            }:
                raise ForbiddenError("Report is not awaiting reviewer decision")
        elif ctx.user.role != "ADMIN":
            raise ForbiddenError("Access denied")

        has_gap = (
            self.db.scalar(
                select(SkillGapRun.id).where(
                    SkillGapRun.assignment_id == assignment.id,
                    SkillGapRun.status == "APPROVED",
                )
            )
            is not None
        )
        reports = list(
            self.db.scalars(
                select(AssessmentReport)
                .where(AssessmentReport.assignment_id == assignment.id)
                .options(selectinload(AssessmentReport.decision_record))
                .order_by(AssessmentReport.version.desc(), AssessmentReport.id.desc())
            ).all()
        )
        latest = self._to_detail(reports[0], assignment) if reports else None
        history = [self._to_summary(r, assignment) for r in reports]
        return AssessmentReportsWorkspaceRead(
            assignment_id=assignment.id,
            assignment_status=assignment.status,
            has_approved_gap_run=has_gap,
            latest_report=latest,
            history=history,
        )

    def get_report_detail(
        self, ctx: RequestContext, report_id: int
    ) -> AssessmentReportDetailRead:
        report = self.db.scalar(
            select(AssessmentReport)
            .where(AssessmentReport.id == report_id)
            .options(selectinload(AssessmentReport.decision_record))
        )
        if report is None:
            raise NotFoundError("Report not found")
        assignment = self._get_assignment_or_404(report.assignment_id)
        if ctx.user.role == "ASSESSOR":
            self._require_assigned_assessor(assignment, ctx.user.id)
        elif ctx.user.role == "AWARDING_REVIEWER":
            self._require_reviewer_access(assignment, ctx.user.id)
            if report.status not in {"SUBMITTED", "FINAL"}:
                raise ForbiddenError("Reviewers can only view submitted or final reports")
        elif ctx.user.role != "ADMIN":
            raise ForbiddenError("Access denied")

        return self._to_detail(report, assignment)

    def list_reviewer_queue(self, ctx: RequestContext) -> list[ReviewerQueueItemRead]:
        if ctx.user.role != "AWARDING_REVIEWER":
            raise ForbiddenError("Only AWARDING_REVIEWER accounts have a review queue")

        assigned_ids = list(
            self.db.scalars(
                select(AwardingReviewerAssignment.assignment_id).where(
                    AwardingReviewerAssignment.reviewer_user_id == ctx.user.id,
                    AwardingReviewerAssignment.active.is_(True),
                )
            ).all()
        )
        if not assigned_ids:
            return []

        reports = list(
            self.db.scalars(
                select(AssessmentReport)
                .where(
                    AssessmentReport.assignment_id.in_(assigned_ids),
                    AssessmentReport.status.in_(("SUBMITTED", "FINAL")),
                )
                .options(selectinload(AssessmentReport.decision_record))
                .order_by(AssessmentReport.submitted_at.desc(), AssessmentReport.id.desc())
            ).all()
        )
        items: list[ReviewerQueueItemRead] = []
        for rep in reports:
            assn = self._get_assignment_or_404(rep.assignment_id)
            if self._check_coi_reason(assn, ctx.user.id) is not None:
                continue
            if rep.status == "SUBMITTED" and assn.status != "AWAITING_FINAL_DECISION":
                continue
            qual = assn.qualification
            qver = assn.qualification_version
            worker_user = assn.worker.user if assn.worker else None
            items.append(
                ReviewerQueueItemRead(
                    report_id=rep.id,
                    assignment_id=assn.id,
                    assignment_status=assn.status,
                    version=rep.version,
                    report_status=cast(ReportStatus, rep.status),
                    pdf_status=cast(PdfStatus, rep.pdf_status),
                    worker_display_name=(
                        worker_user.name if worker_user else f"Worker #{assn.worker_id}"
                    ),
                    qualification_code=qual.code,
                    qualification_title=qual.title,
                    qualification_version=qver.version,
                    is_illustrative=qual.is_illustrative,
                    submitted_at=rep.submitted_at,
                    decision=(
                        ReportDecisionRead.model_validate(rep.decision_record)
                        if rep.decision_record
                        else None
                    ),
                    content_hash=rep.content_hash,
                    disclaimer=REPORT_DISCLAIMER,
                )
            )
        return items

    def list_worker_reports(self, ctx: RequestContext) -> list[WorkerReportItemRead]:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Workers endpoint restricted to WORKER role")

        profile = self.db.scalar(
            select(WorkerProfile).where(WorkerProfile.user_id == ctx.user.id)
        )
        if profile is None:
            return []

        rows = list(
            self.db.scalars(
                select(AssessmentReport)
                .join(
                    AssessmentAssignment,
                    AssessmentReport.assignment_id == AssessmentAssignment.id,
                )
                .where(
                    AssessmentAssignment.worker_id == profile.id,
                    AssessmentReport.status == "FINAL",
                )
                .options(selectinload(AssessmentReport.decision_record))
                .order_by(AssessmentReport.id.desc())
            ).all()
        )

        out: list[WorkerReportItemRead] = []
        for rep in rows:
            dec = rep.decision_record
            if dec is None:
                continue
            assn = self._get_assignment_or_404(rep.assignment_id)
            ensure_worker_access(
                self.db,
                actor=ctx.user,
                worker_user_id=profile.user_id,
                worker_id=profile.id,
            )
            worker_snap = dict(rep.worker_snapshot)
            # Defensive strip: never expose any internal comment field on worker payload.
            if isinstance(worker_snap.get("approval_status"), dict):
                worker_snap["approval_status"] = {
                    "decision": dec.decision,
                    "neutral_decision_label": NEUTRAL_DECISION_WORKER_LABELS.get(
                        dec.decision, dec.decision
                    ),
                    "public_decision_label": NEUTRAL_DECISION_PUBLIC_LABELS.get(
                        dec.decision, dec.decision
                    ),
                    "decided_at": dec.decided_at.isoformat(),
                    "comment_for_worker": dec.comment_for_worker,
                }
            out.append(
                WorkerReportItemRead(
                    report_id=rep.id,
                    assignment_id=rep.assignment_id,
                    version=rep.version,
                    qualification_title=assn.qualification.title,
                    qualification_version=assn.qualification_version.version,
                    is_illustrative=assn.qualification.is_illustrative,
                    decision=cast(ReportDecisionValue, dec.decision),
                    neutral_decision_label=NEUTRAL_DECISION_WORKER_LABELS.get(
                        dec.decision, dec.decision
                    ),
                    decided_at=dec.decided_at,
                    comment_for_worker=dec.comment_for_worker,
                    worker_snapshot=worker_snap,
                    pdf_ready=bool(rep.worker_pdf_storage_key),
                    disclaimer=REPORT_DISCLAIMER,
                )
            )
        return out

    def issue_download_url(
        self, ctx: RequestContext, report_id: int, *, audience: str
    ) -> ReportDownloadUrlRead:
        report = self.db.scalar(
            select(AssessmentReport).where(AssessmentReport.id == report_id)
        )
        if report is None:
            raise NotFoundError("Report not found")
        assignment = self._get_assignment_or_404(report.assignment_id)

        if audience == "REVIEWER":
            if ctx.user.role == "WORKER":
                raise ForbiddenError("Workers cannot access reviewer report PDFs")
            if ctx.user.role == "ASSESSOR":
                self._require_assigned_assessor(assignment, ctx.user.id)
            elif ctx.user.role == "AWARDING_REVIEWER":
                self._require_reviewer_access(assignment, ctx.user.id)
                if report.status not in {"SUBMITTED", "FINAL"}:
                    raise ForbiddenError("Report is not available to reviewer")
            elif ctx.user.role != "ADMIN":
                raise ForbiddenError("Access denied")

            key = report.pdf_storage_key
            sha = report.pdf_sha256
            filename = f"skillbridge-reviewer-report-{report.id}-v{report.version}.pdf"
        else:
            if report.status != "FINAL":
                raise ForbiddenError("Worker report PDF is only released after a FINAL decision")
            if ctx.user.role == "WORKER":
                owner_uid = assignment.worker.user_id if assignment.worker else -1
                ensure_worker_access(
                    self.db,
                    actor=ctx.user,
                    worker_user_id=owner_uid,
                    worker_id=assignment.worker_id,
                )
            elif ctx.user.role == "ASSESSOR":
                self._require_assigned_assessor(assignment, ctx.user.id)
            elif ctx.user.role != "ADMIN":
                raise ForbiddenError("Access denied")

            key = report.worker_pdf_storage_key
            sha = report.worker_pdf_sha256
            filename = f"skillbridge-worker-report-{report.id}-v{report.version}.pdf"

        if not key or not sha:
            raise ConflictError("Requested PDF file is not available yet")

        ttl = settings.REPORT_DOWNLOAD_URL_TTL_SECONDS
        signed_url = self.storage.generate_presigned_get_url(
            key=key,
            mime_type="application/pdf",
            original_filename=filename,
            expires_in_seconds=ttl,
            force_attachment=False,
        )

        self.audit.log(
            actor_id=ctx.user.id,
            action="REPORT_DOWNLOAD_URL_ISSUED",
            entity="assessment_report",
            entity_id=report.id,
            new={
                "assignment_id": assignment.id,
                "audience": audience,
                "expires_in_seconds": ttl,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return ReportDownloadUrlRead(
            report_id=report.id,
            audience=cast(Literal["REVIEWER", "WORKER"], audience),
            url=signed_url,
            expires_in_seconds=ttl,
            sha256=sha,
        )

    # ------------------------------------------------------------------
    # Public Token Verification (No Auth, Uniform 404, Counts-Only Audit)
    # ------------------------------------------------------------------

    def verify_public_token(self, raw_token: str) -> PublicVerifyReportRead:
        cleaned = (raw_token or "").strip()
        if not cleaned or len(cleaned) < 16 or len(cleaned) > 256:
            raise NotFoundError(_DEFAULT_UNIFORM_VERIFY_ERR)

        token_hash = hash_token(cleaned)
        token_row = self.db.scalar(
            select(VerificationToken).where(VerificationToken.token_hash == token_hash)
        )
        if token_row is None or not constant_time_compare(token_row.token_hash, token_hash):
            self.audit.log(
                actor_id=None,
                action="REPORT_VERIFICATION_LOOKUP",
                entity="verification_token",
                entity_id=None,
                new={"outcome": "NOT_FOUND"},
                ip=None,
                device=None,
            )
            self.db.commit()
            raise NotFoundError(_DEFAULT_UNIFORM_VERIFY_ERR)

        now = datetime.now(UTC)
        token_row.use_count += 1

        if token_row.revoked_at is not None or token_row.expires_at <= now:
            # Uniform 404 for unknown / revoked / expired so enumeration reveals nothing.
            self.audit.log(
                actor_id=None,
                action="REPORT_VERIFICATION_LOOKUP",
                entity="verification_token",
                entity_id=token_row.id,
                new={
                    "report_id": token_row.report_id,
                    "use_count": token_row.use_count,
                    "outcome": "INACTIVE",
                },
                ip=None,
                device=None,
            )
            self.db.commit()
            raise NotFoundError(_DEFAULT_UNIFORM_VERIFY_ERR)

        report = self.db.scalar(
            select(AssessmentReport)
            .where(AssessmentReport.id == token_row.report_id)
            .options(selectinload(AssessmentReport.decision_record))
        )
        if report is None or report.status != "FINAL" or report.decision_record is None:
            self.audit.log(
                actor_id=None,
                action="REPORT_VERIFICATION_LOOKUP",
                entity="verification_token",
                entity_id=token_row.id,
                new={
                    "report_id": token_row.report_id,
                    "use_count": token_row.use_count,
                    "outcome": "INACTIVE",
                },
                ip=None,
                device=None,
            )
            self.db.commit()
            raise NotFoundError(_DEFAULT_UNIFORM_VERIFY_ERR)

        assn = self._get_assignment_or_404(report.assignment_id)
        dec = report.decision_record
        self.audit.log(
            actor_id=None,
            action="REPORT_VERIFICATION_LOOKUP",
            entity="verification_token",
            entity_id=token_row.id,
            new={
                "report_id": report.id,
                "use_count": token_row.use_count,
                "outcome": "VALID",
            },
            ip=None,
            device=None,
        )
        self.db.commit()

        return PublicVerifyReportRead(
            valid=True,
            report_id=report.id,
            version=report.version,
            decision_date=dec.decided_at,
            qualification_title=assn.qualification.title,
            qualification_version=assn.qualification_version.version,
            neutral_decision_label=NEUTRAL_DECISION_PUBLIC_LABELS.get(
                dec.decision, dec.decision
            ),
            content_hash=report.content_hash,
            pdf_sha256=report.pdf_sha256,
            worker_pdf_sha256=report.worker_pdf_sha256,
            expires_at=token_row.expires_at,
            disclaimer=REPORT_DISCLAIMER,
        )

    # ------------------------------------------------------------------
    # Admin Reviewer Management, Read-Only Reports, & Token Revocation
    # ------------------------------------------------------------------

    def list_reviewer_users(self, ctx: RequestContext) -> list[AdminReviewerUserRead]:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Admin role required")
        rows = list(
            self.db.scalars(
                select(User)
                .where(User.role_obj.has(name="AWARDING_REVIEWER"))
                .order_by(User.id.asc())
            ).all()
        )
        return [
            AdminReviewerUserRead(
                id=u.id,
                name=u.name,
                email=u.email,
                mobile=u.mobile,
                status=u.status,
                mfa_enabled=u.mfa_enabled,
                created_at=u.created_at,
            )
            for u in rows
        ]

    def assign_reviewer(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: AssignReviewerRequest,
    ) -> AwardingReviewerAssignmentRead:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Admin role required")

        assignment = self._get_assignment_or_404(assignment_id)
        reviewer = self.db.scalar(
            select(User).where(User.id == payload.reviewer_user_id)
        )
        if reviewer is None or reviewer.status != "ACTIVE":
            raise NotFoundError("Active AWARDING_REVIEWER user not found")
        if reviewer.role != "AWARDING_REVIEWER":
            raise BadRequestError(
                "Target user must hold the AWARDING_REVIEWER role "
                "(ADMIN and ASSESSOR users cannot hold reviewer duty)"
            )

        coi = self._check_coi_reason(assignment, reviewer.id)
        if coi is not None:
            raise ConflictError(f"Conflict of interest detected: {coi}")

        existing = self.db.scalar(
            select(AwardingReviewerAssignment).where(
                AwardingReviewerAssignment.assignment_id == assignment.id,
                AwardingReviewerAssignment.reviewer_user_id == reviewer.id,
            )
        )
        now = datetime.now(UTC)
        if existing is not None:
            if not existing.active:
                existing.active = True
                existing.deactivated_at = None
                existing.deactivated_by = None
                existing.assigned_by = ctx.user.id
            ra = existing
        else:
            ra = AwardingReviewerAssignment(
                assignment_id=assignment.id,
                reviewer_user_id=reviewer.id,
                assigned_by=ctx.user.id,
                active=True,
                created_at=now,
            )
            self.db.add(ra)
            self.db.flush()

        # Notify newly assigned reviewer if report is already awaiting final decision.
        if assignment.status == "AWAITING_FINAL_DECISION":
            submitted = self.db.scalar(
                select(AssessmentReport).where(
                    AssessmentReport.assignment_id == assignment.id,
                    AssessmentReport.status == "SUBMITTED",
                )
            )
            if submitted is not None:
                from app.modules.notifications.service import NotificationService

                NotificationService(self.db).create_notification(
                    user_id=reviewer.id,
                    notification_type="REPORT_AWAITING_REVIEW",
                    title="Report awaiting review",
                    body="A report is awaiting your review.",
                    entity_type="assessment_report",
                    entity_id=str(submitted.id),
                )

        self.audit.log(
            actor_id=ctx.user.id,
            action="AWARDING_REVIEWER_ASSIGNED",
            entity="awarding_reviewer_assignment",
            entity_id=ra.id,
            new={
                "assignment_id": assignment.id,
                "reviewer_user_id": reviewer.id,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return AwardingReviewerAssignmentRead(
            id=ra.id,
            assignment_id=ra.assignment_id,
            reviewer_user_id=ra.reviewer_user_id,
            reviewer_name=reviewer.name,
            reviewer_email=reviewer.email,
            active=ra.active,
            created_at=ra.created_at,
            deactivated_at=ra.deactivated_at,
        )

    def deactivate_reviewer_assignment(
        self,
        ctx: RequestContext,
        assignment_id: int,
        reviewer_user_id: int,
    ) -> AwardingReviewerAssignmentRead:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Admin role required")

        ra = self.db.scalar(
            select(AwardingReviewerAssignment)
            .where(
                AwardingReviewerAssignment.assignment_id == assignment_id,
                AwardingReviewerAssignment.reviewer_user_id == reviewer_user_id,
            )
            .options(selectinload(AwardingReviewerAssignment.reviewer_user))
        )
        if ra is None:
            raise NotFoundError("Reviewer assignment not found")

        now = datetime.now(UTC)
        ra.active = False
        ra.deactivated_at = now
        ra.deactivated_by = ctx.user.id
        self.audit.log(
            actor_id=ctx.user.id,
            action="AWARDING_REVIEWER_DEACTIVATED",
            entity="awarding_reviewer_assignment",
            entity_id=ra.id,
            new={
                "assignment_id": assignment_id,
                "reviewer_user_id": reviewer_user_id,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return AwardingReviewerAssignmentRead(
            id=ra.id,
            assignment_id=ra.assignment_id,
            reviewer_user_id=ra.reviewer_user_id,
            reviewer_name=ra.reviewer_user.name if ra.reviewer_user else "",
            reviewer_email=ra.reviewer_user.email if ra.reviewer_user else None,
            active=ra.active,
            created_at=ra.created_at,
            deactivated_at=ra.deactivated_at,
        )

    def admin_list_reports(
        self,
        ctx: RequestContext,
        *,
        status_filter: str | None = None,
        pdf_status_filter: str | None = None,
    ) -> list[AdminReportRowRead]:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Admin role required")

        stmt = (
            select(AssessmentReport)
            .options(selectinload(AssessmentReport.decision_record))
            .order_by(AssessmentReport.id.desc())
            .limit(200)
        )
        if status_filter:
            stmt = stmt.where(AssessmentReport.status == status_filter)
        if pdf_status_filter:
            stmt = stmt.where(AssessmentReport.pdf_status == pdf_status_filter)

        reports = list(self.db.scalars(stmt).all())
        out: list[AdminReportRowRead] = []
        for rep in reports:
            assn = self._get_assignment_or_404(rep.assignment_id)
            rev_count = self._count_active_reviewers(rep.assignment_id)
            tok = self.db.scalar(
                select(VerificationToken)
                .where(VerificationToken.report_id == rep.id)
                .order_by(VerificationToken.id.desc())
                .limit(1)
            )
            dec = rep.decision_record
            out.append(
                AdminReportRowRead(
                    report_id=rep.id,
                    assignment_id=rep.assignment_id,
                    assignment_status=assn.status,
                    version=rep.version,
                    status=cast(ReportStatus, rep.status),
                    pdf_status=cast(PdfStatus, rep.pdf_status),
                    failure_reason=rep.failure_reason,
                    awaiting_reviewer_assignment=(
                        rep.status == "SUBMITTED"
                        and assn.status == "AWAITING_FINAL_DECISION"
                        and rev_count == 0
                    ),
                    assigned_reviewer_count=rev_count,
                    content_hash=rep.content_hash,
                    pdf_sha256=rep.pdf_sha256,
                    worker_pdf_sha256=rep.worker_pdf_sha256,
                    generated_at=rep.generated_at,
                    submitted_at=rep.submitted_at,
                    decision=cast(ReportDecisionValue, dec.decision) if dec else None,
                    decided_at=dec.decided_at if dec else None,
                    verification_token_id=tok.id if tok else None,
                    verification_token_expires_at=tok.expires_at if tok else None,
                    verification_token_revoked_at=tok.revoked_at if tok else None,
                    verification_token_use_count=tok.use_count if tok else 0,
                )
            )
        return out

    def revoke_verification_token(
        self, ctx: RequestContext, token_id: int
    ) -> TokenRevokeResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Admin role required")

        token_row = self.db.scalar(
            select(VerificationToken).where(VerificationToken.id == token_id)
        )
        if token_row is None:
            raise NotFoundError("Verification token not found")

        now = datetime.now(UTC)
        if token_row.revoked_at is None:
            token_row.revoked_at = now
            token_row.revoked_by = ctx.user.id
            self.audit.log(
                actor_id=ctx.user.id,
                action="VERIFICATION_TOKEN_REVOKED",
                entity="verification_token",
                entity_id=token_row.id,
                new={"report_id": token_row.report_id},
                ip=ctx.ip,
                device=ctx.device,
            )
            self.db.commit()

        return TokenRevokeResponse(
            token_id=token_row.id,
            report_id=token_row.report_id,
            revoked_at=token_row.revoked_at,
        )
