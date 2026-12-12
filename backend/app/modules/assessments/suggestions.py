"""Read-only rule-based assessor suggestions for admin assignment (P26 Part 5 / X-12)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.modules.assessments.models import AssessmentAssignment
from app.modules.assessments.repository import AssessmentRepository
from app.modules.assessments.schemas import (
    AssessorSuggestionItem,
    AssessorSuggestionsResponse,
    ExcludedAssessorItem,
)
from app.modules.assessments.service import _to_utc, _trade_matches_qualification
from app.modules.assessments.state_machine import TERMINAL_ASSESSMENT_STATUSES
from app.modules.assessors.repository import AssessorRepository

SUGGESTIONS_ADVISORY_NOTICE = (
    "Advisory rule-based suggestions using eligibility, open assignment workload, optional "
    "coarse region match, and verified credential validity. Never auto-assigns, never blocks "
    "your manual choice, and never uses assessor performance, ratings, or consistency data."
)


def _location_tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return {tok for tok in re.findall(r"[a-z0-9]{3,}", text.lower())}


def _coarse_location_matches(assessor_region: str | None, worker_location: str | None) -> bool:
    """Coarse district/city text comparison; never exposes or reads street/contact PII."""
    if not assessor_region or not worker_location:
        return False
    a_clean = assessor_region.strip().lower()
    w_clean = worker_location.strip().lower()
    if not a_clean or not w_clean:
        return False
    if a_clean == w_clean or a_clean in w_clean or w_clean in a_clean:
        return True
    a_tokens = _location_tokens(a_clean)
    w_tokens = _location_tokens(w_clean)
    return bool(a_tokens and w_tokens and (a_tokens & w_tokens))


class AssessorSuggestionService:
    """Computes read-only rule-based assessor suggestions without mutating state."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = AssessmentRepository(db)
        self.assessor_repo = AssessorRepository(db)

    def _open_workload_by_assessor(self) -> dict[int, int]:
        rows = self.db.execute(
            select(AssessmentAssignment.assessor_id, func.count(AssessmentAssignment.id))
            .where(
                AssessmentAssignment.assessor_id.is_not(None),
                AssessmentAssignment.status.notin_(tuple(TERMINAL_ASSESSMENT_STATUSES)),
            )
            .group_by(AssessmentAssignment.assessor_id)
        ).all()
        return {
            int(assessor_id): int(cnt)
            for assessor_id, cnt in rows
            if assessor_id is not None
        }

    def suggest_for_assignment(
        self,
        assignment_id: int,
        *,
        candidate_scheduled_at: datetime | None = None,
        candidate_duration_minutes: int | None = None,
    ) -> AssessorSuggestionsResponse:
        assignment = self.repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found")

        resolved_start = (
            _to_utc(candidate_scheduled_at)
            if candidate_scheduled_at is not None
            else (_to_utc(assignment.scheduled_at) if assignment.scheduled_at is not None else None)
        )
        resolved_duration = candidate_duration_minutes or assignment.duration_minutes
        resolved_end = (
            resolved_start + timedelta(minutes=resolved_duration)
            if resolved_start is not None
            else None
        )

        now = datetime.now(UTC)
        check_start = resolved_start or now
        check_end = resolved_end or now

        assessors = self.assessor_repo.list_assessors()
        workload_map = self._open_workload_by_assessor()
        worker_coarse_location = (
            assignment.worker.location.strip()
            if assignment.worker and assignment.worker.location
            else None
        )

        eligible_scored: list[tuple[tuple[int, int, float, int], AssessorSuggestionItem]] = []
        excluded: list[ExcludedAssessorItem] = []

        for assessor in assessors:
            exclusion_reasons: list[str] = []

            if not assessor.active or assessor.user is None or assessor.user.status != "ACTIVE":
                exclusion_reasons.append("Assessor account or profile is inactive.")

            if assessor.user_id == assignment.worker.user_id:
                exclusion_reasons.append("Assessor cannot be the candidate worker.")

            matching_creds = [
                c
                for c in assessor.credentials
                if c.status == "VERIFIED"
                and _to_utc(c.valid_from) <= check_start
                and _to_utc(c.valid_until) >= check_end
            ]
            if not matching_creds:
                exclusion_reasons.append(
                    "Lacks a verified, non-expired credential covering the assessment window."
                )

            trade_ok = _trade_matches_qualification(
                list(assessor.trade_specialisations or []),
                sector=assignment.qualification.sector,
                title=assignment.qualification.title,
            )
            if not trade_ok:
                exclusion_reasons.append(
                    "Trade specialisations do not match the qualification sector or title."
                )

            if resolved_start is not None and resolved_end is not None:
                has_window = any(
                    _to_utc(slot.start_at) <= resolved_start
                    and _to_utc(slot.end_at) >= resolved_end
                    for slot in assessor.availability_slots
                )
                if not has_window:
                    exclusion_reasons.append(
                        "No availability window covers the scheduled assessment slot."
                    )
                else:
                    overlap = self.repo.find_overlapping_for_assessor(
                        assessor.id,
                        exclude_assignment_id=assignment.id,
                        slot_start=resolved_start,
                        slot_end=resolved_end,
                    )
                    if overlap is not None:
                        exclusion_reasons.append(
                            f"Overlapping open/scheduled assignment (#{overlap.id}) in this window."
                        )

            assessor_name = assessor.user.name if assessor.user else f"Assessor #{assessor.id}"
            if exclusion_reasons:
                excluded.append(
                    ExcludedAssessorItem(
                        assessor_id=assessor.id,
                        assessor_name=assessor_name,
                        reasons=exclusion_reasons,
                    )
                )
                continue

            best_cred = max(matching_creds, key=lambda c: _to_utc(c.valid_until))
            cred_expiry_str = _to_utc(best_cred.valid_until).date().isoformat()
            cred_summary = (
                f"{best_cred.name} ({best_cred.credential_type}, valid until {cred_expiry_str})"
            )
            open_count = workload_map.get(assessor.id, 0)
            loc_match = _coarse_location_matches(assessor.region, worker_coarse_location)

            reasons = [
                (
                    f"Verified credential match for {assignment.qualification.sector} "
                    f"(valid until {cred_expiry_str})"
                ),
                f"Open workload: {open_count} active assignment(s)",
                (
                    f"Coarse region match ({assessor.region})"
                    if loc_match and assessor.region
                    else "Coarse region optional (no district overlap or unset)"
                ),
                (
                    "Availability window verified and conflict-free for scheduled slot"
                    if resolved_start is not None
                    else "Not yet scheduled (availability checked once time window is selected)"
                ),
            ]

            sort_key = (
                0 if loc_match else 1,
                open_count,
                -_to_utc(best_cred.valid_until).timestamp(),
                assessor.id,
            )
            eligible_scored.append(
                (
                    sort_key,
                    AssessorSuggestionItem(
                        assessor_id=assessor.id,
                        assessor_name=assessor_name,
                        trade_specialisations=list(assessor.trade_specialisations or []),
                        region=assessor.region,
                        location_match=loc_match,
                        open_assignments_count=open_count,
                        credential_summary=cred_summary,
                        reasons=reasons,
                    ),
                )
            )

        eligible_scored.sort(key=lambda pair: pair[0])
        return AssessorSuggestionsResponse(
            assignment_id=assignment.id,
            qualification_code=assignment.qualification.code,
            qualification_title=assignment.qualification.title,
            scheduled_at=resolved_start,
            duration_minutes=resolved_duration,
            coarse_worker_location=worker_coarse_location,
            advisory_notice=SUGGESTIONS_ADVISORY_NOTICE,
            eligible=[item for _, item in eligible_scored],
            excluded=excluded,
        )
