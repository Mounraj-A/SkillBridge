"""
Quality and consistency service (P20).

CRITICAL INVARIANT:
    Official `assessment_results` and `assessment_assignments` statuses are NEVER
    modified by reviewer scores, agreement statistics, or dispute resolutions.
    Official outcome changes go strictly through `AssessmentCorrection`.
    Agreement metrics reflect pre-discussion scoring (`ORIGINAL_ASSESSOR` vs
    `SECOND` reviewers) and exclude `THIRD_ADJUDICATOR`, `VOIDED`, and `EXCLUDED` rows.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import secrets
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from app.ai.consistency import (
    BucketMetrics,
    ConditionComparison,
    ConsistencyAnalysisOutput,
    ConsistencyConfig,
    RatingObservation,
    allocate_condition,
    analyze_consistency,
)
from app.ai.consistency.engine import ScoringBucketType, StudyCondition
from app.core.config import settings
from app.core.exceptions import (
    AppError,
    BadRequestError,
    ConflictError,
    ConsentRequiredError,
    ForbiddenError,
    NotFoundError,
)
from app.core.rbac import is_assessor_assigned_to_worker
from app.core.storage import ObjectStorage
from app.modules.assessments.models import AssessmentAssignment, AssessmentResult
from app.modules.assessments.scoring_service import validate_value_for_criterion
from app.modules.assessments.service import _trade_matches_qualification
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.service import AuditService
from app.modules.evidence.models import (
    Evidence,
    EvidenceAccessLog,
    EvidenceIntegrityFlag,
    EvidenceSegment,
    EvidenceVerification,
)
from app.modules.evidence.schemas import EvidenceIntegrityFlagRead
from app.modules.qualifications.models import PerformanceCriterion, Rubric
from app.modules.quality.models import (
    AssessorReview,
    Dispute,
    ReviewAgreementResult,
    ReviewerAssignment,
)
from app.modules.quality.schemas import (
    AgreementTrendPoint,
    AssessmentComparisonResponse,
    AssessorPersonalQualityResponse,
    AssessorReviewRead,
    AssessorReviewUpsertRequest,
    BlindedChecklistResponse,
    BlindedCriterionItem,
    BlindedRubricLevel,
    BucketMetricsRead,
    ComparisonCriterionRow,
    ComparisonRaterEntry,
    ConditionComparisonRead,
    DisputedCriterionSummaryRead,
    DisputeOpenRequest,
    DisputeRead,
    DisputeResolveRequest,
    DisputeWithdrawRequest,
    MetricEstimateRead,
    QualityAnalyticsResponse,
    ReviewerAssignmentCreate,
    ReviewerAssignmentRead,
    ReviewerAssignmentStatus,
    ReviewerEvidenceSegment,
    ReviewerPlaybackUrlRead,
    ReviewerRole,
    ReviewerSummaryItem,
    ReviewerVerifiedEvidenceItem,
    RubricAmbiguityItemRead,
    SubmitReviewResponse,
)
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile
from app.modules.workers.service import RequestContext

_OFFICIAL_NON_MUTATION_NOTICE = (
    "Quality review scores and dispute resolutions are for research and rubric "
    "improvement only and NEVER alter official assessment results."
)
_BASELINE_INFO_NOTICE = (
    "Original assessors used the full rubric and evidence, so BASELINE vs SKILLBRIDGE "
    "comparisons reflect both interface and information differences together."
)
_METRICS_BEFORE_DISCUSSION_NOTICE = (
    "Agreement statistics are computed from pre-discussion ratings (original assessor and "
    "SECOND reviewers only); THIRD_ADJUDICATOR scores and dispute resolutions are excluded."
)
_RUBRIC_CLARITY_NOTICE = (
    "These figures are intended solely for improving rubric clarity and guidance, "
    "never for ranking, grading, or penalising individual assessors."
)
_SYNTHETIC_BANNER = (
    "SYNTHETIC SIMULATION DATA INCLUDED — generated for software demonstration only "
    "and must never be reported as real study findings."
)

_ELIGIBLE_ASSIGNMENT_STATUSES = frozenset(
    {
        "SUBMITTED_BY_ASSESSOR",
        "UNDER_REVIEW",
        "GAP_ANALYSIS_DONE",
        "AWAITING_FINAL_DECISION",
        "APPROVED",
        "REJECTED",
    }
)
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _dec6(val: float | None) -> Decimal | None:
    if val is None:
        return None
    return Decimal(f"{val:.6f}")


def _csv_safe(val: Any) -> str:
    if val is None:
        return ""
    s = str(val)
    if s.startswith(_CSV_FORMULA_PREFIXES) or s.lstrip().startswith(("=", "+", "-", "@")):
        return f"'{s}"
    return s


def _pseudo_rater_code(user_id: int, *, is_synthetic: bool = False) -> str:
    """Deterministic pseudonymous assessor code (never exposes user_id or name)."""
    digest = hmac.new(
        settings.JWT_SECRET.encode("utf-8"),
        f"p20-rater:{user_id}".encode(),
        hashlib.sha256,
    ).hexdigest()[:10].upper()
    return f"SYNTHETIC-RTR-{digest}" if is_synthetic else f"RTR-{digest}"


def _random_study_code(*, is_synthetic: bool = False) -> str:
    """Pure random study code completely unrelated to worker_id or assignment_id."""
    tok = secrets.token_hex(4).upper()
    return f"SYNTHETIC-STD-{tok}" if is_synthetic else f"STD-{tok}"


class QualityService:
    """Service layer for blinded dual scoring, disputes, consent revocation, and analytics."""

    def __init__(self, db: Session, *, storage: ObjectStorage | None = None) -> None:
        self.db = db
        self.storage = storage
        self.audit = AuditService(db)

    # ------------------------------------------------------------------
    # Consent & narrow access helpers
    # ------------------------------------------------------------------

    def _worker_has_active_research_and_media_consent(self, worker_id: int) -> bool:
        profile = self.db.get(WorkerProfile, worker_id)
        if profile is None:
            return False
        rows = self.db.scalars(
            select(Consent)
            .where(
                Consent.user_id == profile.user_id,
                Consent.consent_type.in_(("RESEARCH", "MEDIA")),
            )
            .order_by(Consent.created_at.desc(), Consent.id.desc())
        ).all()
        latest_by_type: dict[str, bool] = {}
        for row in rows:
            if row.consent_type not in latest_by_type:
                latest_by_type[row.consent_type] = bool(row.granted)
        return latest_by_type.get("RESEARCH", False) and latest_by_type.get("MEDIA", False)

    def _require_worker_consents(self, worker_id: int) -> None:
        if not self._worker_has_active_research_and_media_consent(worker_id):
            raise ConsentRequiredError(
                "Active RESEARCH and MEDIA consents are required for blinded quality review."
            )

    def _require_reviewer_assignment(
        self,
        ctx: RequestContext,
        ra_id: int,
        *,
        for_update: bool = False,
        allow_submitted_readonly: bool = False,
    ) -> ReviewerAssignment:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only assigned assessors may access blinded quality reviews.")
        stmt = (
            select(ReviewerAssignment)
            .where(ReviewerAssignment.id == ra_id)
            .execution_options(populate_existing=True)
            .options(
                selectinload(ReviewerAssignment.assignment).selectinload(
                    AssessmentAssignment.qualification
                ),
                selectinload(ReviewerAssignment.assignment).selectinload(
                    AssessmentAssignment.qualification_version
                ),
                selectinload(ReviewerAssignment.reviews),
            )
        )
        if for_update:
            stmt = stmt.with_for_update()
        ra = self.db.scalar(stmt)
        if ra is None:
            raise NotFoundError("Reviewer assignment not found.")
        if ra.reviewer_id != ctx.user.id:
            raise ForbiddenError("You can only access your own assigned quality reviews.")
        if ra.status in {"VOIDED", "EXCLUDED"}:
            raise ForbiddenError(
                f"Reviewer access has ended ({ra.status}: {ra.void_reason or 'revoked'})."
            )
        # Real assignments always require active research and media consents.
        if not ra.is_synthetic:
            self._require_worker_consents(ra.assignment.worker_id)
        if not allow_submitted_readonly and ra.status == "SUBMITTED":
            raise ConflictError(
                "This quality review has been submitted and is now read-only; "
                "reviewer evidence access has ended."
            )
        return ra

    def _pinned_criteria_ordered(self, qual_version_id: int) -> list[PerformanceCriterion]:
        from app.modules.qualifications.models import QualificationNOS

        nos_rows = self.db.scalars(
            select(QualificationNOS)
            .where(QualificationNOS.version_id == qual_version_id)
            .options(
                selectinload(QualificationNOS.criteria)
                .selectinload(PerformanceCriterion.rubric)
                .selectinload(Rubric.levels)
            )
            .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
        ).all()
        criteria: list[PerformanceCriterion] = []
        for nos in nos_rows:
            ordered_crit = sorted(nos.criteria, key=lambda c: (c.sort_order, c.id))
            criteria.extend(ordered_crit)
        return criteria

    def _to_assignment_read(self, ra: ReviewerAssignment) -> ReviewerAssignmentRead:
        return ReviewerAssignmentRead(
            id=ra.id,
            assignment_id=ra.assignment_id,
            reviewer_id=ra.reviewer_id,
            study_code=ra.study_code,
            condition=cast(StudyCondition, ra.condition),
            role=cast(ReviewerRole, ra.role),
            status=cast(ReviewerAssignmentStatus, ra.status),
            allocation_seed=ra.allocation_seed,
            due_at=ra.due_at,
            started_at=ra.started_at,
            submitted_at=ra.submitted_at,
            excluded_at=ra.excluded_at,
            void_reason=ra.void_reason,
            is_synthetic=ra.is_synthetic,
            created_at=ra.created_at,
            updated_at=ra.updated_at,
        )

    def _verified_evidence_for_assignment(
        self, assignment_id: int
    ) -> list[ReviewerVerifiedEvidenceItem]:
        ev_rows = self.db.scalars(
            select(Evidence)
            .where(
                Evidence.assignment_id == assignment_id,
                Evidence.status == "VERIFIED",
            )
            .order_by(Evidence.id.asc())
        ).all()
        if not ev_rows:
            return []
        ev_ids = [e.id for e in ev_rows]
        segs_by_ev: dict[int, list[ReviewerEvidenceSegment]] = defaultdict(list)
        for seg in self.db.scalars(
            select(EvidenceSegment)
            .where(
                EvidenceSegment.evidence_id.in_(ev_ids),
                EvidenceSegment.deleted_at.is_(None),
            )
            .order_by(EvidenceSegment.start_sec.asc(), EvidenceSegment.id.asc())
        ).all():
            segs_by_ev[seg.evidence_id].append(
                ReviewerEvidenceSegment(
                    id=seg.id,
                    criterion_id=seg.criterion_id,
                    start_sec=seg.start_sec,
                    end_sec=seg.end_sec,
                    label=seg.label,
                )
            )
        flags_by_ev: dict[int, list[EvidenceIntegrityFlagRead]] = defaultdict(list)
        for fl in self.db.scalars(
            select(EvidenceIntegrityFlag)
            .where(EvidenceIntegrityFlag.evidence_id.in_(ev_ids))
            .order_by(EvidenceIntegrityFlag.created_at.asc(), EvidenceIntegrityFlag.id.asc())
        ).all():
            flags_by_ev[fl.evidence_id].append(
                EvidenceIntegrityFlagRead(
                    id=fl.id,
                    evidence_id=fl.evidence_id,
                    assignment_id=fl.assignment_id,
                    flag_type=fl.flag_type,
                    severity="ADVISORY",
                    explanation=fl.explanation,
                    thresholds_json=dict(fl.thresholds_json or {}),
                    details_json=dict(fl.details_json or {}),
                    created_at=fl.created_at,
                )
            )
        return [
            ReviewerVerifiedEvidenceItem(
                id=e.id,
                criterion_id=e.criterion_id,
                type=e.type,
                mime=e.mime,
                duration_sec=e.duration_sec,
                original_filename=e.original_filename,
                segments=segs_by_ev.get(e.id, []),
                integrity_flags=flags_by_ev.get(e.id, []),
            )
            for e in ev_rows
        ]

    # ------------------------------------------------------------------
    # Admin: Create & List Reviewer Assignments
    # ------------------------------------------------------------------

    def create_reviewer_assignment(
        self, ctx: RequestContext, payload: ReviewerAssignmentCreate
    ) -> ReviewerAssignmentRead:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins can assign quality reviewers.")

        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == payload.assignment_id)
            .options(
                selectinload(AssessmentAssignment.qualification),
                selectinload(AssessmentAssignment.assessor),
            )
            .with_for_update()
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        if assignment.is_synthetic:
            raise ConflictError("Cannot manually attach live reviewers to synthetic assignments.")
        if assignment.status not in _ELIGIBLE_ASSIGNMENT_STATUSES:
            raise ConflictError(
                "Assessment must be submitted (SUBMITTED_BY_ASSESSOR or later) before assigning "
                f"a quality reviewer (current: {assignment.status})."
            )
        if assignment.assessor is None:
            raise ConflictError("Assignment does not have an original assessor.")

        # Worker active RESEARCH and MEDIA consents required
        self._require_worker_consents(assignment.worker_id)

        # Reviewer must be an active ASSESSOR (excludes ADMIN acting as assessor!)
        reviewer_user = self.db.get(User, payload.reviewer_id)
        if reviewer_user is None:
            raise NotFoundError("Reviewer user not found.")
        if reviewer_user.role != "ASSESSOR":
            raise BadRequestError(
                "Quality reviewer must have role ASSESSOR (admins are excluded)."
            )
        if reviewer_user.status != "ACTIVE":
            raise BadRequestError("Reviewer account is not active.")

        if reviewer_user.id == assignment.assessor.user_id:
            raise ConflictError("Original assessor cannot be assigned as a reviewer.")

        reviewer_profile = self.db.scalar(
            select(AssessorProfile)
            .where(AssessorProfile.user_id == reviewer_user.id)
            .options(selectinload(AssessorProfile.credentials))
        )
        if reviewer_profile is None or not reviewer_profile.active:
            raise BadRequestError("Reviewer lacks an active assessor profile.")

        now = datetime.now(UTC)
        has_valid_cred = any(
            c.status == "VERIFIED" and c.valid_from <= now <= c.valid_until
            for c in reviewer_profile.credentials
        )
        if not has_valid_cred:
            raise BadRequestError("Reviewer lacks a verified non-expired assessor credential.")

        if not _trade_matches_qualification(
            list(reviewer_profile.trade_specialisations or []),
            sector=assignment.qualification.sector,
            title=assignment.qualification.title,
        ):
            raise BadRequestError(
                "Reviewer trade specialisations do not match this qualification's trade."
            )

        # Override 8: exclude anyone who verified ANY evidence on this assessment
        verified_by_reviewer = self.db.scalar(
            select(EvidenceVerification.id)
            .join(Evidence, EvidenceVerification.evidence_id == Evidence.id)
            .where(
                Evidence.assignment_id == assignment.id,
                EvidenceVerification.verifier_id == reviewer_user.id,
            )
            .limit(1)
        )
        if verified_by_reviewer is not None:
            raise ConflictError(
                "An assessor who verified evidence on this assessment cannot serve as reviewer."
            )

        existing_rows = list(
            self.db.scalars(
                select(ReviewerAssignment).where(
                    ReviewerAssignment.assignment_id == assignment.id
                )
            ).all()
        )
        if any(r.reviewer_id == reviewer_user.id for r in existing_rows):
            raise ConflictError("This assessor is already assigned to review this assessment.")

        active_count = sum(1 for r in existing_rows if r.status not in {"VOIDED", "EXCLUDED"})
        if active_count >= settings.QUALITY_MAX_REVIEWERS_PER_ASSESSMENT:
            raise ConflictError(
                f"Maximum of {settings.QUALITY_MAX_REVIEWERS_PER_ASSESSMENT} active reviewers "
                "reached for this assessment."
            )

        if payload.role == "THIRD_ADJUDICATOR" and not self._is_comparison_unlocked_db(
            assignment
        ):
            raise ConflictError(
                "THIRD_ADJUDICATOR can only be assigned after initial review comparison unlocks."
            )

        if payload.random_allocate:
            seed = (
                payload.allocation_seed
                if payload.allocation_seed is not None
                else settings.QUALITY_BOOTSTRAP_SEED
            )
            chosen_condition: str = allocate_condition(seed, assignment.id)
            alloc_seed: int | None = seed
        else:
            if payload.condition is None:
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    "Specify condition ('BASELINE' or 'SKILLBRIDGE') or set random_allocate=true.",
                )
            chosen_condition = payload.condition
            alloc_seed = payload.allocation_seed

        ra = ReviewerAssignment(
            assignment_id=assignment.id,
            reviewer_id=reviewer_user.id,
            original_assessor_user_id=assignment.assessor.user_id,
            assigned_by=ctx.user.id,
            study_code=_random_study_code(is_synthetic=False),
            condition=chosen_condition,
            role=payload.role,
            status="ASSIGNED",
            allocation_seed=alloc_seed,
            due_at=payload.due_at,
            is_synthetic=False,
            created_at=now,
            updated_at=now,
        )
        self.db.add(ra)
        try:
            self.db.flush()
        except IntegrityError as exc:
            self.db.rollback()
            raise ConflictError("Reviewer assignment violates uniqueness constraints.") from exc

        self.audit.log(
            actor_id=ctx.user.id,
            action="REVIEWER_ASSIGNMENT_CREATED",
            entity="reviewer_assignment",
            entity_id=ra.id,
            new={
                "assignment_id": assignment.id,
                "reviewer_id": reviewer_user.id,
                "condition": ra.condition,
                "role": ra.role,
                "allocation_seed": ra.allocation_seed,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(ra)
        return self._to_assignment_read(ra)

    def list_reviewer_assignments_admin(
        self,
        *,
        assignment_id: int | None = None,
        include_synthetic: bool = False,
    ) -> list[ReviewerAssignmentRead]:
        stmt = select(ReviewerAssignment).order_by(ReviewerAssignment.id.desc())
        if assignment_id is not None:
            stmt = stmt.where(ReviewerAssignment.assignment_id == assignment_id)
        if not include_synthetic:
            stmt = stmt.where(ReviewerAssignment.is_synthetic.is_(False))
        return [self._to_assignment_read(r) for r in self.db.scalars(stmt).all()]

    # ------------------------------------------------------------------
    # Blinded Reviewer Queue, Checklist, Scoring, Playback & Submit
    # ------------------------------------------------------------------

    def list_my_reviewer_assignments(self, ctx: RequestContext) -> list[ReviewerSummaryItem]:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only assessors can list their quality review queue.")

        rows = self.db.scalars(
            select(ReviewerAssignment)
            .where(
                ReviewerAssignment.reviewer_id == ctx.user.id,
                ReviewerAssignment.is_synthetic.is_(False),
            )
            .options(
                selectinload(ReviewerAssignment.assignment).selectinload(
                    AssessmentAssignment.qualification
                ),
                selectinload(ReviewerAssignment.assignment).selectinload(
                    AssessmentAssignment.qualification_version
                ),
                selectinload(ReviewerAssignment.reviews),
            )
            .order_by(ReviewerAssignment.created_at.desc(), ReviewerAssignment.id.desc())
        ).all()

        out: list[ReviewerSummaryItem] = []
        for ra in rows:
            criteria = self._pinned_criteria_ordered(ra.assignment.qualification_version_id)
            scored_count = sum(
                1
                for r in ra.reviews
                if r.score is not None or (r.outcome is not None)
            )
            out.append(
                ReviewerSummaryItem(
                    reviewer_assignment_id=ra.id,
                    assignment_id=ra.assignment_id,
                    study_code=ra.study_code,
                    qualification_code=ra.assignment.qualification.code,
                    qualification_title=ra.assignment.qualification.title,
                    qualification_version=ra.assignment.qualification_version.version,
                    condition=cast(StudyCondition, ra.condition),
                    role=cast(ReviewerRole, ra.role),
                    status=cast(ReviewerAssignmentStatus, ra.status),
                    due_at=ra.due_at,
                    started_at=ra.started_at,
                    submitted_at=ra.submitted_at,
                    total_criteria=len(criteria),
                    scored_criteria=scored_count,
                )
            )
        return out

    def get_reviewer_checklist(
        self, ctx: RequestContext, ra_id: int
    ) -> BlindedChecklistResponse:
        ra = self._require_reviewer_assignment(ctx, ra_id, allow_submitted_readonly=True)
        assn = ra.assignment
        criteria = self._pinned_criteria_ordered(assn.qualification_version_id)
        review_by_cid = {r.criterion_id: r for r in ra.reviews}

        # Preload NOS code/title map
        from app.modules.qualifications.models import QualificationNOS

        nos_map = {
            n.id: n
            for n in self.db.scalars(
                select(QualificationNOS).where(
                    QualificationNOS.version_id == assn.qualification_version_id
                )
            ).all()
        }

        is_skillbridge = ra.condition == "SKILLBRIDGE"
        # Evidence & rubric access in BASELINE is strictly stripped.
        # In SKILLBRIDGE, evidence access ends immediately when SUBMITTED (Override 9).
        verified_ev = (
            self._verified_evidence_for_assignment(assn.id)
            if (is_skillbridge and ra.status in {"ASSIGNED", "IN_PROGRESS"})
            else []
        )

        items: list[BlindedCriterionItem] = []
        for c in criteria:
            nos = nos_map[c.nos_id]
            own = review_by_cid.get(c.id)
            rubric_title: str | None = None
            rubric_levels: list[BlindedRubricLevel] | None = None
            if is_skillbridge and c.rubric is not None:
                rubric_title = c.rubric.title
                rubric_levels = [
                    BlindedRubricLevel(
                        label=lvl.label,
                        description=lvl.description,
                        score_value=lvl.score_value,
                        outcome_value=lvl.outcome_value,
                        sort_order=lvl.sort_order,
                    )
                    for lvl in sorted(c.rubric.levels, key=lambda x: (x.sort_order, x.id))
                ]
            items.append(
                BlindedCriterionItem(
                    criterion_id=c.id,
                    nos_id=c.nos_id,
                    nos_code=nos.nos_code,
                    nos_title=nos.title,
                    criterion_code=c.criterion_code,
                    description=c.description,
                    scoring_type=cast(Any, c.scoring_type),
                    max_score=c.max_score,
                    allowed_outcomes=list(c.allowed_outcomes or []),
                    mandatory=c.mandatory,
                    safety_critical=c.safety_critical,
                    rubric_title=rubric_title,
                    rubric_levels=rubric_levels,
                    review_id=own.id if own else None,
                    score=own.score if own else None,
                    outcome=own.outcome if own else None,
                    note=own.note if own else None,
                    submitted=own.submitted if own else False,
                    version=own.version if own else 1,
                )
            )

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALITY_REVIEW_CHECKLIST_VIEWED",
            entity="reviewer_assignment",
            entity_id=ra.id,
            new={"condition": ra.condition, "criteria_count": len(items)},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return BlindedChecklistResponse(
            reviewer_assignment_id=ra.id,
            assignment_id=ra.assignment_id,
            study_code=ra.study_code,
            qualification_code=assn.qualification.code,
            qualification_title=assn.qualification.title,
            qualification_version=assn.qualification_version.version,
            condition=cast(StudyCondition, ra.condition),
            role=cast(ReviewerRole, ra.role),
            status=cast(ReviewerAssignmentStatus, ra.status),
            read_only=(ra.status == "SUBMITTED"),
            official_non_mutation_notice=_OFFICIAL_NON_MUTATION_NOTICE,
            baseline_information_notice=(
                _BASELINE_INFO_NOTICE if ra.condition == "BASELINE" else None
            ),
            criteria=items,
            verified_evidence=verified_ev,
        )

    def list_reviewer_verified_evidence(
        self, ctx: RequestContext, ra_id: int
    ) -> list[ReviewerVerifiedEvidenceItem]:
        ra = self._require_reviewer_assignment(ctx, ra_id, allow_submitted_readonly=False)
        if ra.condition != "SKILLBRIDGE":
            raise ForbiddenError(
                "Evidence viewing is disabled for BASELINE unstructured review assignments."
            )
        return self._verified_evidence_for_assignment(ra.assignment_id)

    def get_reviewer_evidence_playback_url(
        self,
        ctx: RequestContext,
        ra_id: int,
        evidence_id: int,
        *,
        variant: str = "playback",
    ) -> ReviewerPlaybackUrlRead:
        if self.storage is None:
            raise RuntimeError("ObjectStorage is not configured.")
        ra = self._require_reviewer_assignment(ctx, ra_id, allow_submitted_readonly=False)
        if ra.condition != "SKILLBRIDGE":
            raise ForbiddenError(
                "Evidence playback is disabled for BASELINE unstructured review assignments."
            )
        if variant != "playback":
            raise ForbiddenError(
                "Quality reviewers may only access playback copies (no original downloads)."
            )

        ev = self.db.scalar(
            select(Evidence).where(
                Evidence.id == evidence_id,
                Evidence.assignment_id == ra.assignment_id,
            )
        )
        if ev is None:
            raise NotFoundError("Evidence item not found on this review assignment.")
        if ev.status != "VERIFIED":
            raise ForbiddenError("Quality reviewers may access VERIFIED evidence only.")

        if ev.type in ("VIDEO", "PHOTO") and ev.playback_key:
            target_key = ev.playback_key
            serve_mime = "video/mp4" if ev.type == "VIDEO" else "image/jpeg"
        elif ev.type in ("DOC", "AUDIO") and ev.storage_key:
            target_key = ev.storage_key
            serve_mime = ev.mime
        else:
            raise ConflictError("Playback derivative is not available for this evidence item.")

        expires_in = settings.EVIDENCE_STREAM_URL_EXPIRY_SECONDS
        signed_url = self.storage.generate_presigned_get_url(
            key=target_key,
            mime_type=serve_mime,
            original_filename=ev.original_filename,
            expires_in_seconds=expires_in,
            force_attachment=(ev.type == "DOC"),
        )
        self.db.add(
            EvidenceAccessLog(
                evidence_id=ev.id,
                actor_id=ctx.user.id,
                action="QUALITY_PLAYBACK_URL_ISSUED",
                ip=ctx.ip,
                device=ctx.device[:256] if ctx.device else None,
            )
        )
        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALITY_EVIDENCE_PLAYBACK_URL_ISSUED",
            entity="evidence",
            entity_id=ev.id,
            new={"reviewer_assignment_id": ra.id, "expires_in_seconds": expires_in},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return ReviewerPlaybackUrlRead(
            evidence_id=ev.id,
            variant="playback",
            url=signed_url,
            expires_in_seconds=expires_in,
            mime=serve_mime,
        )

    def upsert_reviewer_criterion(
        self,
        ctx: RequestContext,
        ra_id: int,
        criterion_id: int,
        payload: AssessorReviewUpsertRequest,
    ) -> AssessorReviewRead:
        ra = self._require_reviewer_assignment(
            ctx, ra_id, for_update=True, allow_submitted_readonly=False
        )
        criteria = self._pinned_criteria_ordered(ra.assignment.qualification_version_id)
        crit = next((c for c in criteria if c.id == criterion_id), None)
        if crit is None:
            raise NotFoundError("Criterion does not belong to this assessment version.")

        clean_score, clean_outcome, clean_note = validate_value_for_criterion(
            crit,
            score=payload.score,
            outcome=payload.outcome,
            observation=payload.note,
        )

        existing = self.db.scalar(
            select(AssessorReview)
            .where(
                AssessorReview.reviewer_assignment_id == ra.id,
                AssessorReview.criterion_id == criterion_id,
            )
            .with_for_update()
        )
        if existing is not None:
            if (
                payload.client_id
                and existing.client_id == payload.client_id
                and existing.score == clean_score
                and existing.outcome == clean_outcome
                and existing.note == clean_note
            ):
                return AssessorReviewRead.model_validate(existing, from_attributes=True)
            if payload.version is not None and existing.version != payload.version:
                raise ConflictError(
                    "Review criterion was modified concurrently (version mismatch)."
                )
            now = datetime.now(UTC)
            existing.score = clean_score
            existing.outcome = clean_outcome
            existing.note = clean_note
            existing.client_id = payload.client_id
            existing.updated_at = now
            target = existing
        else:
            now = datetime.now(UTC)
            target = AssessorReview(
                reviewer_assignment_id=ra.id,
                criterion_id=criterion_id,
                score=clean_score,
                outcome=clean_outcome,
                note=clean_note,
                submitted=False,
                version=1,
                client_id=payload.client_id,
                is_synthetic=False,
                created_at=now,
                updated_at=now,
            )
            self.db.add(target)

        if ra.status == "ASSIGNED":
            ra.status = "IN_PROGRESS"
            ra.started_at = now
            ra.updated_at = now

        try:
            self.db.flush()
        except StaleDataError as exc:
            self.db.rollback()
            raise ConflictError("Concurrent update conflict on quality review.") from exc

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALITY_REVIEW_SAVED",
            entity="assessor_review",
            entity_id=target.id,
            new={"reviewer_assignment_id": ra.id, "criterion_id": criterion_id},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(target)
        return AssessorReviewRead.model_validate(target, from_attributes=True)

    def submit_reviewer_assignment(
        self, ctx: RequestContext, ra_id: int
    ) -> SubmitReviewResponse:
        ra = self._require_reviewer_assignment(
            ctx, ra_id, for_update=True, allow_submitted_readonly=True
        )
        if ra.status == "SUBMITTED":
            assert ra.submitted_at is not None
            return SubmitReviewResponse(
                reviewer_assignment_id=ra.id,
                status="SUBMITTED",
                submitted_at=ra.submitted_at,
                read_only=True,
            )

        criteria = self._pinned_criteria_ordered(ra.assignment.qualification_version_id)
        review_by_cid = {r.criterion_id: r for r in ra.reviews}
        missing_codes: list[str] = []
        for c in criteria:
            row = review_by_cid.get(c.id)
            if row is None:
                missing_codes.append(c.criterion_code)
                continue
            is_na = row.outcome == "NOT_ASSESSED" and bool(row.note and len(row.note.strip()) >= 3)
            has_val = row.score is not None or (
                row.outcome is not None and row.outcome != "NOT_ASSESSED"
            )
            if not (has_val or is_na):
                missing_codes.append(c.criterion_code)

        if missing_codes:
            raise AppError(
                status_code=409,
                code="INCOMPLETE_QUALITY_REVIEW",
                message=(
                    "Every criterion must be scored or explicitly marked NOT_ASSESSED with a "
                    f"reason before submitting ({len(missing_codes)} remaining)."
                ),
                details={"missing_criteria_count": len(missing_codes)},
            )

        now = datetime.now(UTC)
        ra.status = "SUBMITTED"
        ra.submitted_at = now
        ra.updated_at = now
        for row in ra.reviews:
            row.submitted = True
            row.updated_at = now

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALITY_REVIEW_SUBMITTED",
            entity="reviewer_assignment",
            entity_id=ra.id,
            new={"assignment_id": ra.assignment_id, "criteria_count": len(criteria)},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return SubmitReviewResponse(
            reviewer_assignment_id=ra.id,
            status="SUBMITTED",
            submitted_at=now,
            read_only=True,
        )

    # ------------------------------------------------------------------
    # Comparison Unlock & Disputes (NEVER touches official results)
    # ------------------------------------------------------------------

    def _is_comparison_unlocked_db(self, assignment: AssessmentAssignment) -> bool:
        if assignment.status not in _ELIGIBLE_ASSIGNMENT_STATUSES:
            return False
        second_rows = self.db.scalars(
            select(ReviewerAssignment).where(
                ReviewerAssignment.assignment_id == assignment.id,
                ReviewerAssignment.role == "SECOND",
            )
        ).all()
        submitted_count = sum(1 for r in second_rows if r.status == "SUBMITTED")
        active_pending = sum(1 for r in second_rows if r.status in {"ASSIGNED", "IN_PROGRESS"})
        return submitted_count >= 1 and active_pending == 0

    def _require_comparison_actor(
        self, ctx: RequestContext, assignment: AssessmentAssignment
    ) -> list[ReviewerAssignment]:
        all_ras = list(
            self.db.scalars(
                select(ReviewerAssignment)
                .where(ReviewerAssignment.assignment_id == assignment.id)
                .options(selectinload(ReviewerAssignment.reviews))
                .order_by(ReviewerAssignment.id.asc())
            ).all()
        )
        if ctx.user.role == "ADMIN":
            return all_ras
        if ctx.user.role == "ASSESSOR":
            is_submitted_reviewer = any(
                r.reviewer_id == ctx.user.id and r.status == "SUBMITTED" for r in all_ras
            )
            is_orig_assessor = is_assessor_assigned_to_worker(
                self.db,
                assessor_user_id=ctx.user.id,
                worker_id=assignment.worker_id,
            )
            if not (is_submitted_reviewer or is_orig_assessor):
                raise ForbiddenError(
                    "Only the assigned assessor, a submitted reviewer on this assessment, "
                    "or an admin can access comparison."
                )
            return all_ras
        raise ForbiddenError("Access denied.")

    def get_comparison(
        self, ctx: RequestContext, assignment_id: int
    ) -> AssessmentComparisonResponse:
        assignment = self.db.scalar(
            select(AssessmentAssignment)
            .where(AssessmentAssignment.id == assignment_id)
            .options(
                selectinload(AssessmentAssignment.qualification),
                selectinload(AssessmentAssignment.qualification_version),
                selectinload(AssessmentAssignment.assessor),
            )
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")

        all_ras = self._require_comparison_actor(ctx, assignment)
        if not self._is_comparison_unlocked_db(assignment):
            raise ConflictError(
                "Consistency comparison is locked until the original assessment and all "
                "assigned reviewers have submitted."
            )

        # Submitted non-excluded SECOND and THIRD_ADJUDICATOR reviewers (voided/excluded hidden).
        visible_ras = [r for r in all_ras if r.status == "SUBMITTED"]
        if not visible_ras:
            raise ConflictError("No submitted quality reviews are available for comparison.")

        orig_results = {
            r.criterion_id: r
            for r in self.db.scalars(
                select(AssessmentResult).where(AssessmentResult.assignment_id == assignment.id)
            ).all()
        }
        criteria = self._pinned_criteria_ordered(assignment.qualification_version_id)

        from app.modules.qualifications.models import QualificationNOS

        nos_map = {
            n.id: n.nos_code
            for n in self.db.scalars(
                select(QualificationNOS).where(
                    QualificationNOS.version_id == assignment.qualification_version_id
                )
            ).all()
        }

        ev_all = self._verified_evidence_for_assignment(assignment.id)
        ev_by_cid: dict[int, list[ReviewerVerifiedEvidenceItem]] = defaultdict(list)
        for ev in ev_all:
            ev_by_cid[ev.criterion_id].append(ev)

        disputes_all = self.db.scalars(
            select(Dispute)
            .where(Dispute.assignment_id == assignment.id)
            .order_by(Dispute.id.asc())
        ).all()
        disputes_by_cid: dict[int, list[DisputeRead]] = defaultdict(list)
        for d in disputes_all:
            disputes_by_cid[d.criterion_id].append(
                DisputeRead(
                    id=d.id,
                    assignment_id=d.assignment_id,
                    criterion_id=d.criterion_id,
                    status=cast(Any, d.status),
                    opened_by=d.opened_by,
                    opened_at=d.opened_at,
                    resolution_note=d.resolution_note,
                    resolved_by=d.resolved_by,
                    resolved_at=d.resolved_at,
                    final_value=d.final_value,
                    adjudicator_review_id=d.adjudicator_review_id,
                    is_synthetic=d.is_synthetic,
                )
            )

        orig_user_id = assignment.assessor.user_id if assignment.assessor else 0
        orig_pseudo = _pseudo_rater_code(orig_user_id, is_synthetic=assignment.is_synthetic)

        rows: list[ComparisonCriterionRow] = []
        tol = settings.QUALITY_DISPUTE_NUMERIC_TOLERANCE
        for c in criteria:
            entries: list[ComparisonRaterEntry] = []
            orig = orig_results.get(c.id)
            if orig is not None:
                entries.append(
                    ComparisonRaterEntry(
                        rater_pseudo_code=orig_pseudo,
                        rater_role="ORIGINAL_ASSESSOR",
                        condition="SKILLBRIDGE",
                        score=orig.score,
                        outcome=orig.outcome,
                        note=orig.observation,
                    )
                )
            second_scores_for_diff: list[Any] = []
            if orig is not None:
                second_scores_for_diff.append(
                    orig.score if c.scoring_type == "NUMERIC" else orig.outcome
                )

            for ra in visible_ras:
                rev_row = next((rv for rv in ra.reviews if rv.criterion_id == c.id), None)
                if rev_row is None:
                    continue
                entries.append(
                    ComparisonRaterEntry(
                        rater_pseudo_code=_pseudo_rater_code(
                            ra.reviewer_id, is_synthetic=ra.is_synthetic
                        ),
                        rater_role=cast(Any, ra.role),
                        condition=ra.condition,
                        score=rev_row.score,
                        outcome=rev_row.outcome,
                        note=rev_row.note,
                    )
                )
                if ra.role == "SECOND":
                    second_scores_for_diff.append(
                        rev_row.score if c.scoring_type == "NUMERIC" else rev_row.outcome
                    )

            differs = False
            diff_summary: str | None = None
            has_na = any(v == "NOT_ASSESSED" or v is None for v in second_scores_for_diff)
            if has_na:
                differs = False
                diff_summary = "Not rated by all initial raters (excluded from kappa/ICC)"
            elif len(second_scores_for_diff) >= 2:
                if c.scoring_type == "NUMERIC":
                    nums = [float(x) for x in second_scores_for_diff]
                    spread = max(nums) - min(nums)
                    if spread > tol:
                        differs = True
                        diff_summary = f"Numeric spread {spread:.2f} (> {tol:.2f})"
                else:
                    if len({str(x) for x in second_scores_for_diff}) > 1:
                        differs = True
                        diff_summary = "Categorical outcomes differ"

            r_levels = (
                [
                    BlindedRubricLevel(
                        label=lvl.label,
                        description=lvl.description,
                        score_value=lvl.score_value,
                        outcome_value=lvl.outcome_value,
                        sort_order=lvl.sort_order,
                    )
                    for lvl in sorted(c.rubric.levels, key=lambda x: (x.sort_order, x.id))
                ]
                if c.rubric is not None
                else []
            )
            rows.append(
                ComparisonCriterionRow(
                    criterion_id=c.id,
                    nos_code=nos_map[c.nos_id],
                    criterion_code=c.criterion_code,
                    description=c.description,
                    scoring_type=cast(Any, c.scoring_type),
                    max_score=c.max_score,
                    rubric_levels=r_levels,
                    entries=entries,
                    differs=differs,
                    difference_summary=diff_summary,
                    verified_evidence=ev_by_cid.get(c.id, []),
                    disputes=disputes_by_cid.get(c.id, []),
                )
            )

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALITY_COMPARISON_VIEWED",
            entity="assessment_assignment",
            entity_id=assignment.id,
            new={"criteria_count": len(rows)},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return AssessmentComparisonResponse(
            assignment_id=assignment.id,
            study_code=visible_ras[0].study_code,
            qualification_code=assignment.qualification.code,
            qualification_title=assignment.qualification.title,
            qualification_version=assignment.qualification_version.version,
            unlocked=True,
            official_non_mutation_notice=_OFFICIAL_NON_MUTATION_NOTICE,
            metrics_before_discussion_notice=_METRICS_BEFORE_DISCUSSION_NOTICE,
            criteria=rows,
        )

    def open_dispute(self, ctx: RequestContext, payload: DisputeOpenRequest) -> DisputeRead:
        assignment = self.db.scalar(
            select(AssessmentAssignment).where(AssessmentAssignment.id == payload.assignment_id)
        )
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_comparison_actor(ctx, assignment)
        if not self._is_comparison_unlocked_db(assignment):
            raise ConflictError("Disputes can only be opened after comparison unlocks.")

        crit = self.db.get(PerformanceCriterion, payload.criterion_id)
        if crit is None:
            raise NotFoundError("Criterion not found.")
        existing_open = self.db.scalar(
            select(Dispute).where(
                Dispute.assignment_id == assignment.id,
                Dispute.criterion_id == crit.id,
                Dispute.status == "OPEN",
            )
        )
        if existing_open is not None:
            raise ConflictError("An OPEN dispute already exists for this criterion.")

        now = datetime.now(UTC)
        disp = Dispute(
            assignment_id=assignment.id,
            criterion_id=crit.id,
            status="OPEN",
            opened_by=ctx.user.id,
            opened_at=now,
            resolution_note=payload.note.strip() if payload.note else None,
            is_synthetic=False,
        )
        self.db.add(disp)
        self.db.flush()
        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALITY_DISPUTE_OPENED",
            entity="dispute",
            entity_id=disp.id,
            new={"assignment_id": assignment.id, "criterion_id": crit.id},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(disp)
        return DisputeRead.model_validate(disp, from_attributes=True)

    def resolve_dispute(
        self, ctx: RequestContext, dispute_id: int, payload: DisputeResolveRequest
    ) -> DisputeRead:
        disp = self.db.scalar(
            select(Dispute).where(Dispute.id == dispute_id).with_for_update()
        )
        if disp is None:
            raise NotFoundError("Dispute not found.")
        assignment = self.db.get(AssessmentAssignment, disp.assignment_id)
        assert assignment is not None
        self._require_comparison_actor(ctx, assignment)

        if disp.status != "OPEN":
            raise ConflictError(f"Dispute is already {disp.status}.")

        crit = self.db.scalar(
            select(PerformanceCriterion)
            .where(PerformanceCriterion.id == disp.criterion_id)
            .options(
                selectinload(PerformanceCriterion.rubric).selectinload(Rubric.levels)
            )
        )
        assert crit is not None
        clean_score, clean_outcome, clean_note = validate_value_for_criterion(
            crit,
            score=payload.score,
            outcome=payload.outcome,
            observation=payload.note,
        )

        if payload.adjudicator_review_id is not None:
            adj_rev = self.db.scalar(
                select(AssessorReview)
                .join(
                    ReviewerAssignment,
                    AssessorReview.reviewer_assignment_id == ReviewerAssignment.id,
                )
                .where(
                    AssessorReview.id == payload.adjudicator_review_id,
                    ReviewerAssignment.assignment_id == assignment.id,
                    ReviewerAssignment.role == "THIRD_ADJUDICATOR",
                    ReviewerAssignment.status == "SUBMITTED",
                )
            )
            if adj_rev is None:
                raise ConflictError(
                    "Referenced THIRD_ADJUDICATOR review not found or not submitted."
                )

        now = datetime.now(UTC)
        disp.status = "RESOLVED"
        disp.resolution_note = payload.resolution_note.strip()
        disp.resolved_by = ctx.user.id
        disp.resolved_at = now
        disp.adjudicator_review_id = payload.adjudicator_review_id
        # Research reference value ONLY; NEVER modifies assessment_results!
        disp.final_value = {
            "score": str(clean_score) if clean_score is not None else None,
            "outcome": clean_outcome,
            "note": clean_note,
            "research_only": True,
        }

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALITY_DISPUTE_RESOLVED",
            entity="dispute",
            entity_id=disp.id,
            new={"assignment_id": assignment.id, "criterion_id": crit.id},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(disp)
        return DisputeRead.model_validate(disp, from_attributes=True)

    def withdraw_dispute(
        self, ctx: RequestContext, dispute_id: int, payload: DisputeWithdrawRequest
    ) -> DisputeRead:
        disp = self.db.scalar(
            select(Dispute).where(Dispute.id == dispute_id).with_for_update()
        )
        if disp is None:
            raise NotFoundError("Dispute not found.")
        assignment = self.db.get(AssessmentAssignment, disp.assignment_id)
        assert assignment is not None
        self._require_comparison_actor(ctx, assignment)
        if disp.status != "OPEN":
            raise ConflictError(f"Dispute is already {disp.status}.")

        now = datetime.now(UTC)
        disp.status = "WITHDRAWN"
        disp.resolved_by = ctx.user.id
        disp.resolved_at = now
        if payload.reason and payload.reason.strip():
            disp.resolution_note = payload.reason.strip()

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALITY_DISPUTE_WITHDRAWN",
            entity="dispute",
            entity_id=disp.id,
            new={"assignment_id": assignment.id, "criterion_id": disp.criterion_id},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(disp)
        return DisputeRead.model_validate(disp, from_attributes=True)

    # ------------------------------------------------------------------
    # Analytics Engine Wiring, Fingerprint Caching, Personal Metrics & CSV
    # ------------------------------------------------------------------

    def _build_observations(
        self,
        *,
        include_synthetic: bool = False,
        condition_filter: str | None = None,
        trade_filter: str | None = None,
        qualification_code: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        criterion_code: str | None = None,
        participant_user_id: int | None = None,
    ) -> tuple[tuple[RatingObservation, ...], int, tuple[str, ...]]:
        """
        Collect submitted `SECOND` reviewer assignments paired with submitted official
        `AssessmentResult`s. Strictly excludes `THIRD_ADJUDICATOR`, `VOIDED`, and
        `EXCLUDED` reviews. Also computes exclusion counts/dates from `EXCLUDED` rows.
        """
        excl_stmt = select(ReviewerAssignment).where(ReviewerAssignment.status == "EXCLUDED")
        if not include_synthetic:
            excl_stmt = excl_stmt.where(ReviewerAssignment.is_synthetic.is_(False))
        excluded_rows = self.db.scalars(excl_stmt).all()
        excl_dates = tuple(
            sorted(
                {
                    r.excluded_at.astimezone(UTC).date().isoformat()
                    for r in excluded_rows
                    if r.excluded_at is not None
                }
            )
        )

        stmt = (
            select(ReviewerAssignment)
            .where(
                ReviewerAssignment.role == "SECOND",
                ReviewerAssignment.status == "SUBMITTED",
            )
            .options(
                selectinload(ReviewerAssignment.assignment).selectinload(
                    AssessmentAssignment.qualification
                ),
                selectinload(ReviewerAssignment.assignment).selectinload(
                    AssessmentAssignment.assessor
                ),
                selectinload(ReviewerAssignment.reviews),
            )
            .order_by(ReviewerAssignment.id.asc())
        )
        if not include_synthetic:
            stmt = stmt.where(ReviewerAssignment.is_synthetic.is_(False))
        if condition_filter:
            stmt = stmt.where(ReviewerAssignment.condition == condition_filter.strip().upper())

        ra_rows = self.db.scalars(stmt).all()

        filtered_ras: list[ReviewerAssignment] = []
        for ra in ra_rows:
            assn = ra.assignment
            qual = assn.qualification
            if trade_filter:
                t_clean = trade_filter.strip().lower()
                if t_clean not in qual.sector.lower() and t_clean not in qual.title.lower():
                    continue
            if qualification_code and qual.code != qualification_code.strip():
                continue
            if date_from and (ra.submitted_at is None or ra.submitted_at < date_from):
                continue
            if date_to and (ra.submitted_at is None or ra.submitted_at > date_to):
                continue
            if participant_user_id is not None:
                is_part = ra.reviewer_id == participant_user_id or (
                    assn.assessor is not None and assn.assessor.user_id == participant_user_id
                )
                if not is_part:
                    continue
            filtered_ras.append(ra)

        if not filtered_ras:
            return (), len(excluded_rows), excl_dates

        by_assn: dict[int, list[ReviewerAssignment]] = defaultdict(list)
        for ra in filtered_ras:
            by_assn[ra.assignment_id].append(ra)

        assn_ids = list(by_assn.keys())
        orig_res_by_assn: dict[int, dict[int, AssessmentResult]] = defaultdict(dict)
        for res in self.db.scalars(
            select(AssessmentResult).where(AssessmentResult.assignment_id.in_(assn_ids))
        ).all():
            orig_res_by_assn[res.assignment_id][res.criterion_id] = res

        # Load all criteria + rubrics referenced across these qualification versions
        qver_ids = {ra.assignment.qualification_version_id for ra in filtered_ras}
        crit_by_id: dict[int, PerformanceCriterion] = {}
        for qvid in qver_ids:
            for c in self._pinned_criteria_ordered(qvid):
                crit_by_id[c.id] = c

        observations: list[RatingObservation] = []
        for aid in sorted(assn_ids):
            ras = by_assn[aid]
            # Condition on the assignment (per Override 4, pairs on an assessment share condition,
            # or take first if split)
            cond = cast(StudyCondition, ras[0].condition)
            orig_map = orig_res_by_assn.get(aid, {})
            orig_rater_code = _pseudo_rater_code(
                ras[0].original_assessor_user_id, is_synthetic=ras[0].is_synthetic
            )

            # Intersection of criteria evaluated across this assignment's pinned version
            for cid, orig_row in sorted(orig_map.items()):
                crit = crit_by_id.get(cid)
                if crit is None:
                    continue
                if criterion_code and crit.criterion_code != criterion_code.strip():
                    continue

                # Determine discrete vs continuous numeric bucket
                bucket_type: ScoringBucketType
                level_lookup: dict[Decimal, int] | None = None
                num_levels: int | None = None
                if crit.scoring_type == "NUMERIC":
                    raw_levels = (
                        sorted(
                            {
                                Decimal(str(lvl.score_value)).quantize(Decimal("0.01"))
                                for lvl in crit.rubric.levels
                                if lvl.score_value is not None
                            }
                        )
                        if (crit.rubric and crit.rubric.levels)
                        else []
                    )
                    if len(raw_levels) >= 2:
                        bucket_type = "NUMERIC_DISCRETE"
                        level_lookup = {val: idx for idx, val in enumerate(raw_levels)}
                        num_levels = len(raw_levels)
                    else:
                        bucket_type = "NUMERIC_CONTINUOUS"
                elif crit.scoring_type == "PASS_FAIL":
                    bucket_type = "PASS_FAIL"
                else:
                    bucket_type = "CATEGORICAL"

                def _encode(
                    score: Decimal | None,
                    outcome: str | None,
                    b_type: ScoringBucketType = bucket_type,
                    l_map: dict[Decimal, int] | None = level_lookup,
                ) -> tuple[str | int | float | None, bool]:
                    if outcome == "NOT_ASSESSED":
                        return "NOT_ASSESSED", True
                    if b_type in ("CATEGORICAL", "PASS_FAIL"):
                        return (outcome, False) if outcome is not None else (None, True)
                    if score is None:
                        return None, True
                    if b_type == "NUMERIC_DISCRETE" and l_map is not None:
                        q_score = Decimal(str(score)).quantize(Decimal("0.01"))
                        idx = l_map.get(q_score)
                        return (idx, False) if idx is not None else (None, True)
                    return float(score), False

                orig_encoded, orig_na = _encode(orig_row.score, orig_row.outcome)
                rev_pairs: list[tuple[str, str | int | float | None]] = []
                any_na = orig_na
                for ra in ras:
                    rev_row = next((rv for rv in ra.reviews if rv.criterion_id == cid), None)
                    if rev_row is None:
                        continue
                    rev_code = _pseudo_rater_code(ra.reviewer_id, is_synthetic=ra.is_synthetic)
                    val_enc, rev_na = _encode(rev_row.score, rev_row.outcome)
                    if rev_na:
                        any_na = True
                    rev_pairs.append((rev_code, val_enc))

                if not rev_pairs:
                    continue

                observations.append(
                    RatingObservation(
                        assignment_id=aid,
                        criterion_id=cid,
                        criterion_code=crit.criterion_code,
                        criterion_description=crit.description,
                        scoring_type=bucket_type,
                        condition=cond,
                        original_rater_code=orig_rater_code,
                        original_value=orig_encoded,
                        reviewer_values=tuple(rev_pairs),
                        num_rubric_levels=num_levels,
                        is_not_assessed_any=any_na,
                    )
                )

        return tuple(observations), len(excluded_rows), excl_dates

    def _config_from_settings(self) -> ConsistencyConfig:
        return ConsistencyConfig(
            min_sample_items=settings.QUALITY_MIN_SAMPLE_ITEMS,
            min_assessments_per_condition=settings.QUALITY_MIN_ASSESSMENTS_PER_CONDITION,
            prevalence_threshold=settings.QUALITY_PREVALENCE_THRESHOLD,
            bootstrap_resamples=settings.QUALITY_BOOTSTRAP_RESAMPLES,
            bootstrap_seed=settings.QUALITY_BOOTSTRAP_SEED,
            bootstrap_timeout_seconds=settings.QUALITY_BOOTSTRAP_TIMEOUT_SECONDS,
            numeric_disagreement_tolerance=settings.QUALITY_DISPUTE_NUMERIC_TOLERANCE,
        )

    def _convert_buckets(self, buckets: tuple[BucketMetrics, ...]) -> list[BucketMetricsRead]:
        return [
            BucketMetricsRead(
                scoring_type=b.scoring_type,
                n_items=b.n_items,
                n_assessments=b.n_assessments,
                not_rated_by_both_count=b.not_rated_by_both_count,
                exact_agreement_rate=_dec6(b.exact_agreement_rate),
                mean_absolute_difference=_dec6(b.mean_absolute_difference),
                metrics=[
                    MetricEstimateRead(
                        metric=m.metric,
                        value=_dec6(m.value),
                        ci_low=_dec6(m.ci_low),
                        ci_high=_dec6(m.ci_high),
                        n_items=m.n_items,
                        n_raters=m.n_raters,
                        method=m.method,
                        warnings=list(m.warnings),
                    )
                    for m in b.metrics
                ],
            )
            for b in buckets
        ]

    def _build_analytics_response(
        self,
        out: ConsistencyAnalysisOutput,
        *,
        include_synthetic: bool,
        consent_exclusion_dates: tuple[str, ...],
        cached: bool,
        trend: list[AgreementTrendPoint],
    ) -> QualityAnalyticsResponse:
        cond_map: dict[str, list[BucketMetricsRead]] = {
            cond: self._convert_buckets(b_tuple)
            for cond, b_tuple in out.condition_buckets.items()
        }
        comps: list[ConditionComparisonRead] = []
        for c in out.condition_comparisons:
            cc: ConditionComparison = c
            comps.append(
                ConditionComparisonRead(
                    scoring_type=cc.scoring_type,
                    metric_name=cc.metric_name,
                    available=cc.available,
                    unavailable_reason=cc.unavailable_reason,
                    baseline_assessments=cc.baseline_assessments,
                    skillbridge_assessments=cc.skillbridge_assessments,
                    baseline_reviewers=cc.baseline_reviewers,
                    skillbridge_reviewers=cc.skillbridge_reviewers,
                    baseline_value=_dec6(cc.baseline_value),
                    baseline_ci_low=_dec6(cc.baseline_ci_low),
                    baseline_ci_high=_dec6(cc.baseline_ci_high),
                    skillbridge_value=_dec6(cc.skillbridge_value),
                    skillbridge_ci_low=_dec6(cc.skillbridge_ci_low),
                    skillbridge_ci_high=_dec6(cc.skillbridge_ci_high),
                    observed_difference=_dec6(cc.observed_difference),
                    difference_ci_low=_dec6(cc.difference_ci_low),
                    difference_ci_high=_dec6(cc.difference_ci_high),
                    bootstrap_resamples_completed=cc.bootstrap_resamples_completed,
                    warnings=list(cc.warnings),
                )
            )
        return QualityAnalyticsResponse(
            engine_version=out.engine_version,
            input_fingerprint=out.input_fingerprint,
            cached_from_fingerprint=cached,
            is_synthetic_included=include_synthetic,
            synthetic_warning_banner=_SYNTHETIC_BANNER if include_synthetic else None,
            official_non_mutation_notice=_OFFICIAL_NON_MUTATION_NOTICE,
            baseline_information_notice=_BASELINE_INFO_NOTICE,
            metrics_before_discussion_notice=_METRICS_BEFORE_DISCUSSION_NOTICE,
            rubric_clarity_notice=_RUBRIC_CLARITY_NOTICE,
            total_assessments=out.total_assessments,
            total_valid_items=out.total_valid_items,
            not_rated_by_both_count=out.not_rated_by_both_count,
            excluded_by_consent_count=out.excluded_by_consent_count,
            consent_exclusion_dates=list(consent_exclusion_dates),
            bootstrap_resamples_requested=out.bootstrap_resamples_requested,
            bootstrap_resamples_completed=out.bootstrap_resamples_completed,
            overall_buckets=self._convert_buckets(out.overall_buckets),
            condition_buckets=cond_map,
            condition_comparisons=comps,
            most_disputed_criteria=[
                DisputedCriterionSummaryRead(
                    criterion_id=d.criterion_id,
                    criterion_code=d.criterion_code,
                    criterion_description=d.criterion_description,
                    scoring_type=d.scoring_type,
                    n_items=d.n_items,
                    disagreement_count=d.disagreement_count,
                    disagreement_rate=Decimal(f"{d.disagreement_rate:.6f}"),
                    mean_absolute_difference=_dec6(d.mean_absolute_difference),
                )
                for d in out.most_disputed_criteria
            ],
            rubric_ambiguity=[
                RubricAmbiguityItemRead(
                    criterion_id=a.criterion_id,
                    criterion_code=a.criterion_code,
                    criterion_description=a.criterion_description,
                    scoring_type=a.scoring_type,
                    baseline_items=a.baseline_items,
                    skillbridge_items=a.skillbridge_items,
                    baseline_disagreement_rate=_dec6(a.baseline_disagreement_rate),
                    skillbridge_disagreement_rate=_dec6(a.skillbridge_disagreement_rate),
                    disagreement_rate_gap=_dec6(a.disagreement_rate_gap),
                )
                for a in out.rubric_ambiguity
            ],
            trend=trend,
            warnings=list(out.warnings),
        )

    def _load_trend(self, *, include_synthetic: bool) -> list[AgreementTrendPoint]:
        stmt = (
            select(ReviewAgreementResult)
            .where(
                ReviewAgreementResult.scope == "STUDY",
                ReviewAgreementResult.metric == "study_snapshot",
            )
            .order_by(ReviewAgreementResult.computed_at.asc(), ReviewAgreementResult.id.asc())
        )
        if not include_synthetic:
            stmt = stmt.where(ReviewAgreementResult.is_synthetic.is_(False))
        snaps = self.db.scalars(stmt).all()
        points: list[AgreementTrendPoint] = []
        for s in snaps:
            raw_metrics = (s.payload or {}).get("summary_metrics") or {}
            summary = {
                str(k): Decimal(str(v)) if v is not None else None
                for k, v in raw_metrics.items()
            }
            points.append(
                AgreementTrendPoint(
                    computed_at=s.computed_at,
                    input_fingerprint=s.input_fingerprint,
                    n_items=s.n_items,
                    is_synthetic=s.is_synthetic,
                    summary_metrics=summary,
                )
            )
        return points

    def analyze_and_persist(
        self, ctx: RequestContext, *, include_synthetic: bool = False
    ) -> QualityAnalyticsResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins can trigger consistency analytics recomputation.")

        obs, excl_count, excl_dates = self._build_observations(
            include_synthetic=include_synthetic
        )
        from app.modules.governance.ai_logging import track_ai_call

        cfg = self._config_from_settings()
        with track_ai_call("assessor_consistency", db=self.db):
            out = analyze_consistency(
                obs,
                config=cfg,
                excluded_by_consent_count=excl_count,
                consent_exclusion_dates=excl_dates,
            )

        # Fingerprint caching (Override 13): reuse cached immutable STUDY snapshot if unchanged!
        cached_snap = self.db.scalar(
            select(ReviewAgreementResult)
            .where(
                ReviewAgreementResult.scope == "STUDY",
                ReviewAgreementResult.metric == "study_snapshot",
                ReviewAgreementResult.input_fingerprint == out.input_fingerprint,
                ReviewAgreementResult.is_synthetic.is_(include_synthetic),
            )
            .order_by(ReviewAgreementResult.id.desc())
            .limit(1)
        )
        if cached_snap is not None:
            payload_resp = QualityAnalyticsResponse.model_validate(
                cached_snap.payload["response"]
            )
            payload_resp.cached_from_fingerprint = True
            payload_resp.trend = self._load_trend(include_synthetic=include_synthetic)
            return payload_resp

        now = datetime.now(UTC)
        summary_metrics: dict[str, str | None] = {}
        for bm in out.overall_buckets:
            for m in bm.metrics:
                summary_metrics[f"{bm.scoring_type}:{m.metric}"] = (
                    f"{m.value:.6f}" if m.value is not None else None
                )
                self.db.add(
                    ReviewAgreementResult(
                        scope="STUDY",
                        assignment_id=None,
                        criterion_id=None,
                        scoring_type=bm.scoring_type,
                        condition=None,
                        metric=m.metric,
                        value=_dec6(m.value),
                        ci_low=_dec6(m.ci_low),
                        ci_high=_dec6(m.ci_high),
                        n_items=m.n_items,
                        n_raters=m.n_raters,
                        method=m.method,
                        warnings=list(m.warnings),
                        payload={},
                        engine_version=out.engine_version,
                        input_fingerprint=out.input_fingerprint,
                        is_synthetic=include_synthetic,
                        computed_at=now,
                    )
                )

        for cond, cond_buckets in out.condition_buckets.items():
            for bm in cond_buckets:
                for m in bm.metrics:
                    self.db.add(
                        ReviewAgreementResult(
                            scope="STUDY",
                            assignment_id=None,
                            criterion_id=None,
                            scoring_type=bm.scoring_type,
                            condition=cond,
                            metric=m.metric,
                            value=_dec6(m.value),
                            ci_low=_dec6(m.ci_low),
                            ci_high=_dec6(m.ci_high),
                            n_items=m.n_items,
                            n_raters=m.n_raters,
                            method=m.method,
                            warnings=list(m.warnings),
                            payload={},
                            engine_version=out.engine_version,
                            input_fingerprint=out.input_fingerprint,
                            is_synthetic=include_synthetic,
                            computed_at=now,
                        )
                    )

        for disc in out.most_disputed_criteria:
            self.db.add(
                ReviewAgreementResult(
                    scope="CRITERION",
                    assignment_id=None,
                    criterion_id=disc.criterion_id,
                    scoring_type=disc.scoring_type,
                    condition=None,
                    metric="disagreement_rate",
                    value=Decimal(f"{disc.disagreement_rate:.6f}"),
                    ci_low=None,
                    ci_high=None,
                    n_items=disc.n_items,
                    n_raters=2,
                    method="criterion_disagreement",
                    warnings=[],
                    payload={},
                    engine_version=out.engine_version,
                    input_fingerprint=out.input_fingerprint,
                    is_synthetic=include_synthetic,
                    computed_at=now,
                )
            )

        resp_obj = self._build_analytics_response(
            out,
            include_synthetic=include_synthetic,
            consent_exclusion_dates=excl_dates,
            cached=False,
            trend=[],
        )
        self.db.add(
            ReviewAgreementResult(
                scope="STUDY",
                assignment_id=None,
                criterion_id=None,
                scoring_type=None,
                condition=None,
                metric="study_snapshot",
                value=None,
                ci_low=None,
                ci_high=None,
                n_items=out.total_valid_items,
                n_raters=2,
                method=f"cluster_bootstrap(n={out.bootstrap_resamples_completed})",
                warnings=list(out.warnings),
                payload={
                    "summary_metrics": summary_metrics,
                    "response": resp_obj.model_dump(mode="json"),
                },
                engine_version=out.engine_version,
                input_fingerprint=out.input_fingerprint,
                is_synthetic=include_synthetic,
                computed_at=now,
            )
        )

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALITY_CONSISTENCY_ANALYZED",
            entity="review_agreement_result",
            entity_id=out.input_fingerprint[:32],
            new={
                "total_assessments": out.total_assessments,
                "total_valid_items": out.total_valid_items,
                "include_synthetic": include_synthetic,
                "excluded_by_consent_count": excl_count,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        resp_obj.trend = self._load_trend(include_synthetic=include_synthetic)
        return resp_obj

    def get_admin_analytics(
        self,
        *,
        condition: str | None = None,
        trade: str | None = None,
        qualification_code: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        criterion_code: str | None = None,
        include_synthetic: bool = False,
    ) -> QualityAnalyticsResponse:
        is_unfiltered = not any(
            [condition, trade, qualification_code, date_from, date_to, criterion_code]
        )
        obs, excl_count, excl_dates = self._build_observations(
            include_synthetic=include_synthetic,
            condition_filter=condition,
            trade_filter=trade,
            qualification_code=qualification_code,
            date_from=date_from,
            date_to=date_to,
            criterion_code=criterion_code,
        )
        from app.modules.governance.ai_logging import track_ai_call

        cfg = self._config_from_settings()
        with track_ai_call("assessor_consistency", db=self.db):
            out = analyze_consistency(
                obs,
                config=cfg,
                excluded_by_consent_count=excl_count,
                consent_exclusion_dates=excl_dates,
            )
        if is_unfiltered:
            cached = self.db.scalar(
                select(ReviewAgreementResult)
                .where(
                    ReviewAgreementResult.scope == "STUDY",
                    ReviewAgreementResult.metric == "study_snapshot",
                    ReviewAgreementResult.input_fingerprint == out.input_fingerprint,
                    ReviewAgreementResult.is_synthetic.is_(include_synthetic),
                )
                .order_by(ReviewAgreementResult.id.desc())
                .limit(1)
            )
            if cached is not None:
                resp = QualityAnalyticsResponse.model_validate(cached.payload["response"])
                resp.cached_from_fingerprint = True
                resp.trend = self._load_trend(include_synthetic=include_synthetic)
                return resp

        trend = self._load_trend(include_synthetic=include_synthetic)
        return self._build_analytics_response(
            out,
            include_synthetic=include_synthetic,
            consent_exclusion_dates=excl_dates,
            cached=False,
            trend=trend,
        )

    def get_personal_quality(self, ctx: RequestContext) -> AssessorPersonalQualityResponse:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only assessors can view their own personal consistency view.")

        obs, _, _ = self._build_observations(
            include_synthetic=False,
            participant_user_id=ctx.user.id,
        )
        min_req = settings.QUALITY_MIN_ASSESSOR_ITEMS
        if len(obs) < min_req:
            return AssessorPersonalQualityResponse(
                visible=False,
                items_count=len(obs),
                min_required=min_req,
                notice=(
                    f"At least {min_req} jointly rated items are required before summary "
                    f"metrics are shown ({len(obs)} recorded). {_RUBRIC_CLARITY_NOTICE}"
                ),
                buckets=[],
            )

        out = analyze_consistency(obs, config=self._config_from_settings())
        return AssessorPersonalQualityResponse(
            visible=True,
            items_count=out.total_valid_items,
            min_required=min_req,
            notice=_RUBRIC_CLARITY_NOTICE,
            buckets=self._convert_buckets(out.overall_buckets),
        )

    def export_pseudonymous_csv(
        self,
        ctx: RequestContext,
        *,
        include_synthetic: bool = False,
    ) -> str:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins can export consistency study data.")

        stmt = (
            select(ReviewerAssignment)
            .where(
                ReviewerAssignment.role == "SECOND",
                ReviewerAssignment.status == "SUBMITTED",
            )
            .options(
                selectinload(ReviewerAssignment.assignment).selectinload(
                    AssessmentAssignment.qualification
                ),
                selectinload(ReviewerAssignment.reviews).selectinload(AssessorReview.criterion),
            )
            .order_by(ReviewerAssignment.id.asc())
        )
        if not include_synthetic:
            stmt = stmt.where(ReviewerAssignment.is_synthetic.is_(False))
        ra_rows = self.db.scalars(stmt).all()

        assn_ids = list({r.assignment_id for r in ra_rows})
        orig_map: dict[tuple[int, int], AssessmentResult] = {}
        if assn_ids:
            for ar in self.db.scalars(
                select(AssessmentResult).where(AssessmentResult.assignment_id.in_(assn_ids))
            ).all():
                orig_map[(ar.assignment_id, ar.criterion_id)] = ar

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "study_code",
                "original_assessor_code",
                "reviewer_code",
                "condition",
                "qualification_code",
                "criterion_code",
                "scoring_type",
                "original_score",
                "original_outcome",
                "reviewer_score",
                "reviewer_outcome",
                "is_synthetic",
            ]
        )

        row_count = 0
        for ra in ra_rows:
            orig_code = _pseudo_rater_code(
                ra.original_assessor_user_id, is_synthetic=ra.is_synthetic
            )
            rev_code = _pseudo_rater_code(ra.reviewer_id, is_synthetic=ra.is_synthetic)
            qual_code = ra.assignment.qualification.code
            for rv in sorted(ra.reviews, key=lambda x: x.criterion_id):
                orig = orig_map.get((ra.assignment_id, rv.criterion_id))
                crit = rv.criterion
                writer.writerow(
                    [
                        _csv_safe(ra.study_code),
                        _csv_safe(orig_code),
                        _csv_safe(rev_code),
                        _csv_safe(ra.condition),
                        _csv_safe(qual_code),
                        _csv_safe(crit.criterion_code),
                        _csv_safe(crit.scoring_type),
                        "" if (orig is None or orig.score is None) else str(orig.score),
                        _csv_safe(orig.outcome if orig else ""),
                        "" if rv.score is None else str(rv.score),
                        _csv_safe(rv.outcome or ""),
                        "true" if ra.is_synthetic else "false",
                    ]
                )
                row_count += 1

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALITY_CSV_EXPORTED",
            entity="review_agreement_result",
            entity_id="export",
            new={"row_count": row_count, "include_synthetic": include_synthetic},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        return buf.getvalue()
