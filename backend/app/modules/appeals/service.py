from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.modules.appeals.models import (
    APPEAL_RESPONSE_DISCLAIMER,
    WorkerAppeal,
    WorkerAppealEvent,
)
from app.modules.appeals.schemas import (
    AppealCloseRequest,
    AppealCreateRequest,
    AppealEventRead,
    AppealInternalNoteRequest,
    AppealRespondRequest,
    AppealStartReviewRequest,
    AppealStatus,
    AppealSubjectType,
    AppealWithdrawRequest,
    HandlerAppealRead,
    OtherAppealCategory,
    WorkerAppealRead,
)
from app.modules.assessments.models import AssessmentAssignment
from app.modules.audit.service import AuditService
from app.modules.evidence.models import Evidence, EvidenceVerification
from app.modules.notifications.service import NotificationService
from app.modules.quality.models import ReviewerAssignment
from app.modules.reports.models import (
    AssessmentReport,
    AwardingReviewerAssignment,
    ReportDecision,
)
from app.modules.skillgap.models import SkillGapResult, SkillGapRun
from app.modules.training.models import (
    TrainingEnrolment,
    TrainingEnrolmentEvent,
    TrainingPlan,
    TrainingRecommendation,
)
from app.modules.users.models import Role, User
from app.modules.workers.models import WorkerProfile
from app.modules.workers.service import RequestContext

CATEGORY_ROUTING_HINTS: dict[str, str] = {
    "access": "Portal / Evidence / Record access issues route to Admin.",
    "scheduling": (
        "Slot & scheduling issues triage with Assessor/Admin and conclude via Admin/Reviewer."
    ),
    "data": "Profile / qualification / data record issues route to Admin.",
    "other": "General appeals route to Admin or Awarding Reviewer.",
}


