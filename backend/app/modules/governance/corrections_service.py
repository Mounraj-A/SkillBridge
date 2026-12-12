"""
Maker-checker Correction Requests service (P25, Overrides 2, 3 & 4).

Key invariants:
- Original records are preserved untouched inside `original_snapshot`.
- Separation of duties (Override 3):
  * `RESULT` corrections may be decided ONLY by an `AWARDING_REVIEWER` who is NOT
    the requester, NOT the assignment's assessor, and NOT conflicted under COI.
    `ADMIN` gets 403 on `RESULT` decisions.
  * Non-outcome support corrections (`EVIDENCE_VERIFICATION`, `OTHER_VERIFIED_RECORD`)
    may be decided ONLY by an `ADMIN` who is NOT the requester.
- Override 4: Applying a `RESULT` correction is blocked (409 Conflict) if a `FINAL`
  report decision (`ReportDecision` or `AssessmentReport.status == 'FINAL'`) exists.
  Such cases require a reassessment or new report version in a future phase.
- Applying `RESULT` updates `AssessmentResult` through the exact scoring validators,
  bumps `AssessmentResult.version`, links/approves `AssessmentCorrection`, and
  records `applied_ref` (`assessment_correction_id`, `result_id`, version).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentCorrection,
    AssessmentResult,
)
from app.modules.assessments.scoring_service import (
    _decimal_str,
    _validate_value_for_criterion,
)
from app.modules.assessors.repository import AssessorRepository
from app.modules.audit.service import AuditService
from app.modules.evidence.models import Evidence, EvidenceVerification
from app.modules.governance.models import CorrectionRequest, SystemSetting
from app.modules.qualifications.models import PerformanceCriterion
from app.modules.quality.models import ReviewerAssignment
from app.modules.reports.models import AssessmentReport, ReportDecision
from app.modules.workers.service import RequestContext

SubjectTypeLiteral = Literal[
    "RESULT",
    "EVIDENCE_VERIFICATION",
    "OTHER_VERIFIED_RECORD",
]


class CorrectionCreateBody(BaseModel):
    subject_type: SubjectTypeLiteral
    subject_id: int = Field(..., ge=1)
    assignment_id: int = Field(..., ge=1)
    reason: str = Field(..., min_length=3, max_length=1000)
    proposed_change: dict[str, Any] = Field(default_factory=dict)


class CorrectionDecideBody(BaseModel):
    decision: Literal["APPROVED", "REJECTED"]
    decision_note: str | None = Field(default=None, max_length=1000)
    version: int = Field(..., ge=1)


class CorrectionApplyBody(BaseModel):
    version: int | None = Field(default=None, ge=1)


class CorrectionRequestRead(BaseModel):
    id: int
    subject_type: str
    subject_id: int
    assignment_id: int
    requested_by: int
    reason: str
    proposed_change: dict[str, Any]
    original_snapshot: dict[str, Any]
    status: str
    decided_by: int | None = None
    decided_at: datetime | None = None
    decision_note: str | None = None
    applied_at: datetime | None = None
    applied_ref: dict[str, Any] | None = None
    expires_at: datetime
    version: int
    created_at: datetime
    blocked_by_final_decision: bool = False
    apply_supported: bool = True


def _normalize_dt(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


class CorrectionWorkflowService:
    """Maker-checker approval and guarded application for verified/submitted corrections."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.assessor_repo = AssessorRepository(db)
        self.audit = AuditService(db)

    def _expiry_days(self) -> int:
        row = self.db.scalar(
            select(SystemSetting.value_json).where(
                SystemSetting.key == "correction_expiry_days"
            )
        )
        raw = row.get("value") if isinstance(row, dict) else None
        return max(1, int(raw if raw is not None else settings.CORRECTION_EXPIRY_DAYS))

    def _has_final_report_decision(self, assignment_id: int) -> bool:
        dec_id = self.db.scalar(
            select(ReportDecision.id).where(
                ReportDecision.assignment_id == assignment_id
            )
        )
        if dec_id is not None:
            return True
        final_rep_id = self.db.scalar(
            select(AssessmentReport.id).where(
                AssessmentReport.assignment_id == assignment_id,
                AssessmentReport.status == "FINAL",
            )
        )
        return final_rep_id is not None

    def _check_coi_conflict(self, assignment: AssessmentAssignment, user_id: int) -> str | None:
        excluded = settings.report_coi_excluded_roles_set
        if (
            "ASSESSOR" in excluded
            and assignment.assessor
            and assignment.assessor.user_id == user_id
        ):
            return "User was the assessor on this assessment"
        if "EVIDENCE_VERIFIER" in excluded:
            ev_hit = self.db.scalar(
                select(EvidenceVerification.id)
                .join(Evidence, EvidenceVerification.evidence_id == Evidence.id)
                .where(
                    Evidence.assignment_id == assignment.id,
                    EvidenceVerification.verifier_id == user_id,
                )
                .limit(1)
            )
            if ev_hit is not None:
                return "User verified evidence on this assessment"
        if "CONSISTENCY_REVIEWER" in excluded:
            ra_hit = self.db.scalar(
                select(ReviewerAssignment.id)
                .where(
                    ReviewerAssignment.assignment_id == assignment.id,
                    ReviewerAssignment.reviewer_id == user_id,
                )
                .limit(1)
            )
            if ra_hit is not None:
                return "User participated in the consistency study for this assessment"
        return None

    def _to_read(
        self, row: CorrectionRequest, *, has_final_map: dict[int, bool] | None = None
    ) -> CorrectionRequestRead:
        now = datetime.now(UTC)
        effective_status = row.status
        if row.status == "PENDING" and _normalize_dt(row.expires_at) <= now:
            effective_status = "EXPIRED"
        if has_final_map is not None and row.assignment_id in has_final_map:
            has_final = has_final_map[row.assignment_id]
        else:
            has_final = (
                self._has_final_report_decision(row.assignment_id)
                if row.subject_type == "RESULT"
                else False
            )
        return CorrectionRequestRead(
            id=row.id,
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            assignment_id=row.assignment_id,
            requested_by=row.requested_by,
            reason=row.reason,
            proposed_change=dict(row.proposed_change or {}),
            original_snapshot=dict(row.original_snapshot or {}),
            status=effective_status,
            decided_by=row.decided_by,
            decided_at=row.decided_at,
            decision_note=row.decision_note,
            applied_at=row.applied_at,
            applied_ref=dict(row.applied_ref) if row.applied_ref else None,
            expires_at=row.expires_at,
            version=row.version,
            created_at=row.created_at,
            blocked_by_final_decision=(row.subject_type == "RESULT" and has_final),
            apply_supported=(row.subject_type == "RESULT"),
        )

    def create_request(
        self, ctx: RequestContext, payload: CorrectionCreateBody
    ) -> CorrectionRequestRead:
        if ctx.user.role not in ("ASSESSOR", "ADMIN"):
            raise ForbiddenError(
                "Only assigned assessors or admins can create correction requests."
            )

        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == payload.assignment_id)
            .options(selectinload(AssessmentAssignment.assessor))
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")

        if ctx.user.role == "ASSESSOR":
            assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
            if assessor is None or assignment.assessor_id != assessor.id:
                raise ForbiddenError("You are not the assigned assessor for this assessment.")

        clean_reason = payload.reason.strip()
        if len(clean_reason) < 3:
            raise AppError(422, "VALIDATION_ERROR", "Reason must be at least 3 characters.")

        proposed_clean: dict[str, Any]
        original_snapshot: dict[str, Any]

        if payload.subject_type == "RESULT":
            if assignment.status in ("SCHEDULED", "IN_PROGRESS", "CANCELLED"):
                raise ConflictError(
                    "RESULT correction requests require a submitted assessment."
                )
            res = self.db.scalar(
                select(AssessmentResult).where(
                    AssessmentResult.id == payload.subject_id,
                    AssessmentResult.assignment_id == assignment.id,
                )
            )
            if res is None:
                raise NotFoundError("Assessment result not found on this assignment.")

            criterion = self.db.scalar(
                select(PerformanceCriterion).where(
                    PerformanceCriterion.id == res.criterion_id
                )
            )
            if criterion is None:
                raise NotFoundError("Criterion not found.")

            raw_score = payload.proposed_change.get("new_score")
            if raw_score is None:
                raw_score = payload.proposed_change.get("score")
            score_dec = Decimal(str(raw_score)) if raw_score is not None else None
            raw_outcome = payload.proposed_change.get("new_outcome")
            if raw_outcome is None:
                raw_outcome = payload.proposed_change.get("outcome")

            new_score_dec, new_outcome_val, _ = _validate_value_for_criterion(
                criterion,
                score=score_dec,
                outcome=str(raw_outcome) if raw_outcome is not None else None,
                observation=clean_reason,
            )
            original_snapshot = {
                "score": _decimal_str(res.score),
                "outcome": res.outcome,
                "observation": res.observation,
                "version": res.version,
                "criterion_code": criterion.criterion_code,
            }
            proposed_clean = {
                "score": _decimal_str(new_score_dec),
                "outcome": new_outcome_val,
                "criterion_id": criterion.id,
            }
        else:
            ev = self.db.scalar(
                select(Evidence).where(
                    Evidence.id == payload.subject_id,
                    Evidence.assignment_id == assignment.id,
                )
            )
            if ev is None or ev.status not in ("VERIFIED", "REJECTED"):
                raise ConflictError(
                    "Support correction requests require a VERIFIED or REJECTED "
                    "evidence record on this assignment."
                )
            original_snapshot = {
                "evidence_id": ev.id,
                "type": ev.type,
                "status": ev.status,
            }
            proposed_clean = {
                k: v
                for k, v in payload.proposed_change.items()
                if k in ("target_status", "support_note", "action")
            }

        now = datetime.now(UTC)
        row = CorrectionRequest(
            subject_type=payload.subject_type,
            subject_id=payload.subject_id,
            assignment_id=assignment.id,
            requested_by=ctx.user.id,
            reason=clean_reason,
            proposed_change=proposed_clean,
            original_snapshot=original_snapshot,
            status="PENDING",
            expires_at=now + timedelta(days=self._expiry_days()),
            version=1,
            created_at=now,
        )
        self.db.add(row)
        try:
            self.db.flush()
        except IntegrityError as exc:
            self.db.rollback()
            raise ConflictError(
                "A PENDING correction request already exists for this record."
            ) from exc

        self.audit.log(
            actor_id=ctx.user.id,
            action="CORRECTION_REQUEST_CREATED",
            entity="correction_request",
            entity_id=row.id,
            old=None,
            new={
                "subject_type": row.subject_type,
                "subject_id": row.subject_id,
                "assignment_id": row.assignment_id,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(row)
        return self._to_read(row)

    def list_requests(
        self,
        ctx: RequestContext,
        *,
        status_filter: str | None = None,
        subject_type: str | None = None,
        assignment_id: int | None = None,
    ) -> list[CorrectionRequestRead]:
        if ctx.user.role not in ("ADMIN", "AWARDING_REVIEWER", "ASSESSOR"):
            raise ForbiddenError("Workers cannot access the correction workflow queue.")

        stmt = select(CorrectionRequest).order_by(desc(CorrectionRequest.id))
        if ctx.user.role == "ASSESSOR":
            assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
            if assessor is None:
                return []
            owned_assn_ids = select(AssessmentAssignment.id).where(
                AssessmentAssignment.assessor_id == assessor.id
            )
            stmt = stmt.where(
                (CorrectionRequest.requested_by == ctx.user.id)
                | (CorrectionRequest.assignment_id.in_(owned_assn_ids))
            )

        if subject_type:
            stmt = stmt.where(CorrectionRequest.subject_type == subject_type)
        if assignment_id is not None:
            stmt = stmt.where(CorrectionRequest.assignment_id == assignment_id)
        if status_filter and status_filter != "EXPIRED":
            stmt = stmt.where(CorrectionRequest.status == status_filter)

        rows = list(self.db.scalars(stmt.limit(200)).all())
        assn_ids = {r.assignment_id for r in rows if r.subject_type == "RESULT"}
        has_final_map: dict[int, bool] = {}
        if assn_ids:
            decided = {
                int(aid)
                for aid in self.db.scalars(
                    select(ReportDecision.assignment_id).where(
                        ReportDecision.assignment_id.in_(assn_ids)
                    )
                ).all()
            }
            final_reps = {
                int(aid)
                for aid in self.db.scalars(
                    select(AssessmentReport.assignment_id).where(
                        AssessmentReport.assignment_id.in_(assn_ids),
                        AssessmentReport.status == "FINAL",
                    )
                ).all()
            }
            for aid in assn_ids:
                has_final_map[aid] = (aid in decided) or (aid in final_reps)

        items = [self._to_read(r, has_final_map=has_final_map) for r in rows]
        if status_filter == "EXPIRED":
            items = [i for i in items if i.status == "EXPIRED"]
        return items

    def decide_request(
        self, ctx: RequestContext, request_id: int, payload: CorrectionDecideBody
    ) -> CorrectionRequestRead:
        if ctx.user.role not in ("AWARDING_REVIEWER", "ADMIN"):
            raise ForbiddenError("Only authorized approvers can decide correction requests.")

        row = self.db.scalar(
            select(CorrectionRequest)
            .where(CorrectionRequest.id == request_id)
            .with_for_update()
        )
        if row is None:
            raise NotFoundError("Correction request not found.")

        # Idempotent replay if already decided identically by the same actor.
        if (
            row.status == payload.decision
            and row.decided_by == ctx.user.id
            and row.version == payload.version + 1
        ):
            return self._to_read(row)

        if row.version != payload.version:
            raise ConflictError("Correction request version mismatch; please reload.")

        now = datetime.now(UTC)
        if row.status == "PENDING" and _normalize_dt(row.expires_at) <= now:
            row.status = "EXPIRED"
            row.version += 1
            self.db.commit()
            raise ConflictError("Correction request has expired and cannot be decided.")

        if row.status != "PENDING":
            raise ConflictError(
                f"Correction request cannot be decided in status '{row.status}'."
            )

        if row.requested_by == ctx.user.id:
            raise ForbiddenError("Requester cannot approve or reject their own correction request.")

        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == row.assignment_id)
            .options(selectinload(AssessmentAssignment.assessor))
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")

        # Override 3: strict role separation per subject_type
        if row.subject_type == "RESULT":
            if ctx.user.role != "AWARDING_REVIEWER":
                raise ForbiddenError(
                    "Official RESULT corrections may only be decided by "
                    "an eligible AWARDING_REVIEWER."
                )
            if assignment.assessor and assignment.assessor.user_id == ctx.user.id:
                raise ForbiddenError(
                    "The assignment assessor cannot approve or reject a RESULT correction."
                )
            coi_msg = self._check_coi_conflict(assignment, ctx.user.id)
            if coi_msg is not None:
                raise ForbiddenError(f"Conflict of interest blocks decision: {coi_msg}.")
        else:
            if ctx.user.role != "ADMIN":
                raise ForbiddenError(
                    "Support correction requests may only be decided by a separate ADMIN."
                )

        note = (payload.decision_note or "").strip()
        if payload.decision == "REJECTED" and len(note) < 3:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "A written decision note (at least 3 characters) is required when rejecting.",
            )

        old_status = row.status
        row.status = payload.decision
        row.decided_by = ctx.user.id
        row.decided_at = now
        row.decision_note = note or None
        row.version += 1

        self.audit.log(
            actor_id=ctx.user.id,
            action=f"CORRECTION_REQUEST_{payload.decision}",
            entity="correction_request",
            entity_id=row.id,
            old={"status": old_status},
            new={
                "status": row.status,
                "assignment_id": row.assignment_id,
                "subject_type": row.subject_type,
                "subject_id": row.subject_id,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(row)
        return self._to_read(row)

    def apply_request(
        self,
        ctx: RequestContext,
        request_id: int,
        payload: CorrectionApplyBody | None = None,
    ) -> CorrectionRequestRead:
        if ctx.user.role not in ("ADMIN", "AWARDING_REVIEWER", "ASSESSOR"):
            raise ForbiddenError("Insufficient permissions to apply correction requests.")

        row = self.db.scalar(
            select(CorrectionRequest)
            .where(CorrectionRequest.id == request_id)
            .with_for_update()
        )
        if row is None:
            raise NotFoundError("Correction request not found.")

        if row.status == "APPLIED":
            return self._to_read(row)

        if payload and payload.version is not None and row.version != payload.version:
            raise ConflictError("Correction request version mismatch; please reload.")

        if row.status != "APPROVED":
            raise ConflictError(
                f"Only APPROVED correction requests can be applied (current status: {row.status})."
            )

        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == row.assignment_id)
            .with_for_update()
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")

        if ctx.user.role == "ASSESSOR":
            assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
            if assessor is None or assignment.assessor_id != assessor.id:
                raise ForbiddenError("You are not the assigned assessor for this assessment.")

        # Support/non-result automatic application is intentionally unsupported in v1.
        if row.subject_type != "RESULT":
            raise ConflictError(
                f"Automatic application for subject_type '{row.subject_type}' is not yet "
                "supported safely; request remains APPROVED (applied_at=null)."
            )

        # Override 4: Block RESULT correction application when a FINAL decision exists.
        if self._has_final_report_decision(assignment.id):
            raise ConflictError(
                "A FINAL awarding decision already exists for this assignment. RESULT corrections "
                "cannot be applied and require a reassessment or new report version."
            )

        if assignment.status in (
            "APPROVED",
            "REJECTED",
            "REASSESSMENT_REQUIRED",
            "CANCELLED",
        ):
            raise ConflictError(
                "Cannot apply RESULT correction when assignment is in "
                f"terminal status '{assignment.status}'."
            )

        result = self.db.scalar(
            select(AssessmentResult)
            .where(
                AssessmentResult.id == row.subject_id,
                AssessmentResult.assignment_id == assignment.id,
            )
            .with_for_update()
        )
        if result is None:
            raise NotFoundError("Target assessment result not found.")

        criterion = self.db.scalar(
            select(PerformanceCriterion).where(PerformanceCriterion.id == result.criterion_id)
        )
        if criterion is None:
            raise NotFoundError("Criterion not found.")

        prop_score = row.proposed_change.get("score")
        prop_outcome = row.proposed_change.get("outcome")
        new_score_dec, new_outcome_val, _ = _validate_value_for_criterion(
            criterion,
            score=Decimal(str(prop_score)) if prop_score is not None else None,
            outcome=str(prop_outcome) if prop_outcome is not None else None,
            observation=row.reason,
        )

        old_snap = {
            "score": _decimal_str(result.score),
            "outcome": result.outcome,
            "version": result.version,
        }
        now = datetime.now(UTC)

        # Link or create AssessmentCorrection through the existing scoring correction path.
        linked_corr_id = row.proposed_change.get("assessment_correction_id")
        corr_row: AssessmentCorrection | None = None
        if linked_corr_id is not None:
            corr_row = self.db.scalar(
                select(AssessmentCorrection).where(
                    AssessmentCorrection.id == int(linked_corr_id),
                    AssessmentCorrection.assignment_id == assignment.id,
                )
            )
        if corr_row is None:
            corr_row = AssessmentCorrection(
                assignment_id=assignment.id,
                result_id=result.id,
                old_value=old_snap,
                new_value={
                    "score": _decimal_str(new_score_dec),
                    "outcome": new_outcome_val,
                },
                reason=row.reason,
                requested_by=row.requested_by,
                approved_by=row.decided_by,
                status="APPROVED",
                created_at=now,
            )
            self.db.add(corr_row)
            self.db.flush()
        else:
            corr_row.status = "APPROVED"
            corr_row.approved_by = row.decided_by

        result.score = new_score_dec
        result.outcome = new_outcome_val
        result.updated_at = now
        result.version += 1

        row.status = "APPLIED"
        row.applied_at = now
        row.applied_ref = {
            "assessment_correction_id": corr_row.id,
            "result_id": result.id,
            "result_version_before": old_snap["version"],
            "result_version_after": result.version,
        }
        row.version += 1

        self.audit.log(
            actor_id=ctx.user.id,
            action="CORRECTION_REQUEST_APPLIED",
            entity="assessment_result",
            entity_id=result.id,
            old=old_snap,
            new={
                "score": _decimal_str(result.score),
                "outcome": result.outcome,
                "version": result.version,
                "correction_request_id": row.id,
                "assessment_correction_id": corr_row.id,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(row)
        return self._to_read(row)

    def withdraw_request(self, ctx: RequestContext, request_id: int) -> CorrectionRequestRead:
        row = self.db.scalar(
            select(CorrectionRequest)
            .where(CorrectionRequest.id == request_id)
            .with_for_update()
        )
        if row is None:
            raise NotFoundError("Correction request not found.")
        if row.requested_by != ctx.user.id and ctx.user.role != "ADMIN":
            raise ForbiddenError("Only the requester or an admin can withdraw this request.")
        if row.status == "WITHDRAWN":
            return self._to_read(row)
        if row.status != "PENDING":
            raise ConflictError("Only PENDING correction requests can be withdrawn.")

        row.status = "WITHDRAWN"
        row.version += 1
        self.audit.log(
            actor_id=ctx.user.id,
            action="CORRECTION_REQUEST_WITHDRAWN",
            entity="correction_request",
            entity_id=row.id,
            old={"status": "PENDING"},
            new={"status": "WITHDRAWN"},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(row)
        return self._to_read(row)
