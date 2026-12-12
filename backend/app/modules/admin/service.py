from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import ConflictError, NotFoundError
from app.modules.admin.schemas import AdminDashboardKPIs, AdminUserRead
from app.modules.analytics.suppression import effective_small_cell_threshold, suppress_scalar
from app.modules.appeals.models import WorkerAppeal
from app.modules.assessments.models import AssessmentAssignment
from app.modules.assessors.models import AssessorProfile
from app.modules.assessors.repository import AssessorRepository
from app.modules.audit.service import AuditService
from app.modules.auth.repository import AuthRepository
from app.modules.evidence.models import Evidence
from app.modules.governance.models import CorrectionRequest, SystemSetting
from app.modules.qualifications.matching.models import WorkerQualificationChoice
from app.modules.qualifications.models import Qualification, QualificationVersion
from app.modules.reports.models import AssessmentReport
from app.modules.training.models import TrainingEnrolment
from app.modules.users.models import Role, User
from app.modules.workers.models import WorkerProfile
from app.modules.workers.service import RequestContext


class AdminService:
    """Admin user management (activation, role changes) and dashboard KPIs."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.auth_repo = AuthRepository(db)
        self.assessor_repo = AssessorRepository(db)
        self.audit = AuditService(db)

    def _active_admin_count(self) -> int:
        count = self.db.scalar(
            select(func.count(User.id))
            .join(Role, User.role_id == Role.id)
            .where(Role.name == "ADMIN", User.status == "ACTIVE")
        )
        return int(count or 0)

    def list_users(
        self,
        *,
        search: str | None = None,
        role: str | None = None,
        status_filter: str | None = None,
    ) -> list[AdminUserRead]:
        stmt = select(User).join(Role, User.role_id == Role.id).order_by(User.id.asc())
        if role:
            stmt = stmt.where(Role.name == role.strip().upper())
        if status_filter:
            stmt = stmt.where(User.status == status_filter.strip().upper())
        if search and search.strip():
            pattern = f"%{search.strip()}%"
            stmt = stmt.where(
                or_(
                    User.name.ilike(pattern),
                    User.email.ilike(pattern),
                    User.mobile.ilike(pattern),
                )
            )
        users = list(self.db.scalars(stmt).all())
        if not users:
            return []

        user_ids = [u.id for u in users]
        worker_rows = list(
            self.db.scalars(
                select(WorkerProfile).where(WorkerProfile.user_id.in_(user_ids))
            ).all()
        )
        worker_by_user = {w.user_id: w.id for w in worker_rows}
        assessor_rows = list(
            self.db.scalars(
                select(AssessorProfile).where(AssessorProfile.user_id.in_(user_ids))
            ).all()
        )
        assessor_by_user = {a.user_id: a.id for a in assessor_rows}

        choice_by_worker: dict[int, tuple[str, str]] = {}
        if worker_rows:
            worker_ids = [w.id for w in worker_rows]
            choice_rows = self.db.execute(
                select(
                    WorkerQualificationChoice.worker_id,
                    Qualification.code,
                    WorkerQualificationChoice.status,
                )
                .join(
                    QualificationVersion,
                    WorkerQualificationChoice.qualification_version_id == QualificationVersion.id,
                )
                .join(
                    Qualification,
                    QualificationVersion.qualification_id == Qualification.id,
                )
                .where(WorkerQualificationChoice.worker_id.in_(worker_ids))
            ).all()
            for wid, qcode, cstatus in choice_rows:
                choice_by_worker[int(wid)] = (str(qcode), str(cstatus))

        results: list[AdminUserRead] = []
        for u in users:
            wp_id = worker_by_user.get(u.id)
            choice_info = choice_by_worker.get(wp_id) if wp_id is not None else None
            results.append(
                AdminUserRead(
                    id=u.id,
                    name=u.name,
                    email=u.email,
                    mobile=u.mobile,
                    role=u.role,
                    status=u.status,
                    language=u.language,
                    otp_verified=u.otp_verified,
                    mfa_enabled=u.mfa_enabled,
                    created_at=u.created_at,
                    worker_profile_id=wp_id,
                    assessor_profile_id=assessor_by_user.get(u.id),
                    qualification_choice_code=choice_info[0] if choice_info else None,
                    qualification_choice_status=choice_info[1] if choice_info else None,
                )
            )
        return results

    def activate_user(self, ctx: RequestContext, user_id: int) -> AdminUserRead:
        user = self.auth_repo.get_user_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found")
        old_status = user.status
        user.status = "ACTIVE"
        self.audit.log(
            actor_id=ctx.user.id,
            action="ADMIN_USER_ACTIVATED",
            entity="user",
            entity_id=user.id,
            old={"status": old_status},
            new={"status": "ACTIVE"},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(user)
        return AdminUserRead(
            id=user.id,
            name=user.name,
            email=user.email,
            mobile=user.mobile,
            role=user.role,
            status=user.status,
            language=user.language,
            otp_verified=user.otp_verified,
            mfa_enabled=user.mfa_enabled,
            created_at=user.created_at,
        )

    def deactivate_user(self, ctx: RequestContext, user_id: int) -> AdminUserRead:
        user = self.auth_repo.get_user_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found")
        if user.id == ctx.user.id:
            raise ConflictError("You cannot deactivate your own admin account.")
        if user.role == "ADMIN" and user.status == "ACTIVE" and self._active_admin_count() <= 1:
            raise ConflictError("Cannot deactivate the last active administrator account.")

        assessor = self.assessor_repo.get_by_user_id(user.id)
        if assessor is not None and self.assessor_repo.has_open_assignments(assessor.id):
            raise ConflictError(
                "Cannot deactivate an assessor account that has open assessments."
            )

        now = datetime.now(UTC)
        old_status = user.status
        user.status = "INACTIVE"
        self.auth_repo.revoke_all_user_tokens(user.id, revoked_at=now)
        self.audit.log(
            actor_id=ctx.user.id,
            action="ADMIN_USER_DEACTIVATED",
            entity="user",
            entity_id=user.id,
            old={"status": old_status},
            new={"status": "INACTIVE", "tokens_revoked": True},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(user)
        return AdminUserRead(
            id=user.id,
            name=user.name,
            email=user.email,
            mobile=user.mobile,
            role=user.role,
            status=user.status,
            language=user.language,
            otp_verified=user.otp_verified,
            mfa_enabled=user.mfa_enabled,
            created_at=user.created_at,
        )

    def change_user_role(
        self, ctx: RequestContext, user_id: int, new_role: str
    ) -> AdminUserRead:
        user = self.auth_repo.get_user_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found")
        if user.id == ctx.user.id:
            raise ConflictError("You cannot change your own role.")
        if user.role == "ADMIN" and new_role != "ADMIN" and self._active_admin_count() <= 1:
            raise ConflictError("Cannot remove ADMIN role from the last active administrator.")

        if self.db.scalar(
            select(WorkerProfile.id).where(WorkerProfile.user_id == user.id).limit(1)
        ):
            raise ConflictError("Cannot change role of a user who already has a worker profile.")
        if self.db.scalar(
            select(AssessorProfile.id).where(AssessorProfile.user_id == user.id).limit(1)
        ):
            raise ConflictError("Cannot change role of a user who already has an assessor profile.")
        if self.db.scalar(
            select(AssessmentAssignment.id)
            .where(AssessmentAssignment.created_by == user.id)
            .limit(1)
        ):
            raise ConflictError("Cannot change role of a user linked to assessment assignments.")

        old_role = user.role
        target_role_obj = self.auth_repo.ensure_role(new_role)
        user.role_id = target_role_obj.id
        user.role_obj = target_role_obj
        self.auth_repo.revoke_all_user_tokens(user.id, revoked_at=datetime.now(UTC))

        self.audit.log(
            actor_id=ctx.user.id,
            action="ADMIN_USER_ROLE_CHANGED",
            entity="user",
            entity_id=user.id,
            old={"role": old_role},
            new={"role": new_role, "tokens_revoked": True},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(user)
        return AdminUserRead(
            id=user.id,
            name=user.name,
            email=user.email,
            mobile=user.mobile,
            role=user.role,
            status=user.status,
            language=user.language,
            otp_verified=user.otp_verified,
            mfa_enabled=user.mfa_enabled,
            created_at=user.created_at,
        )

    def get_dashboard_kpis(self) -> AdminDashboardKPIs:
        total_workers = int(
            self.db.scalar(
                select(func.count(User.id))
                .join(Role, User.role_id == Role.id)
                .where(Role.name == "WORKER")
            )
            or 0
        )
        total_assessors = int(
            self.db.scalar(select(func.count(AssessorProfile.id))) or 0
        )
        active_assessors = int(
            self.db.scalar(
                select(func.count(AssessorProfile.id)).where(
                    AssessorProfile.active.is_(True)
                )
            )
            or 0
        )
        total_qualifications = int(
            self.db.scalar(select(func.count(Qualification.id))) or 0
        )
        active_qualifications = int(
            self.db.scalar(
                select(func.count(func.distinct(QualificationVersion.qualification_id))).where(
                    QualificationVersion.is_active.is_(True)
                )
            )
            or 0
        )
        status_rows = self.db.execute(
            select(AssessmentAssignment.status, func.count(AssessmentAssignment.id)).group_by(
                AssessmentAssignment.status
            )
        ).all()
        by_status = {str(st): int(cnt) for st, cnt in status_rows}
        total_assignments = sum(by_status.values())

        thresh_row = self.db.scalar(
            select(SystemSetting.value_json).where(
                SystemSetting.key == "small_cell_threshold"
            )
        )
        raw_thresh = (
            thresh_row.get("value") if isinstance(thresh_row, dict) else None
        )
        threshold = effective_small_cell_threshold(
            int(raw_thresh) if raw_thresh is not None else settings.SMALL_CELL_THRESHOLD
        )

        ev_cnt = int(
            self.db.scalar(
                select(func.count(Evidence.id)).where(Evidence.status == "VERIFIED")
            )
            or 0
        )
        ev_users = int(
            self.db.scalar(
                select(func.count(func.distinct(Evidence.worker_id))).where(
                    Evidence.status == "VERIFIED"
                )
            )
            or 0
        )
        ev_safe, ev_sup, _ = suppress_scalar(
            value=ev_cnt, distinct_persons=ev_users, threshold=threshold
        )

        rep_cnt = int(
            self.db.scalar(
                select(func.count(AssessmentReport.id)).where(
                    AssessmentReport.status == "FINAL"
                )
            )
            or 0
        )
        rep_users = int(
            self.db.scalar(
                select(func.count(func.distinct(AssessmentAssignment.worker_id)))
                .select_from(AssessmentReport)
                .join(
                    AssessmentAssignment,
                    AssessmentAssignment.id == AssessmentReport.assignment_id,
                )
                .where(AssessmentReport.status == "FINAL")
            )
            or 0
        )
        rep_safe, rep_sup, _ = suppress_scalar(
            value=rep_cnt, distinct_persons=rep_users, threshold=threshold
        )

        ap_cnt = int(
            self.db.scalar(
                select(func.count(WorkerAppeal.id)).where(
                    WorkerAppeal.status.in_(("OPEN", "UNDER_REVIEW"))
                )
            )
            or 0
        )
        ap_users = int(
            self.db.scalar(
                select(func.count(func.distinct(WorkerAppeal.worker_id))).where(
                    WorkerAppeal.status.in_(("OPEN", "UNDER_REVIEW"))
                )
            )
            or 0
        )
        ap_safe, ap_sup, _ = suppress_scalar(
            value=ap_cnt, distinct_persons=ap_users, threshold=threshold
        )

        corr_cnt = int(
            self.db.scalar(
                select(func.count(CorrectionRequest.id)).where(
                    CorrectionRequest.status == "PENDING"
                )
            )
            or 0
        )

        comp_cnt = int(
            self.db.scalar(
                select(func.count(TrainingEnrolment.id)).where(
                    TrainingEnrolment.status == "COMPLETED"
                )
            )
            or 0
        )
        comp_users = int(
            self.db.scalar(
                select(func.count(func.distinct(TrainingEnrolment.worker_id))).where(
                    TrainingEnrolment.status == "COMPLETED"
                )
            )
            or 0
        )
        comp_safe, comp_sup, _ = suppress_scalar(
            value=comp_cnt, distinct_persons=comp_users, threshold=threshold
        )

        return AdminDashboardKPIs(
            total_workers=total_workers,
            total_assessors=total_assessors,
            active_assessors=active_assessors,
            total_qualifications=total_qualifications,
            active_qualifications=active_qualifications,
            total_assignments=total_assignments,
            assignments_by_status=by_status,
            suppression_threshold=threshold,
            evidence_verified_count=int(ev_safe) if ev_safe is not None else None,
            evidence_verified_suppressed=ev_sup,
            reports_final_count=int(rep_safe) if rep_safe is not None else None,
            reports_final_suppressed=rep_sup,
            open_appeals_count=int(ap_safe) if ap_safe is not None else None,
            open_appeals_suppressed=ap_sup,
            pending_corrections_count=corr_cnt,
            completed_enrolments_count=int(comp_safe) if comp_safe is not None else None,
            completed_enrolments_suppressed=comp_sup,
        )
