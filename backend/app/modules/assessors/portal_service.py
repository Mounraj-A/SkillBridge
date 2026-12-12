from datetime import UTC, datetime, timedelta
from typing import Literal, cast

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import settings
from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.rbac import ensure_worker_access
from app.core.storage import ObjectStorage
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentStatusHistory,
    DocumentAccessLog,
    Notification,
)
from app.modules.assessments.repository import AssessmentRepository
from app.modules.assessments.schemas import (
    AssessmentAssignmentRead,
    AssessmentMode,
    AssessmentScheduleRequest,
    AssessmentStatusHistoryRead,
    AssessmentTaskRead,
)
from app.modules.assessments.service import AssessmentService
from app.modules.assessments.state_machine import (
    TERMINAL_ASSESSMENT_STATUSES,
    assert_valid_transition,
)
from app.modules.assessors.models import AssessorProfile
from app.modules.assessors.portal_schemas import (
    AssessorAssignmentHistoryItem,
    AssessorCandidateDetailRead,
    AssessorCandidatePage,
    AssessorCandidateProfileRead,
    AssessorCandidateSkillRead,
    AssessorCandidateSummaryRead,
    AssessorCurrentAssignmentRead,
    AssessorDashboardRead,
    AssessorDocumentMetaRead,
    AssessorDocumentUrlRead,
    AssessorMatchSummaryRead,
    AssessorQualificationChoiceSummary,
    AssessorWorkExperienceRead,
    ConfirmQualificationRequest,
    FlagMismatchRequest,
    QualificationReviewActionResponse,
    RequestMoreInfoRequest,
)
from app.modules.assessors.repository import AssessorRepository
from app.modules.assessors.schemas import AssessorAvailabilityRead
from app.modules.audit.service import AuditService
from app.modules.qualifications.matching.models import WorkerQualificationChoice
from app.modules.qualifications.matching.repository import MatchingRepository
from app.modules.qualifications.matching.schemas import ChoiceStatus
from app.modules.qualifications.matching.service import (
    SUGGESTION_DISCLAIMER,
    _to_match_item,
)
from app.modules.qualifications.models import Qualification
from app.modules.users.models import Role, User
from app.modules.workers.models import WorkerDocument, WorkerProfile
from app.modules.workers.repository import WorkerRepository
from app.modules.workers.service import RequestContext, compute_profile_completion


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class AssessorPortalService:
    """Assessor dashboard, candidate review, document signed-URL access, and scheduling."""

    def __init__(self, db: Session, storage: ObjectStorage | None = None) -> None:
        self.db = db
        self.storage = storage
        self.assessor_repo = AssessorRepository(db)
        self.assessment_repo = AssessmentRepository(db)
        self.worker_repo = WorkerRepository(db)
        self.matching_repo = MatchingRepository(db)
        self.audit = AuditService(db)

    def _require_own_profile(self, user_id: int) -> AssessorProfile | None:
        return self.assessor_repo.get_by_user_id(user_id)

    def _get_authorized_assignment(
        self,
        ctx: RequestContext,
        assignment_id: int,
        *,
        require_open_for_docs: bool = False,
    ) -> AssessmentAssignment:
        assignment = self.assessment_repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")

        assessor = self._require_own_profile(ctx.user.id)
        if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
            raise ForbiddenError("You can only access candidates assigned to you.")

        if assignment.status == "CANCELLED":
            raise ForbiddenError("Cancelled assessment assignments do not grant candidate access.")

        cutoff = datetime.now(UTC) - timedelta(days=settings.ASSESSOR_POST_COMPLETION_READ_DAYS)
        if assignment.status in {"APPROVED", "REJECTED"}:
            updated_utc = (
                assignment.updated_at.replace(tzinfo=UTC)
                if assignment.updated_at.tzinfo is None
                else assignment.updated_at.astimezone(UTC)
            )
            if updated_utc < cutoff:
                raise ForbiddenError(
                    "Post-completion read-only window for this candidate has expired."
                )

        # Explicitly enforce shared RBAC helper (never bypassed/loosened).
        ensure_worker_access(
            self.db,
            actor=ctx.user,
            worker_user_id=assignment.worker.user_id,
            worker_id=assignment.worker_id,
        )

        if require_open_for_docs and assignment.status in TERMINAL_ASSESSMENT_STATUSES:
            raise ForbiddenError(
                "Document URLs are only available while the assessment assignment is open."
            )

        return assignment

    def _check_version(self, assignment: AssessmentAssignment, expected: int | None) -> None:
        if expected is not None and assignment.version != expected:
            raise ConflictError(
                "Assessment assignment was modified concurrently (version mismatch). "
                "Please refresh and retry."
            )

    def _commit_with_optimistic_lock(self) -> None:
        try:
            self.db.commit()
        except StaleDataError as exc:
            self.db.rollback()
            raise ConflictError(
                "Assessment assignment was modified concurrently (version mismatch). "
                "Please refresh and retry."
            ) from exc

    def get_dashboard(self, ctx: RequestContext) -> AssessorDashboardRead:
        unread = (
            self.db.query(Notification)
            .filter(Notification.user_id == ctx.user.id, Notification.read_at.is_(None))
            .count()
        )
        profile = self._require_own_profile(ctx.user.id)
        if profile is None:
            return AssessorDashboardRead(
                assigned=0,
                pending=0,
                scheduled=0,
                in_progress=0,
                completed=0,
                reassessment_requested=0,
                unread_notifications=unread,
                pending_evidence_verification=0,
                pending_evidence_verification_available=False,
                pending_evidence_verification_note=(
                    "Pending evidence verification is not available yet "
                    "(awaiting evidence verification module)."
                ),
            )

        rows = self.assessment_repo.list_assignments(assessor_id=profile.id)
        non_cancelled = [r for r in rows if r.status != "CANCELLED"]
        pending_statuses = {
            "PROFILE_SUBMITTED",
            "QUALIFICATION_UNDER_REVIEW",
            "ASSESSMENT_ASSIGNED",
        }
        return AssessorDashboardRead(
            assigned=len(non_cancelled),
            pending=sum(
                1
                for r in non_cancelled
                if r.status in pending_statuses and r.scheduled_at is None
            ),
            scheduled=sum(1 for r in non_cancelled if r.status == "SCHEDULED"),
            in_progress=sum(1 for r in non_cancelled if r.status == "IN_PROGRESS"),
            completed=sum(1 for r in non_cancelled if r.status in {"APPROVED", "REJECTED"}),
            reassessment_requested=sum(
                1 for r in non_cancelled if r.status == "REASSESSMENT_REQUIRED"
            ),
            unread_notifications=unread,
            pending_evidence_verification=0,
            pending_evidence_verification_available=False,
            pending_evidence_verification_note=(
                "Pending evidence verification is not available yet "
                "(awaiting evidence verification module)."
            ),
        )

    def list_candidates(
        self,
        ctx: RequestContext,
        *,
        q: str | None = None,
        trade: str | None = None,
        qualification: str | None = None,
        status_filter: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> AssessorCandidatePage:
        capped_size = max(1, min(page_size, 50))
        assessor = self._require_own_profile(ctx.user.id)
        if assessor is None or not assessor.active:
            return AssessorCandidatePage(items=[], total=0, page=page, page_size=capped_size)

        cutoff = datetime.now(UTC) - timedelta(days=settings.ASSESSOR_POST_COMPLETION_READ_DAYS)
        stmt = (
            select(AssessmentAssignment)
            .join(WorkerProfile, AssessmentAssignment.worker_id == WorkerProfile.id)
            .join(User, WorkerProfile.user_id == User.id)
            .join(Qualification, AssessmentAssignment.qualification_id == Qualification.id)
            .where(
                AssessmentAssignment.assessor_id == assessor.id,
                or_(
                    AssessmentAssignment.status.notin_(("CANCELLED", "APPROVED", "REJECTED")),
                    and_(
                        AssessmentAssignment.status.in_(("APPROVED", "REJECTED")),
                        AssessmentAssignment.updated_at >= cutoff,
                    ),
                ),
            )
            .options(
                selectinload(AssessmentAssignment.worker).selectinload(WorkerProfile.user),
                selectinload(AssessmentAssignment.qualification),
                selectinload(AssessmentAssignment.qualification_version),
            )
        )

        if q and q.strip():
            escaped_q = _escape_like(q.strip())
            stmt = stmt.where(User.name.ilike(f"%{escaped_q}%", escape="\\"))
        if trade and trade.strip():
            escaped_t = _escape_like(trade.strip())
            stmt = stmt.where(WorkerProfile.trade.ilike(f"%{escaped_t}%", escape="\\"))
        if qualification and qualification.strip():
            escaped_qual = _escape_like(qualification.strip())
            stmt = stmt.where(
                or_(
                    Qualification.code.ilike(f"%{escaped_qual}%", escape="\\"),
                    Qualification.title.ilike(f"%{escaped_qual}%", escape="\\"),
                )
            )
        if status_filter and status_filter.strip():
            stmt = stmt.where(AssessmentAssignment.status == status_filter.strip())

        stmt = stmt.order_by(AssessmentAssignment.updated_at.desc(), AssessmentAssignment.id.desc())
        all_rows = list(self.db.scalars(stmt).all())
        total = len(all_rows)
        offset = (page - 1) * capped_size
        page_rows = all_rows[offset : offset + capped_size]

        worker_ids = [r.worker_id for r in page_rows]
        choice_by_worker: dict[int, WorkerQualificationChoice] = {}
        if worker_ids:
            choices = self.db.scalars(
                select(WorkerQualificationChoice).where(
                    WorkerQualificationChoice.worker_id.in_(worker_ids)
                )
            ).all()
            choice_by_worker = {c.worker_id: c for c in choices}

        items = [
            AssessorCandidateSummaryRead(
                assignment_id=r.id,
                worker_id=r.worker_id,
                worker_name=r.worker.user.name,
                worker_trade=r.worker.trade,
                worker_location=r.worker.location,
                qualification_id=r.qualification_id,
                qualification_code=r.qualification.code,
                qualification_title=r.qualification.title,
                qualification_version=r.qualification_version.version,
                is_illustrative=r.qualification.is_illustrative,
                status=r.status,
                choice_status=(
                    cast(ChoiceStatus, choice_by_worker[r.worker_id].status)
                    if r.worker_id in choice_by_worker
                    else None
                ),
                mode=cast(AssessmentMode, r.mode),
                scheduled_at=r.scheduled_at,
                duration_minutes=r.duration_minutes,
                venue=r.venue,
                version=r.version,
                updated_at=r.updated_at,
            )
            for r in page_rows
        ]
        return AssessorCandidatePage(
            items=items,
            total=total,
            page=page,
            page_size=capped_size,
        )

    def get_candidate_detail(
        self, ctx: RequestContext, assignment_id: int
    ) -> AssessorCandidateDetailRead:
        assignment = self._get_authorized_assignment(ctx, assignment_id)
        worker = assignment.worker

        consents = self.worker_repo.list_consents(worker.user_id)
        experiences = self.worker_repo.list_experiences(worker.id)
        all_skills = self.worker_repo.list_skills(worker.id)
        completion_pct, _missing = compute_profile_completion(
            profile=worker,
            consents=consents,
            experiences=experiences,
            skills=all_skills,
        )
        media_consent_granted = self.worker_repo.has_active_consent(worker.user_id, "MEDIA")

        visible_skills = [
            AssessorCandidateSkillRead(
                id=s.id,
                skill_name=s.skill_name,
                source=cast(Literal["AI", "MANUAL"], s.source),
                confidence=s.confidence,
                status=cast(Literal["DECLARED", "CONFIRMED"], s.status),
                claimed=True,
            )
            for s in all_skills
            if s.status != "REMOVED"
        ]

        choice = self.matching_repo.get_choice_by_worker_id(worker.id)
        choice_summary = (
            AssessorQualificationChoiceSummary(
                id=choice.id,
                qualification_id=choice.qualification_version.qualification.id,
                qualification_version_id=choice.qualification_version_id,
                qualification_code=choice.qualification_version.qualification.code,
                qualification_title=choice.qualification_version.qualification.title,
                version=choice.qualification_version.version,
                is_illustrative=choice.qualification_version.qualification.is_illustrative,
                status=cast(ChoiceStatus, choice.status),
                note=choice.note,
                assessor_review_note=choice.assessor_review_note,
                reviewed_at=choice.reviewed_at,
                info_requested_at=choice.info_requested_at,
                created_at=choice.created_at,
                updated_at=choice.updated_at,
            )
            if choice is not None
            else None
        )

        match_rows = self.matching_repo.get_latest_run_matches(worker.id)
        match_summary: AssessorMatchSummaryRead | None = None
        if match_rows:
            items = [_to_match_item(m, worker_trade=worker.trade) for m in match_rows]
            match_summary = AssessorMatchSummaryRead(
                run_id=match_rows[0].run_id,
                created_at=match_rows[0].created_at,
                no_strong_match=all(i.band == "WEAK" for i in items),
                disclaimer=SUGGESTION_DISCLAIMER,
                suggestions=items,
            )

        # Previous assessment history strictly scoped to THIS assessor & visibility window.
        cutoff = datetime.now(UTC) - timedelta(days=settings.ASSESSOR_POST_COMPLETION_READ_DAYS)
        prev_rows = self.db.scalars(
            select(AssessmentAssignment)
            .where(
                AssessmentAssignment.worker_id == worker.id,
                AssessmentAssignment.assessor_id == assignment.assessor_id,
                AssessmentAssignment.id != assignment.id,
                or_(
                    AssessmentAssignment.status.notin_(("CANCELLED", "APPROVED", "REJECTED")),
                    and_(
                        AssessmentAssignment.status.in_(("APPROVED", "REJECTED")),
                        AssessmentAssignment.updated_at >= cutoff,
                    ),
                ),
            )
            .options(
                selectinload(AssessmentAssignment.qualification),
                selectinload(AssessmentAssignment.qualification_version),
            )
            .order_by(AssessmentAssignment.updated_at.desc(), AssessmentAssignment.id.desc())
        ).all()

        # Documents: exclude ID_DOC pending identity verification module; omit storage_key.
        docs = [
            AssessorDocumentMetaRead.model_validate(d)
            for d in self.worker_repo.list_documents(worker.id)
            if d.doc_type != "ID_DOC"
        ]

        warning = (
            "ILLUSTRATIVE qualification — prototype assessment only."
            if assignment.qualification.is_illustrative
            else None
        )

        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSOR_CANDIDATE_DOSSIER_VIEWED",
            entity="assessment_assignment",
            entity_id=assignment.id,
            old=None,
            new={"worker_id": worker.id},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return AssessorCandidateDetailRead(
            assignment=AssessorCurrentAssignmentRead(
                id=assignment.id,
                worker_id=assignment.worker_id,
                qualification_id=assignment.qualification_id,
                qualification_version_id=assignment.qualification_version_id,
                qualification_code=assignment.qualification.code,
                qualification_title=assignment.qualification.title,
                qualification_version=assignment.qualification_version.version,
                is_illustrative=assignment.qualification.is_illustrative,
                warning=warning,
                mode=cast(AssessmentMode, assignment.mode),
                scheduled_at=assignment.scheduled_at,
                duration_minutes=assignment.duration_minutes,
                venue=assignment.venue,
                instructions=assignment.instructions,
                status=assignment.status,
                version=assignment.version,
                created_at=assignment.created_at,
                updated_at=assignment.updated_at,
                tasks=[AssessmentTaskRead.model_validate(t) for t in assignment.tasks],
                history=[AssessmentStatusHistoryRead.model_validate(h) for h in assignment.history],
            ),
            profile=AssessorCandidateProfileRead(
                worker_id=worker.id,
                worker_name=worker.user.name,
                trade=worker.trade,
                years_experience=worker.years_experience,
                location=worker.location,
                preferred_language=worker.preferred_language,
                profile_completion_percentage=completion_pct,
            ),
            media_consent_granted=media_consent_granted,
            experiences=[
                AssessorWorkExperienceRead.model_validate(exp) for exp in experiences
            ],
            skills=visible_skills,
            qualification_choice=choice_summary,
            latest_match_summary=match_summary,
            previous_assessments=[
                AssessorAssignmentHistoryItem(
                    id=p.id,
                    qualification_code=p.qualification.code,
                    qualification_title=p.qualification.title,
                    qualification_version=p.qualification_version.version,
                    status=p.status,
                    mode=cast(AssessmentMode, p.mode),
                    scheduled_at=p.scheduled_at,
                    updated_at=p.updated_at,
                )
                for p in prev_rows
            ],
            documents=docs,
        )

    def get_document_signed_url(
        self, ctx: RequestContext, assignment_id: int, doc_id: int
    ) -> AssessorDocumentUrlRead:
        assignment = self._get_authorized_assignment(
            ctx, assignment_id, require_open_for_docs=True
        )
        doc = self.db.scalar(select(WorkerDocument).where(WorkerDocument.id == doc_id))
        if doc is None:
            raise NotFoundError("Document not found")
        if doc.worker_id != assignment.worker_id:
            raise ForbiddenError("Document does not belong to the assigned candidate.")
        if doc.doc_type == "ID_DOC":
            raise ForbiddenError(
                "Identity documents are excluded pending the identity verification module."
            )
        if self.storage is None:
            raise RuntimeError("ObjectStorage is not configured")

        expires = settings.DOCUMENT_URL_EXPIRY_SECONDS
        now = datetime.now(UTC)
        signed_url = self.storage.generate_presigned_get_url(
            key=doc.storage_key,
            mime_type=doc.mime_type,
            original_filename=doc.original_filename,
            expires_in_seconds=expires,
        )

        # Write both immutable AuditLog and dedicated DocumentAccessLog.
        # NEVER write the signed URL or storage_key into logs or audit entries.
        self.db.add(
            DocumentAccessLog(
                document_id=doc.id,
                assignment_id=assignment.id,
                worker_id=assignment.worker_id,
                accessor_user_id=ctx.user.id,
                expires_in_seconds=expires,
                ip=ctx.ip,
                device=ctx.device,
                accessed_at=now,
            )
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="DOCUMENT_URL_ACCESSED",
            entity="worker_document",
            entity_id=doc.id,
            old=None,
            new={
                "assignment_id": assignment.id,
                "worker_id": assignment.worker_id,
                "doc_type": doc.doc_type,
                "expires_in_seconds": expires,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return AssessorDocumentUrlRead(
            document_id=doc.id,
            original_filename=doc.original_filename,
            mime_type=doc.mime_type,
            url=signed_url,
            expires_in_seconds=expires,
            expires_at=now + timedelta(seconds=expires),
        )

    def confirm_qualification(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: ConfirmQualificationRequest,
    ) -> QualificationReviewActionResponse:
        assignment = self._get_authorized_assignment(ctx, assignment_id)
        self._check_version(assignment, payload.version)

        choice = self.matching_repo.get_choice_by_worker_id(assignment.worker_id)
        if choice is None or choice.qualification_version_id != assignment.qualification_version_id:
            raise BadRequestError("No matching worker qualification choice found for assignment.")

        clean_note = payload.note.strip() if payload.note and payload.note.strip() else None

        # Validate status machine first (blocks IN_PROGRESS+, APPROVED, REJECTED, CANCELLED -> 409).
        target_status = (
            "ASSESSMENT_ASSIGNED"
            if assignment.status in {"PROFILE_SUBMITTED", "QUALIFICATION_UNDER_REVIEW"}
            else assignment.status
        )
        assert_valid_transition(assignment.status, target_status)

        # Idempotent double-submit guard when caller omits version after already confirming.
        if (
            payload.version is None
            and choice.status == "CONFIRMED_BY_ASSESSOR"
            and choice.reviewed_by == ctx.user.id
        ):
            return QualificationReviewActionResponse(
                assignment_id=assignment.id,
                assignment_status=assignment.status,
                assignment_version=assignment.version,
                choice_status=cast(ChoiceStatus, choice.status),
                assessor_review_note=choice.assessor_review_note,
                reviewed_at=choice.reviewed_at,
                info_requested_at=choice.info_requested_at,
            )

        now = datetime.now(UTC)
        old_choice_status = choice.status
        old_assignment_status = assignment.status

        choice.status = "CONFIRMED_BY_ASSESSOR"
        choice.assessor_review_note = clean_note
        choice.reviewed_by = ctx.user.id
        choice.reviewed_at = now
        choice.updated_at = now

        if target_status != old_assignment_status:
            assignment.status = target_status
            self.assessment_repo.add_history(
                AssessmentStatusHistory(
                    assignment_id=assignment.id,
                    from_status=old_assignment_status,
                    to_status=target_status,
                    actor_id=ctx.user.id,
                    reason=clean_note or "Qualification confirmed by assessor",
                    at=now,
                )
            )
        assignment.updated_at = now

        # Minimal notification text (no custom reason/note or personal info in notification body).
        from app.modules.notifications.service import NotificationService

        NotificationService(self.db).create_notification(
            user_id=assignment.worker.user_id,
            notification_type="QUALIFICATION_CONFIRMED",
            title="Qualification confirmed",
            body=(
                f"Your selected qualification ({assignment.qualification.code}) "
                f"for assessment #{assignment.id} was confirmed."
            ),
            entity_type="worker_qualification_choice",
            entity_id=str(choice.id),
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALIFICATION_CONFIRMED_BY_ASSESSOR",
            entity="worker_qualification_choice",
            entity_id=choice.id,
            old={"status": old_choice_status, "assignment_status": old_assignment_status},
            new={
                "status": "CONFIRMED_BY_ASSESSOR",
                "assignment_id": assignment.id,
                "assignment_status": assignment.status,
                "assessor_review_note": clean_note,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        self.db.refresh(assignment)
        self.db.refresh(choice)
        return QualificationReviewActionResponse(
            assignment_id=assignment.id,
            assignment_status=assignment.status,
            assignment_version=assignment.version,
            choice_status=cast(ChoiceStatus, choice.status),
            assessor_review_note=choice.assessor_review_note,
            reviewed_at=choice.reviewed_at,
            info_requested_at=choice.info_requested_at,
        )

    def flag_mismatch(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: FlagMismatchRequest,
    ) -> QualificationReviewActionResponse:
        assignment = self._get_authorized_assignment(ctx, assignment_id)
        self._check_version(assignment, payload.version)

        # Single status machine: blocks IN_PROGRESS onward (409 Conflict).
        assert_valid_transition(assignment.status, "CANCELLED")

        choice = self.matching_repo.get_choice_by_worker_id(assignment.worker_id)
        if choice is None:
            raise BadRequestError("No worker qualification choice found for this candidate.")

        now = datetime.now(UTC)
        clean_reason = payload.reason.strip()
        old_choice_status = choice.status
        old_assignment_status = assignment.status

        choice.status = "REJECTED_BY_ASSESSOR"
        choice.assessor_review_note = clean_reason
        choice.reviewed_by = ctx.user.id
        choice.reviewed_at = now
        choice.updated_at = now

        assignment.status = "CANCELLED"
        assignment.updated_at = now

        self.assessment_repo.add_history(
            AssessmentStatusHistory(
                assignment_id=assignment.id,
                from_status=old_assignment_status,
                to_status="CANCELLED",
                actor_id=ctx.user.id,
                reason=clean_reason,
                at=now,
            )
        )

        # Minimal notifications for worker AND all active ADMIN users (no reason or PII in body).
        from app.modules.notifications.service import NotificationService

        nsvc = NotificationService(self.db)
        qual_code = assignment.qualification.code
        nsvc.create_notification(
            user_id=assignment.worker.user_id,
            notification_type="QUALIFICATION_MISMATCH_FLAGGED",
            title="Qualification mismatch flagged",
            body=(
                f"Action needed: assessment #{assignment.id} ({qual_code}) was flagged as a "
                "mismatch. Open Qualification Suggestions to view the review note and choose "
                "a new qualification."
            ),
            entity_type="worker_qualification_choice",
            entity_id=str(choice.id),
        )
        active_admin_ids = self.db.scalars(
            select(User.id)
            .join(Role, User.role_id == Role.id)
            .where(Role.name == "ADMIN", User.status == "ACTIVE")
        ).all()
        for admin_id in active_admin_ids:
            nsvc.create_notification(
                user_id=admin_id,
                notification_type="QUALIFICATION_MISMATCH_FLAGGED",
                title="Qualification mismatch flagged",
                body=(
                    f"Qualification mismatch flagged on assessment #{assignment.id} "
                    f"({qual_code})."
                ),
                entity_type="assessment_assignment",
                entity_id=str(assignment.id),
            )

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALIFICATION_MISMATCH_FLAGGED",
            entity="worker_qualification_choice",
            entity_id=choice.id,
            old={"status": old_choice_status, "assignment_status": old_assignment_status},
            new={
                "status": "REJECTED_BY_ASSESSOR",
                "assignment_id": assignment.id,
                "assignment_status": "CANCELLED",
                "reason": clean_reason,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        self.db.refresh(assignment)
        self.db.refresh(choice)
        return QualificationReviewActionResponse(
            assignment_id=assignment.id,
            assignment_status=assignment.status,
            assignment_version=assignment.version,
            choice_status=cast(ChoiceStatus, choice.status),
            assessor_review_note=choice.assessor_review_note,
            reviewed_at=choice.reviewed_at,
            info_requested_at=choice.info_requested_at,
        )

    def request_more_info(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: RequestMoreInfoRequest,
    ) -> QualificationReviewActionResponse:
        assignment = self._get_authorized_assignment(ctx, assignment_id)
        self._check_version(assignment, payload.version)

        if assignment.status in TERMINAL_ASSESSMENT_STATUSES or assignment.status == "IN_PROGRESS":
            assert_valid_transition(assignment.status, "SCHEDULED")  # raises 409 uniformly

        choice = self.matching_repo.get_choice_by_worker_id(assignment.worker_id)
        if choice is None:
            raise BadRequestError("No worker qualification choice found for this candidate.")

        clean_message = payload.message.strip()
        if (
            payload.version is None
            and choice.info_requested_at is not None
            and choice.reviewed_by == ctx.user.id
            and choice.assessor_review_note == clean_message
        ):
            return QualificationReviewActionResponse(
                assignment_id=assignment.id,
                assignment_status=assignment.status,
                assignment_version=assignment.version,
                choice_status=cast(ChoiceStatus, choice.status),
                assessor_review_note=choice.assessor_review_note,
                reviewed_at=choice.reviewed_at,
                info_requested_at=choice.info_requested_at,
            )

        now = datetime.now(UTC)
        old_note = choice.assessor_review_note
        choice.assessor_review_note = clean_message
        choice.reviewed_by = ctx.user.id
        choice.info_requested_at = now
        choice.updated_at = now
        assignment.updated_at = now  # Increment assignment version on every action.

        # Minimal notification text (no message body or personal info inside Notification.body).
        from app.modules.notifications.service import NotificationService

        NotificationService(self.db).create_notification(
            user_id=assignment.worker.user_id,
            notification_type="MORE_INFO_REQUESTED",
            title="More information requested",
            body=(
                f"Additional details requested for assessment #{assignment.id} "
                f"({assignment.qualification.code}). Check Qualification Suggestions to "
                "read the request."
            ),
            entity_type="worker_qualification_choice",
            entity_id=str(choice.id),
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSOR_REQUESTED_MORE_INFO",
            entity="worker_qualification_choice",
            entity_id=choice.id,
            old={"assessor_review_note": old_note},
            new={
                "assignment_id": assignment.id,
                "assessor_review_note": clean_message,
                "status_unchanged": choice.status,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self._commit_with_optimistic_lock()
        self.db.refresh(assignment)
        self.db.refresh(choice)
        return QualificationReviewActionResponse(
            assignment_id=assignment.id,
            assignment_status=assignment.status,
            assignment_version=assignment.version,
            choice_status=cast(ChoiceStatus, choice.status),
            assessor_review_note=choice.assessor_review_note,
            reviewed_at=choice.reviewed_at,
            info_requested_at=choice.info_requested_at,
        )

    def schedule_own_assignment(
        self,
        ctx: RequestContext,
        assignment_id: int,
        payload: AssessmentScheduleRequest,
    ) -> AssessmentAssignmentRead:
        # Enforce assessor ownership & active/non-cancelled window first (403 if not theirs).
        self._get_authorized_assignment(ctx, assignment_id)
        return AssessmentService(self.db).schedule_assignment(ctx, assignment_id, payload)

    def list_own_availability(self, ctx: RequestContext) -> list[AssessorAvailabilityRead]:
        profile = self._require_own_profile(ctx.user.id)
        if profile is None:
            return []
        return [AssessorAvailabilityRead.model_validate(s) for s in profile.availability_slots]