class AppealService:
    """
    Worker appeals lifecycle service.
    Guarantees strict read-only separation from official assessment scores, evidence,
    skill-gap runs, training plans, reports, and decisions.
    """

    def __init__(self, db: Session) -> None:
        self.db = db
        self.audit = AuditService(db)

    def _get_worker_profile_for_user(self, user_id: int) -> WorkerProfile:
        profile = self.db.scalar(
            select(WorkerProfile).where(WorkerProfile.user_id == user_id)
        )
        if profile is None:
            raise NotFoundError("Worker profile not found")
        return profile

    def _load_assignment_or_404(self, assignment_id: int) -> AssessmentAssignment:
        assn = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == assignment_id)
            .options(
                selectinload(AssessmentAssignment.worker).selectinload(WorkerProfile.user),
                selectinload(AssessmentAssignment.assessor),
                selectinload(AssessmentAssignment.qualification),
            )
        )
        if assn is None:
            raise NotFoundError("Assessment assignment not found")
        return assn

    def _coi_reason_for_appeal_response(
        self, assignment: AssessmentAssignment, appeal: WorkerAppeal, actor_id: int
    ) -> str | None:
        """
        Enforce COI rules so an actor never formally answers an appeal challenging their own
        decision or an assessment where they hold an excluded COI role.
        """
        dec_row = self.db.scalar(
            select(ReportDecision).where(ReportDecision.assignment_id == assignment.id)
        )
        if dec_row is not None and dec_row.decided_by == actor_id:
            return (
                "You recorded the official decision on this assessment and cannot "
                "respond to an appeal about it"
            )

        excluded = settings.report_coi_excluded_roles_set
        if (
            "ASSESSOR" in excluded
            and assignment.assessor
            and assignment.assessor.user_id == actor_id
        ):
            return "Conflict of interest: you served as assessor on this assessment"

        if "EVIDENCE_VERIFIER" in excluded:
            ver_hit = self.db.scalar(
                select(EvidenceVerification.id)
                .join(Evidence, EvidenceVerification.evidence_id == Evidence.id)
                .where(
                    Evidence.assignment_id == assignment.id,
                    EvidenceVerification.verifier_id == actor_id,
                )
                .limit(1)
            )
            if ver_hit is not None:
                return "Conflict of interest: you verified evidence on this assessment"

        if "CONSISTENCY_REVIEWER" in excluded:
            study_hit = self.db.scalar(
                select(ReviewerAssignment.id)
                .where(
                    ReviewerAssignment.assignment_id == assignment.id,
                    ReviewerAssignment.reviewer_id == actor_id,
                )
                .limit(1)
            )
            if study_hit is not None:
                return "Conflict of interest: you reviewed this assessment in the quality study"

        if appeal.subject_type == "TRAINING_PLAN" and "TRAINING_REVIEWER" in excluded:
            plan_hit = self.db.scalar(
                select(TrainingPlan.id)
                .where(
                    TrainingPlan.assignment_id == assignment.id,
                    TrainingPlan.reviewed_by == actor_id,
                )
                .limit(1)
            )
            if plan_hit is not None:
                return "Conflict of interest: you approved the training plan on this assessment"
            enrol_hit = self.db.scalar(
                select(TrainingEnrolmentEvent.id)
                .join(
                    TrainingEnrolment,
                    TrainingEnrolmentEvent.enrolment_id == TrainingEnrolment.id,
                )
                .join(
                    TrainingRecommendation,
                    TrainingEnrolment.plan_recommendation_id == TrainingRecommendation.id,
                )
                .join(TrainingPlan, TrainingRecommendation.plan_id == TrainingPlan.id)
                .where(
                    TrainingPlan.assignment_id == assignment.id,
                    TrainingEnrolmentEvent.actor_id == actor_id,
                    TrainingEnrolmentEvent.role != "WORKER",
                )
                .limit(1)
            )
            if enrol_hit is not None:
                return "Conflict of interest: you acted on training enrolments for this assessment"

        return None

    def _to_worker_read(
        self, appeal: WorkerAppeal, assn: AssessmentAssignment
    ) -> WorkerAppealRead:
        return WorkerAppealRead(
            id=appeal.id,
            assignment_id=appeal.assignment_id,
            qualification_code=assn.qualification.code if assn.qualification else "",
            qualification_title=assn.qualification.title if assn.qualification else "",
            subject_type=cast(AppealSubjectType, appeal.subject_type),
            category=cast(OtherAppealCategory | None, appeal.category),
            subject_ref=appeal.subject_ref,
            reason=appeal.reason,
            status=cast(AppealStatus, appeal.status),
            response_text=appeal.response_text,
            responded_at=appeal.responded_at,
            closed_at=appeal.closed_at,
            version=appeal.version,
            created_at=appeal.created_at,
            updated_at=appeal.updated_at,
            disclaimer=APPEAL_RESPONSE_DISCLAIMER,
        )

    def _to_handler_read(
        self, appeal: WorkerAppeal, assn: AssessmentAssignment
    ) -> HandlerAppealRead:
        worker_user = assn.worker.user if assn.worker else None
        events = [
            AppealEventRead(
                id=ev.id,
                appeal_id=ev.appeal_id,
                from_status=ev.from_status,
                to_status=ev.to_status,
                actor_id=ev.actor_id,
                role=ev.role,
                note=ev.note,
                at=ev.at,
            )
            for ev in (appeal.events or [])
        ]
        hint = (
            CATEGORY_ROUTING_HINTS.get(appeal.category)
            if appeal.category
            else CATEGORY_ROUTING_HINTS["other"]
        )
        return HandlerAppealRead(
            id=appeal.id,
            assignment_id=appeal.assignment_id,
            qualification_code=assn.qualification.code if assn.qualification else "",
            qualification_title=assn.qualification.title if assn.qualification else "",
            subject_type=cast(AppealSubjectType, appeal.subject_type),
            category=cast(OtherAppealCategory | None, appeal.category),
            subject_ref=appeal.subject_ref,
            reason=appeal.reason,
            status=cast(AppealStatus, appeal.status),
            response_text=appeal.response_text,
            responded_at=appeal.responded_at,
            closed_at=appeal.closed_at,
            version=appeal.version,
            created_at=appeal.created_at,
            updated_at=appeal.updated_at,
            disclaimer=APPEAL_RESPONSE_DISCLAIMER,
            worker_id=appeal.worker_id,
            worker_display_name=(
                worker_user.name if worker_user else f"Worker #{appeal.worker_id}"
            ),
            assigned_to=appeal.assigned_to,
            internal_note=appeal.internal_note,
            responded_by=appeal.responded_by,
            category_routing_hint=hint,
            events=events,
        )

    def _notify_appeal_handlers(
        self, *, assn: AssessmentAssignment, appeal: WorkerAppeal
    ) -> None:
        nsvc = NotificationService(self.db)
        recipient_ids: set[int] = set(
            self.db.scalars(
                select(User.id)
                .join(Role, User.role_id == Role.id)
                .where(Role.name == "ADMIN", User.status == "ACTIVE")
            ).all()
        )
        reviewer_ids = list(
            self.db.scalars(
                select(AwardingReviewerAssignment.reviewer_user_id).where(
                    AwardingReviewerAssignment.assignment_id == assn.id,
                    AwardingReviewerAssignment.active.is_(True),
                )
            ).all()
        )
        recipient_ids.update(reviewer_ids)
        if appeal.subject_type != "REPORT_DECISION" and assn.assessor is not None:
            recipient_ids.add(assn.assessor.user_id)

        for uid in sorted(recipient_ids):
            nsvc.create_notification(
                user_id=uid,
                notification_type="APPEAL_SUBMITTED",
                entity_type="worker_appeal",
                entity_id=str(appeal.id),
                deep_link="/appeals",
                dedup_key=f"appeal_open:{appeal.id}:u:{uid}",
            )

    # ------------------------------------------------------------------
    # Worker Actions
    # ------------------------------------------------------------------

    def create_appeal(
        self, ctx: RequestContext, payload: AppealCreateRequest
    ) -> WorkerAppealRead:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Only workers may raise appeals")
        profile = self._get_worker_profile_for_user(ctx.user.id)
        assn = self._load_assignment_or_404(payload.assignment_id)
        if assn.worker_id != profile.id:
            raise ForbiddenError("You can only raise appeals for your own assessments")

        ref_val = payload.subject_ref
        if payload.subject_type == "REPORT_DECISION":
            final_report = self.db.scalar(
                select(AssessmentReport).where(
                    AssessmentReport.assignment_id == assn.id,
                    AssessmentReport.status == "FINAL",
                )
            )
            if final_report is None:
                raise ConflictError(
                    "Decision appeals can only be raised after the final decision is released."
                )
            if ref_val is not None and ref_val != str(final_report.id):
                raise BadRequestError("Referenced report does not match the released final report.")
            ref_val = ref_val or str(final_report.id)
        elif payload.subject_type == "GAP_RESULT":
            approved_gap = self.db.scalar(
                select(SkillGapRun).where(
                    SkillGapRun.assignment_id == assn.id,
                    SkillGapRun.status == "APPROVED",
                )
            )
            if approved_gap is None:
                raise ConflictError(
                    "Skill-gap appeals can only be raised after the gap report is released."
                )
            if ref_val is not None:
                try:
                    ref_int = int(ref_val)
                except ValueError as exc:
                    raise BadRequestError("Invalid skill-gap reference id.") from exc
                match_run = ref_int == approved_gap.id
                match_crit = (
                    self.db.scalar(
                        select(SkillGapResult.id).where(
                            SkillGapResult.run_id == approved_gap.id,
                            SkillGapResult.id == ref_int,
                        )
                    )
                    is not None
                )
                if not (match_run or match_crit):
                    raise BadRequestError(
                        "Referenced gap item does not belong to your released skill-gap run."
                    )
        elif payload.subject_type == "TRAINING_PLAN":
            approved_plan = self.db.scalar(
                select(TrainingPlan).where(
                    TrainingPlan.assignment_id == assn.id,
                    TrainingPlan.status == "APPROVED",
                )
            )
            if approved_plan is None:
                raise ConflictError(
                    "Training appeals can only be raised after the approved training plan "
                    "is released."
                )
            if ref_val is not None:
                try:
                    ref_int = int(ref_val)
                except ValueError as exc:
                    raise BadRequestError("Invalid training plan reference id.") from exc
                match_plan = ref_int == approved_plan.id
                match_rec = (
                    self.db.scalar(
                        select(TrainingRecommendation.id).where(
                            TrainingRecommendation.plan_id == approved_plan.id,
                            TrainingRecommendation.id == ref_int,
                        )
                    )
                    is not None
                )
                if not (match_plan or match_rec):
                    raise BadRequestError(
                        "Referenced training item does not belong to your released training plan."
                    )

        # Check active duplicate
        dup = self.db.scalar(
            select(WorkerAppeal.id).where(
                WorkerAppeal.worker_id == profile.id,
                WorkerAppeal.assignment_id == assn.id,
                WorkerAppeal.subject_type == payload.subject_type,
                func.coalesce(WorkerAppeal.subject_ref, "") == (ref_val or ""),
                WorkerAppeal.status.in_(("OPEN", "UNDER_REVIEW")),
            )
        )
        if dup is not None:
            raise ConflictError("An open appeal already exists for this item.")

        now = datetime.now(UTC)
        appeal = WorkerAppeal(
            worker_id=profile.id,
            assignment_id=assn.id,
            subject_type=payload.subject_type,
            category=payload.category,
            subject_ref=ref_val,
            reason=payload.reason,
            status="OPEN",
            version=1,
            created_at=now,
            updated_at=now,
        )
        try:
            with self.db.begin_nested():
                self.db.add(appeal)
                self.db.flush()
        except IntegrityError as exc:
            raise ConflictError("An open appeal already exists for this item.") from exc

        self.db.add(
            WorkerAppealEvent(
                appeal_id=appeal.id,
                from_status=None,
                to_status="OPEN",
                actor_id=ctx.user.id,
                role="WORKER",
                note=None,
                at=now,
            )
        )
        self._notify_appeal_handlers(assn=assn, appeal=appeal)
        self.audit.log(
            actor_id=ctx.user.id,
            action="WORKER_APPEAL_CREATED",
            entity="worker_appeal",
            entity_id=appeal.id,
            new={
                "assignment_id": assn.id,
                "subject_type": payload.subject_type,
                "category": payload.category,
                "status": "OPEN",
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(appeal)
        return self._to_worker_read(appeal, assn)

    def list_worker_appeals(self, ctx: RequestContext) -> list[WorkerAppealRead]:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Only workers can view this endpoint")
        profile = self._get_worker_profile_for_user(ctx.user.id)
        rows = list(
            self.db.scalars(
                select(WorkerAppeal)
                .where(WorkerAppeal.worker_id == profile.id)
                .order_by(WorkerAppeal.created_at.desc(), WorkerAppeal.id.desc())
            ).all()
        )
        out: list[WorkerAppealRead] = []
        for r in rows:
            assn = self._load_assignment_or_404(r.assignment_id)
            out.append(self._to_worker_read(r, assn))
        return out

    def withdraw_worker_appeal(
        self,
        ctx: RequestContext,
        appeal_id: int,
        payload: AppealWithdrawRequest,
    ) -> WorkerAppealRead:
        if ctx.user.role != "WORKER":
            raise ForbiddenError("Only workers may withdraw their appeals")
        profile = self._get_worker_profile_for_user(ctx.user.id)
        appeal = self.db.scalar(
            select(WorkerAppeal).where(WorkerAppeal.id == appeal_id).with_for_update()
        )
        if appeal is None or appeal.worker_id != profile.id:
            raise NotFoundError("Appeal not found")
        assn = self._load_assignment_or_404(appeal.assignment_id)

        if appeal.status == "WITHDRAWN":
            return self._to_worker_read(appeal, assn)
        if appeal.version != payload.expected_version:
            raise ConflictError("Appeal was modified concurrently; refresh and retry.")
        if appeal.status not in {"OPEN", "UNDER_REVIEW"}:
            raise ConflictError(f"Appeal cannot be withdrawn in status {appeal.status}.")

        old_status = appeal.status
        now = datetime.now(UTC)
        appeal.status = "WITHDRAWN"
        appeal.closed_at = now
        appeal.updated_at = now
        appeal.version += 1

        self.db.add(
            WorkerAppealEvent(
                appeal_id=appeal.id,
                from_status=old_status,
                to_status="WITHDRAWN",
                actor_id=ctx.user.id,
                role="WORKER",
                note=None,
                at=now,
            )
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="WORKER_APPEAL_WITHDRAWN",
            entity="worker_appeal",
            entity_id=appeal.id,
            old={"status": old_status},
            new={"status": "WITHDRAWN", "version": appeal.version},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(appeal)
        return self._to_worker_read(appeal, assn)

    # ------------------------------------------------------------------
    # Handler Actions (ADMIN / AWARDING_REVIEWER / ASSESSOR triage)
    # ------------------------------------------------------------------

    def _require_handler_view_access(
        self, ctx: RequestContext, appeal: WorkerAppeal, assn: AssessmentAssignment
    ) -> None:
        if ctx.user.role in {"ADMIN", "AWARDING_REVIEWER"}:
            return
        if ctx.user.role == "ASSESSOR":
            if not assn.assessor or assn.assessor.user_id != ctx.user.id:
                raise ForbiddenError("You are not the assigned assessor for this appeal")
            if appeal.subject_type == "REPORT_DECISION":
                raise ForbiddenError(
                    "Decision appeals are handled exclusively by Admin or independent "
                    "Awarding Reviewers"
                )
            return
        raise ForbiddenError("Insufficient permissions to view appeals queue")

    def list_appeals_handler(
        self,
        ctx: RequestContext,
        *,
        status_filter: str | None = None,
        subject_type: str | None = None,
    ) -> list[HandlerAppealRead]:
        if ctx.user.role not in {"ADMIN", "AWARDING_REVIEWER", "ASSESSOR"}:
            raise ForbiddenError("Handler role required")

        q = (
            select(WorkerAppeal)
            .options(selectinload(WorkerAppeal.events))
            .order_by(WorkerAppeal.created_at.desc(), WorkerAppeal.id.desc())
        )
        if status_filter:
            q = q.where(WorkerAppeal.status == status_filter)
        if subject_type:
            q = q.where(WorkerAppeal.subject_type == subject_type)

        rows = list(self.db.scalars(q).all())
        out: list[HandlerAppealRead] = []
        for r in rows:
            assn = self._load_assignment_or_404(r.assignment_id)
            if ctx.user.role == "ASSESSOR":
                if not assn.assessor or assn.assessor.user_id != ctx.user.id:
                    continue
                if r.subject_type == "REPORT_DECISION":
                    continue
            out.append(self._to_handler_read(r, assn))
        return out

    def get_appeal_handler(
        self, ctx: RequestContext, appeal_id: int
    ) -> HandlerAppealRead:
        appeal = self.db.scalar(
            select(WorkerAppeal)
            .where(WorkerAppeal.id == appeal_id)
            .options(selectinload(WorkerAppeal.events))
        )
        if appeal is None:
            raise NotFoundError("Appeal not found")
        assn = self._load_assignment_or_404(appeal.assignment_id)
        self._require_handler_view_access(ctx, appeal, assn)
        return self._to_handler_read(appeal, assn)

    def start_review(
        self,
        ctx: RequestContext,
        appeal_id: int,
        payload: AppealStartReviewRequest,
    ) -> HandlerAppealRead:
        appeal = self.db.scalar(
            select(WorkerAppeal)
            .where(WorkerAppeal.id == appeal_id)
            .options(selectinload(WorkerAppeal.events))
            .with_for_update()
        )
        if appeal is None:
            raise NotFoundError("Appeal not found")
        assn = self._load_assignment_or_404(appeal.assignment_id)
        self._require_handler_view_access(ctx, appeal, assn)

        if appeal.status == "UNDER_REVIEW":
            return self._to_handler_read(appeal, assn)
        if appeal.version != payload.expected_version:
            raise ConflictError("Appeal version is stale; refresh first.")
        if appeal.status != "OPEN":
            raise ConflictError(f"Cannot start review from status {appeal.status}.")

        now = datetime.now(UTC)
        appeal.status = "UNDER_REVIEW"
        appeal.assigned_to = ctx.user.id
        appeal.updated_at = now
        appeal.version += 1

        self.db.add(
            WorkerAppealEvent(
                appeal_id=appeal.id,
                from_status="OPEN",
                to_status="UNDER_REVIEW",
                actor_id=ctx.user.id,
                role=ctx.user.role,
                note=payload.note,
                at=now,
            )
        )
        if assn.worker and assn.worker.user_id:
            NotificationService(self.db).create_notification(
                user_id=assn.worker.user_id,
                notification_type="APPEAL_UPDATED",
                entity_type="worker_appeal",
                entity_id=str(appeal.id),
                deep_link="/worker/appeals",
                dedup_key=f"appeal_upd:{appeal.id}:UNDER_REVIEW",
            )
        self.audit.log(
            actor_id=ctx.user.id,
            action="WORKER_APPEAL_REVIEW_STARTED",
            entity="worker_appeal",
            entity_id=appeal.id,
            old={"status": "OPEN"},
            new={"status": "UNDER_REVIEW", "version": appeal.version},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return self.get_appeal_handler(ctx, appeal.id)

    def add_internal_note(
        self,
        ctx: RequestContext,
        appeal_id: int,
        payload: AppealInternalNoteRequest,
    ) -> HandlerAppealRead:
        appeal = self.db.scalar(
            select(WorkerAppeal)
            .where(WorkerAppeal.id == appeal_id)
            .options(selectinload(WorkerAppeal.events))
            .with_for_update()
        )
        if appeal is None:
            raise NotFoundError("Appeal not found")
        assn = self._load_assignment_or_404(appeal.assignment_id)
        self._require_handler_view_access(ctx, appeal, assn)

        if appeal.version != payload.expected_version:
            raise ConflictError("Appeal version is stale; refresh first.")
        if appeal.status in {"CLOSED", "WITHDRAWN"}:
            raise ConflictError(f"Cannot add notes when status is {appeal.status}.")

        now = datetime.now(UTC)
        appeal.internal_note = (
            f"{appeal.internal_note}\n[{ctx.user.role}] {payload.note}".strip()
            if appeal.internal_note
            else f"[{ctx.user.role}] {payload.note}"
        )[: settings.APPEAL_INTERNAL_NOTE_MAX_LENGTH]
        appeal.updated_at = now
        appeal.version += 1

        self.db.add(
            WorkerAppealEvent(
                appeal_id=appeal.id,
                from_status=appeal.status,
                to_status=appeal.status,
                actor_id=ctx.user.id,
                role=ctx.user.role,
                note=payload.note,
                at=now,
            )
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="WORKER_APPEAL_INTERNAL_NOTE_ADDED",
            entity="worker_appeal",
            entity_id=appeal.id,
            new={"version": appeal.version},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return self.get_appeal_handler(ctx, appeal.id)

    def respond_to_appeal(
        self,
        ctx: RequestContext,
        appeal_id: int,
        payload: AppealRespondRequest,
    ) -> HandlerAppealRead:
        # Override 3: Assessors may ONLY add internal notes; response MUST come from ADMIN
        # or non-COI AWARDING_REVIEWER.
        if ctx.user.role not in {"ADMIN", "AWARDING_REVIEWER"}:
            raise ForbiddenError(
                "Only administrators or independent awarding reviewers can send official "
                "appeal responses."
            )

        appeal = self.db.scalar(
            select(WorkerAppeal)
            .where(WorkerAppeal.id == appeal_id)
            .options(selectinload(WorkerAppeal.events))
            .with_for_update()
        )
        if appeal is None:
            raise NotFoundError("Appeal not found")
        assn = self._load_assignment_or_404(appeal.assignment_id)

        coi = self._coi_reason_for_appeal_response(assn, appeal, ctx.user.id)
        if coi is not None:
            raise ForbiddenError(coi)

        if (
            appeal.status == "RESPONDED"
            and appeal.responded_by == ctx.user.id
            and appeal.response_text == payload.response_text
            and not payload.close_immediately
        ):
            return self._to_handler_read(appeal, assn)

        if appeal.version != payload.expected_version:
            raise ConflictError("Appeal version is stale; refresh first.")
        if appeal.status not in {"OPEN", "UNDER_REVIEW"}:
            raise ConflictError(f"Appeal cannot be responded to from status {appeal.status}.")

        old_status = appeal.status
        now = datetime.now(UTC)
        new_status = "CLOSED" if payload.close_immediately else "RESPONDED"
        appeal.response_text = payload.response_text
        if payload.internal_note:
            appeal.internal_note = (
                f"{appeal.internal_note}\n[{ctx.user.role}] {payload.internal_note}".strip()
                if appeal.internal_note
                else f"[{ctx.user.role}] {payload.internal_note}"
            )[: settings.APPEAL_INTERNAL_NOTE_MAX_LENGTH]
        appeal.responded_by = ctx.user.id
        appeal.responded_at = now
        if payload.close_immediately:
            appeal.closed_at = now
        appeal.status = new_status
        appeal.updated_at = now
        appeal.version += 1

        self.db.add(
            WorkerAppealEvent(
                appeal_id=appeal.id,
                from_status=old_status,
                to_status=new_status,
                actor_id=ctx.user.id,
                role=ctx.user.role,
                note=payload.internal_note,
                at=now,
            )
        )
        if assn.worker and assn.worker.user_id:
            NotificationService(self.db).create_notification(
                user_id=assn.worker.user_id,
                notification_type="APPEAL_RESPONDED",
                entity_type="worker_appeal",
                entity_id=str(appeal.id),
                deep_link="/worker/appeals",
                dedup_key=f"appeal_resp:{appeal.id}:v:{appeal.version}",
            )
        self.audit.log(
            actor_id=ctx.user.id,
            action="WORKER_APPEAL_RESPONDED",
            entity="worker_appeal",
            entity_id=appeal.id,
            old={"status": old_status},
            new={"status": new_status, "version": appeal.version},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return self.get_appeal_handler(ctx, appeal.id)

    def close_appeal(
        self,
        ctx: RequestContext,
        appeal_id: int,
        payload: AppealCloseRequest,
    ) -> HandlerAppealRead:
        if ctx.user.role not in {"ADMIN", "AWARDING_REVIEWER"}:
            raise ForbiddenError(
                "Only administrators or independent awarding reviewers may close appeals."
            )

        appeal = self.db.scalar(
            select(WorkerAppeal)
            .where(WorkerAppeal.id == appeal_id)
            .options(selectinload(WorkerAppeal.events))
            .with_for_update()
        )
        if appeal is None:
            raise NotFoundError("Appeal not found")
        assn = self._load_assignment_or_404(appeal.assignment_id)

        coi = self._coi_reason_for_appeal_response(assn, appeal, ctx.user.id)
        if coi is not None:
            raise ForbiddenError(coi)

        if appeal.status == "CLOSED":
            return self._to_handler_read(appeal, assn)
        if appeal.version != payload.expected_version:
            raise ConflictError("Appeal version is stale; refresh first.")
        if appeal.status != "RESPONDED":
            raise ConflictError("An appeal must be responded to before it can be closed.")

        now = datetime.now(UTC)
        appeal.status = "CLOSED"
        appeal.closed_at = now
        appeal.updated_at = now
        appeal.version += 1
        self.db.add(
            WorkerAppealEvent(
                appeal_id=appeal.id,
                from_status="RESPONDED",
                to_status="CLOSED",
                actor_id=ctx.user.id,
                role=ctx.user.role,
                note=payload.internal_note,
                at=now,
            )
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="WORKER_APPEAL_CLOSED",
            entity="worker_appeal",
            entity_id=appeal.id,
            old={"status": "RESPONDED"},
            new={"status": "CLOSED", "version": appeal.version},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return self.get_appeal_handler(ctx, appeal.id)
