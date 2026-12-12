from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.rbac import CurrentUser, get_current_user
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.appeals.models import WorkerAppeal
from app.modules.assessments.models import AssessmentAssignment
from app.modules.assessors.models import AssessorCredential, AssessorProfile
from app.modules.evidence.models import Evidence
from app.modules.help.rules import (
    AdminHelpStatusInput,
    AssessorHelpStatusInput,
    NextStepItem,
    ReviewerHelpStatusInput,
    WorkerHelpStatusInput,
    compute_admin_next_steps,
    compute_assessor_next_steps,
    compute_reviewer_next_steps,
    compute_worker_next_steps,
)
from app.modules.notifications.models import NotificationDelivery
from app.modules.qualifications.matching.models import WorkerQualificationChoice
from app.modules.reports.models import AssessmentReport, AwardingReviewerAssignment
from app.modules.sync.models import SyncConflict
from app.modules.training.models import TrainingEnrolment, TrainingPlan, TrainingRecommendation
from app.modules.workers.models import Consent, WorkerProfile, WorkerSkill, WorkExperience

help_router = APIRouter(prefix="/help", tags=["Help Centre"])


@help_router.get("/next-steps", response_model=Envelope[list[dict[str, Any]]])
def get_my_next_steps(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    steps: list[NextStepItem] = []

    if current_user.role == "WORKER":
        wp = db.scalar(
            select(WorkerProfile).where(WorkerProfile.user_id == current_user.id)
        )
        if wp is not None:
            consent_rows = list(
                db.scalars(
                    select(Consent)
                    .where(Consent.user_id == current_user.id)
                    .order_by(Consent.created_at.desc(), Consent.id.desc())
                ).all()
            )
            latest_consent: dict[str, bool] = {}
            for cr in consent_rows:
                if cr.consent_type not in latest_consent:
                    latest_consent[cr.consent_type] = bool(cr.granted)
            has_req_consents = latest_consent.get("DATA", False) and latest_consent.get(
                "MEDIA", False
            )
            exp_count = int(
                db.scalar(
                    select(func.count(WorkExperience.id)).where(
                        WorkExperience.worker_id == wp.id,
                        WorkExperience.status == "SUBMITTED",
                    )
                )
                or 0
            )
            declared_cnt = int(
                db.scalar(
                    select(func.count(WorkerSkill.id)).where(
                        WorkerSkill.worker_id == wp.id,
                        WorkerSkill.status == "DECLARED",
                    )
                )
                or 0
            )
            confirmed_cnt = int(
                db.scalar(
                    select(func.count(WorkerSkill.id)).where(
                        WorkerSkill.worker_id == wp.id,
                        WorkerSkill.status == "CONFIRMED",
                    )
                )
                or 0
            )
            has_choice = (
                db.scalar(
                    select(WorkerQualificationChoice.id).where(
                        WorkerQualificationChoice.worker_id == wp.id
                    )
                )
                is not None
            )
            latest_assn = db.scalar(
                select(AssessmentAssignment)
                .where(AssessmentAssignment.worker_id == wp.id)
                .order_by(AssessmentAssignment.id.desc())
                .limit(1)
            )
            has_released = (
                db.scalar(
                    select(AssessmentReport.id)
                    .join(
                        AssessmentAssignment,
                        AssessmentReport.assignment_id == AssessmentAssignment.id,
                    )
                    .where(
                        AssessmentAssignment.worker_id == wp.id,
                        AssessmentReport.status == "FINAL",
                    )
                    .limit(1)
                )
                is not None
            )
            approved_tr = int(
                db.scalar(
                    select(func.count(TrainingRecommendation.id))
                    .join(TrainingPlan, TrainingRecommendation.plan_id == TrainingPlan.id)
                    .join(
                        AssessmentAssignment,
                        TrainingPlan.assignment_id == AssessmentAssignment.id,
                    )
                    .where(
                        AssessmentAssignment.worker_id == wp.id,
                        TrainingPlan.status == "APPROVED",
                        TrainingRecommendation.decision == "APPROVED",
                    )
                )
                or 0
            )
            tr_enr = int(
                db.scalar(
                    select(func.count(TrainingEnrolment.id)).where(
                        TrainingEnrolment.worker_id == wp.id
                    )
                )
                or 0
            )
            pct = 0
            for cond in (
                bool(wp.trade),
                wp.years_experience is not None,
                bool(wp.location),
                has_req_consents,
            ):
                if cond:
                    pct += 25
            steps = compute_worker_next_steps(
                WorkerHelpStatusInput(
                    profile_completion_pct=pct,
                    has_required_consents=has_req_consents,
                    submitted_experiences=exp_count,
                    declared_skills=declared_cnt,
                    confirmed_skills=confirmed_cnt,
                    has_qualification_choice=has_choice,
                    assignment_status=latest_assn.status if latest_assn else None,
                    has_released_report=has_released,
                    approved_training_modules=approved_tr,
                    training_enrolments=tr_enr,
                )
            )
    elif current_user.role == "ASSESSOR":
        ap = db.scalar(
            select(AssessorProfile).where(AssessorProfile.user_id == current_user.id)
        )
        if ap is not None:
            assn_ids = list(
                db.scalars(
                    select(AssessmentAssignment.id).where(
                        AssessmentAssignment.assessor_id == ap.id
                    )
                ).all()
            )
            if assn_ids:
                ev_pend = int(
                    db.scalar(
                        select(func.count(Evidence.id)).where(
                            Evidence.assignment_id.in_(assn_ids),
                            Evidence.status == "READY_FOR_VERIFICATION",
                        )
                    )
                    or 0
                )
                in_prog = int(
                    db.scalar(
                        select(func.count(AssessmentAssignment.id)).where(
                            AssessmentAssignment.id.in_(assn_ids),
                            AssessmentAssignment.status == "IN_PROGRESS",
                        )
                    )
                    or 0
                )
                conflicts = int(
                    db.scalar(
                        select(func.count(SyncConflict.id)).where(
                            SyncConflict.assignment_id.in_(assn_ids),
                            SyncConflict.status == "OPEN",
                        )
                    )
                    or 0
                )
                gap_pend = int(
                    db.scalar(
                        select(func.count(AssessmentAssignment.id)).where(
                            AssessmentAssignment.id.in_(assn_ids),
                            AssessmentAssignment.status.in_(
                                ("SUBMITTED_BY_ASSESSOR", "UNDER_REVIEW")
                            ),
                        )
                    )
                    or 0
                )
                rep_ready = int(
                    db.scalar(
                        select(func.count(AssessmentAssignment.id)).where(
                            AssessmentAssignment.id.in_(assn_ids),
                            AssessmentAssignment.status == "GAP_ANALYSIS_DONE",
                        )
                    )
                    or 0
                )
                appeals_open = int(
                    db.scalar(
                        select(func.count(WorkerAppeal.id)).where(
                            WorkerAppeal.assignment_id.in_(assn_ids),
                            WorkerAppeal.subject_type != "REPORT_DECISION",
                            WorkerAppeal.status.in_(("OPEN", "UNDER_REVIEW")),
                        )
                    )
                    or 0
                )
                steps = compute_assessor_next_steps(
                    AssessorHelpStatusInput(
                        pending_evidence_verifications=ev_pend,
                        in_progress_assessments=in_prog,
                        open_sync_conflicts=conflicts,
                        gap_analysis_pending_assignments=gap_pend,
                        reports_ready_to_submit=rep_ready,
                        open_non_decision_appeals=appeals_open,
                    )
                )
    elif current_user.role == "ADMIN":
        awaiting_rev_rows = db.scalars(
            select(AssessmentAssignment.id)
            .join(AssessmentReport, AssessmentReport.assignment_id == AssessmentAssignment.id)
            .where(
                AssessmentAssignment.status == "AWAITING_FINAL_DECISION",
                AssessmentReport.status == "SUBMITTED",
            )
        ).all()
        awaiting_rev = 0
        for aid in awaiting_rev_rows:
            cnt = int(
                db.scalar(
                    select(func.count(AwardingReviewerAssignment.id)).where(
                        AwardingReviewerAssignment.assignment_id == aid,
                        AwardingReviewerAssignment.active.is_(True),
                    )
                )
                or 0
            )
            if cnt == 0:
                awaiting_rev += 1

        open_app = int(
            db.scalar(
                select(func.count(WorkerAppeal.id)).where(
                    WorkerAppeal.status.in_(("OPEN", "UNDER_REVIEW"))
                )
            )
            or 0
        )
        failed_pdfs = int(
            db.scalar(
                select(func.count(AssessmentReport.id)).where(
                    AssessmentReport.pdf_status == "FAILED"
                )
            )
            or 0
        )
        failed_del = int(
            db.scalar(
                select(func.count(NotificationDelivery.id)).where(
                    NotificationDelivery.status == "FAILED"
                )
            )
            or 0
        )
        pend_creds = int(
            db.scalar(
                select(func.count(AssessorCredential.id)).where(
                    AssessorCredential.status == "PENDING"
                )
            )
            or 0
        )
        steps = compute_admin_next_steps(
            AdminHelpStatusInput(
                awaiting_reviewer_assignments=awaiting_rev,
                open_appeals=open_app,
                failed_report_pdfs=failed_pdfs,
                failed_notification_deliveries=failed_del,
                pending_assessor_credentials=pend_creds,
            )
        )
    elif current_user.role == "AWARDING_REVIEWER":
        rep_queue = int(
            db.scalar(
                select(func.count(AssessmentReport.id))
                .join(
                    AwardingReviewerAssignment,
                    AwardingReviewerAssignment.assignment_id == AssessmentReport.assignment_id,
                )
                .join(
                    AssessmentAssignment,
                    AssessmentReport.assignment_id == AssessmentAssignment.id,
                )
                .where(
                    AwardingReviewerAssignment.reviewer_user_id == current_user.id,
                    AwardingReviewerAssignment.active.is_(True),
                    AssessmentAssignment.status == "AWAITING_FINAL_DECISION",
                    AssessmentReport.status == "SUBMITTED",
                )
            )
            or 0
        )
        open_dec_app = int(
            db.scalar(
                select(func.count(WorkerAppeal.id)).where(
                    WorkerAppeal.status.in_(("OPEN", "UNDER_REVIEW")),
                    WorkerAppeal.subject_type == "REPORT_DECISION",
                )
            )
            or 0
        )
        steps = compute_reviewer_next_steps(
            ReviewerHelpStatusInput(
                reports_awaiting_decision=rep_queue,
                open_decision_appeals=open_dec_app,
            )
        )

    return success_response([asdict(s) for s in steps])
