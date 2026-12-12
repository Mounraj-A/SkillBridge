"""
Pure, deterministic, rule-based skill-gap detection engine (P18).

Guarantees:
- Pure function over plain dataclasses: zero DB access, zero network calls, zero ML models.
- Never reads or imports P17 advisory `scoring_flags`.
- Golden Rule 4: gaps/demonstrations are calculated ONLY from verified assessment
  results and at least one VERIFIED evidence item (`is_verified_evidence_status`).
- Golden Rule 5: evaluates strictly against the pinned qualification rubric levels
  and `required_level`; never falls back to `max_score` and uses no outcome-name heuristics.
- Rule X-24: safety-critical (and mandatory) items that are not DEMONSTRATED set
  `critical=True` with `critical_reason`.
- Rule 7 / non-certification: produces per-status counts and critical items only;
  never outputs a pass/fail decision, certificate, percentage, or training recommendations.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from app.modules.evidence.state_machine import (
    is_usable_evidence_status,
    is_verified_evidence_status,
)

GAP_ENGINE_VERSION = "skill-gap-rules-v1.0"
NON_CERTIFYING_DISCLAIMER = "This is not a certificate and not a pass/fail decision."

STATUS_DEMONSTRATED = "DEMONSTRATED"
STATUS_PARTIALLY_DEMONSTRATED = "PARTIALLY_DEMONSTRATED"
STATUS_GAP_IDENTIFIED = "GAP_IDENTIFIED"
STATUS_PENDING_VERIFICATION = "PENDING_VERIFICATION"

ALL_GAP_STATUSES: tuple[str, ...] = (
    STATUS_DEMONSTRATED,
    STATUS_PARTIALLY_DEMONSTRATED,
    STATUS_GAP_IDENTIFIED,
    STATUS_PENDING_VERIFICATION,
)

WORKER_STATUS_LABELS: dict[str, str] = {
    STATUS_DEMONSTRATED: "Shown",
    STATUS_PARTIALLY_DEMONSTRATED: "Partly shown",
    STATUS_GAP_IDENTIFIED: "Not yet shown",
    STATUS_PENDING_VERIFICATION: "Awaiting evidence or review",
}

# Fixed number-free worker explanations mapped at response time from worker_reason_code.
WORKER_REASON_TEXT: dict[str, str] = {
    "DEMONSTRATED_MEETS_STANDARD": (
        "Verified practical work and evidence met the standard for this skill."
    ),
    "PARTIAL_BELOW_STANDARD": (
        "Verified practical work showed part of this skill, with further practice "
        "needed to reach the full standard."
    ),
    "GAP_BELOW_STANDARD": (
        "Verified practical work showed that this skill is not yet demonstrated and "
        "needs further development."
    ),
    "PENDING_NOT_SCORED": "This skill item has not been scored yet and is awaiting review.",
    "PENDING_NOT_ASSESSED": (
        "This optional skill item was marked as not assessed during the practical session."
    ),
    "PENDING_NO_EVIDENCE": "No supporting evidence has been recorded for this skill item yet.",
    "PENDING_EVIDENCE_REVIEW": "Supporting evidence for this skill item is awaiting verification.",
    "PENDING_EVIDENCE_NEEDS_MORE": (
        "Additional supporting evidence or verification was requested for this skill item."
    ),
    "PENDING_EVIDENCE_REJECTED_OR_FAILED": (
        "Previous supporting evidence was not accepted or could not be processed, "
        "so verified evidence is still needed."
    ),
    "PENDING_RUBRIC_DATA_ISSUE": (
        "This skill item is awaiting review while standard reference details are checked."
    ),
}


def get_worker_status_label(status: str) -> str:
    """Return neutral worker-facing label for a skill-gap status."""
    return WORKER_STATUS_LABELS.get(status, "Awaiting evidence or review")


def get_worker_reason_text(reason_code: str) -> str:
    """Map stored worker_reason_code to fixed number-free wording for worker responses."""
    return WORKER_REASON_TEXT.get(
        reason_code,
        "This skill item is awaiting review and verification.",
    )


@dataclass(frozen=True)
class GapRubricLevelInput:
    """Pinned rubric level anchor for a criterion."""

    level_id: int
    label: str
    score_value: Decimal | None
    outcome_value: str | None
    sort_order: int = 0


@dataclass(frozen=True)
class GapCriterionInput:
    """Pinned performance criterion and its NOS metadata."""

    criterion_id: int
    criterion_code: str
    description: str
    nos_id: int
    nos_code: str
    nos_title: str
    scoring_type: str
    max_score: Decimal | None
    required_level: Decimal | None
    mandatory: bool
    safety_critical: bool
    allowed_outcomes: tuple[str, ...] = ()
    rubric_levels: tuple[GapRubricLevelInput, ...] = ()
    sort_order: int = 0


@dataclass(frozen=True)
class GapResultInput:
    """Recorded assessor score/outcome for one criterion."""

    criterion_id: int
    score: Decimal | None
    outcome: str | None
    observation: str | None
    needs_more_evidence: bool = False


@dataclass(frozen=True)
class GapEvidenceSummaryInput:
    """Summary of evidence items attached to a criterion (via P16 status helpers)."""

    total_count: int = 0
    usable_count: int = 0
    verified_count: int = 0
    pending_verification_count: int = 0
    rejected_count: int = 0
    additional_evidence_required_count: int = 0
    failed_count: int = 0
    superseded_count: int = 0
    verified_evidence_ids: tuple[int, ...] = ()
    all_evidence_pairs: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class GapAnalysisInput:
    """Complete immutable input snapshot for a skill-gap analysis run."""

    qualification_version_id: int
    qualification_version: str | int
    qualification_code: str
    qualification_title: str
    criteria: tuple[GapCriterionInput, ...]
    results_by_criterion: dict[int, GapResultInput]
    evidence_by_criterion: dict[int, GapEvidenceSummaryInput]


@dataclass(frozen=True)
class GapCriterionEvaluation:
    """Deterministic per-criterion skill-gap output."""

    criterion_id: int
    criterion_code: str
    criterion_description: str
    nos_id: int
    nos_code: str
    nos_title: str
    status: str
    is_mandatory: bool
    is_safety_critical: bool
    critical: bool
    critical_reason: str | None
    data_quality_warning: str | None
    required_level: Decimal | None
    assessed_score: Decimal | None
    assessed_outcome: str | None
    rubric_level_label: str | None
    verified_evidence_ids: tuple[int, ...]
    needs_more_evidence_ignored: bool
    worker_reason_code: str
    explanation: str
    sort_order: int = 0


@dataclass(frozen=True)
class GapCriticalItem:
    """Summary descriptor for a mandatory or safety-critical non-demonstrated item."""

    criterion_id: int
    criterion_code: str
    nos_code: str
    status: str
    is_mandatory: bool
    is_safety_critical: bool
    critical_reason: str


@dataclass(frozen=True)
class GapNosSummary:
    """NOS-level counts per competency status."""

    nos_id: int
    nos_code: str
    nos_title: str
    total_criteria: int
    demonstrated_count: int
    partially_demonstrated_count: int
    gap_identified_count: int
    pending_verification_count: int


@dataclass(frozen=True)
class GapAnalysisOutput:
    """Full deterministic rule-based skill-gap run result."""

    engine_version: str
    input_fingerprint: str
    total_criteria: int
    demonstrated_count: int
    partially_demonstrated_count: int
    gap_identified_count: int
    pending_verification_count: int
    data_quality_warning_count: int
    critical_items: tuple[GapCriticalItem, ...]
    nos_summaries: tuple[GapNosSummary, ...]
    results: tuple[GapCriterionEvaluation, ...]
    disclaimer: str = NON_CERTIFYING_DISCLAIMER


def summarize_evidence_statuses(
    items: Sequence[tuple[int, str]],
) -> GapEvidenceSummaryInput:
    """Build a GapEvidenceSummaryInput from (evidence_id, status) pairs using P16 helpers."""
    sorted_pairs = tuple(sorted((int(eid), str(st)) for eid, st in items))
    total = len(sorted_pairs)
    usable = 0
    verified_ids: list[int] = []
    pending_ver = 0
    rejected = 0
    additional_req = 0
    failed = 0
    superseded = 0

    for eid, st in sorted_pairs:
        if is_usable_evidence_status(st):
            usable += 1
        if is_verified_evidence_status(st):
            verified_ids.append(eid)
        if st == "PENDING_VERIFICATION":
            pending_ver += 1
        elif st == "REJECTED":
            rejected += 1
        elif st == "ADDITIONAL_EVIDENCE_REQUIRED":
            additional_req += 1
        elif st in {"UPLOAD_FAILED", "PROCESSING_FAILED"}:
            failed += 1
        elif st == "SUPERSEDED":
            superseded += 1

    return GapEvidenceSummaryInput(
        total_count=total,
        usable_count=usable,
        verified_count=len(verified_ids),
        pending_verification_count=pending_ver,
        rejected_count=rejected,
        additional_evidence_required_count=additional_req,
        failed_count=failed,
        superseded_count=superseded,
        verified_evidence_ids=tuple(verified_ids),
        all_evidence_pairs=sorted_pairs,
    )


def _dec_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{Decimal(str(value)):.2f}"


def compute_gap_input_fingerprint(payload: GapAnalysisInput) -> str:
    """
    Hash only qualification/rubric version, recorded results, evidence (id, status)
    pairs, and engine version. Never includes timestamps or scoring_flags.
    """
    criteria_block = []
    for c in sorted(payload.criteria, key=lambda x: x.criterion_id):
        criteria_block.append(
            {
                "criterion_id": c.criterion_id,
                "criterion_code": c.criterion_code,
                "scoring_type": c.scoring_type,
                "max_score": _dec_str(c.max_score),
                "required_level": _dec_str(c.required_level),
                "mandatory": c.mandatory,
                "safety_critical": c.safety_critical,
                "allowed_outcomes": list(c.allowed_outcomes),
                "rubric_levels": [
                    {
                        "level_id": lvl.level_id,
                        "label": lvl.label,
                        "score_value": _dec_str(lvl.score_value),
                        "outcome_value": lvl.outcome_value,
                        "sort_order": lvl.sort_order,
                    }
                    for lvl in sorted(c.rubric_levels, key=lambda x: (x.sort_order, x.level_id))
                ],
            }
        )

    results_block = []
    for cid in sorted(payload.results_by_criterion):
        r = payload.results_by_criterion[cid]
        is_na = r.outcome is not None and r.outcome.strip() == "NOT_ASSESSED"
        results_block.append(
            {
                "criterion_id": r.criterion_id,
                "score": _dec_str(r.score),
                "outcome": r.outcome.strip() if r.outcome is not None else None,
                "needs_more_evidence": r.needs_more_evidence,
                # Only NOT_ASSESSED observation changes PENDING reason text.
                "na_reason": r.observation.strip() if is_na and r.observation else None,
            }
        )

    evidence_block = []
    for cid in sorted(payload.evidence_by_criterion):
        ev = payload.evidence_by_criterion[cid]
        evidence_block.append(
            {
                "criterion_id": cid,
                "pairs": [[eid, st] for eid, st in sorted(ev.all_evidence_pairs)],
            }
        )

    canonical = {
        "engine_version": GAP_ENGINE_VERSION,
        "qualification_version_id": payload.qualification_version_id,
        "qualification_version": str(payload.qualification_version),
        "criteria": criteria_block,
        "results": results_block,
        "evidence": evidence_block,
    }
    raw = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _criticality_for(
    criterion: GapCriterionInput, status: str
) -> tuple[bool, str | None]:
    if status == STATUS_DEMONSTRATED:
        return False, None
    if criterion.safety_critical:
        if status == STATUS_PENDING_VERIFICATION:
            return (
                True,
                f"Safety-critical item {criterion.criterion_code} is awaiting verification "
                "(Rule X-24).",
            )
        return (
            True,
            f"Safety-critical item {criterion.criterion_code} was not demonstrated "
            f"({status}); under RPL safety rules this blocks competency regardless of "
            "other scores (Rule X-24).",
        )
    if criterion.mandatory:
        if status == STATUS_PENDING_VERIFICATION:
            return (
                True,
                f"Mandatory item {criterion.criterion_code} is awaiting verification.",
            )
        return (
            True,
            f"Mandatory item {criterion.criterion_code} was not demonstrated ({status}).",
        )
    return False, None


def _evaluate_criterion(
    criterion: GapCriterionInput,
    result: GapResultInput | None,
    ev: GapEvidenceSummaryInput,
) -> GapCriterionEvaluation:
    verified_ids = ev.verified_evidence_ids
    ev_suffix = f"Verified evidence IDs: {list(verified_ids)}." if verified_ids else ""

    def _finish(
        *,
        status: str,
        worker_reason_code: str,
        explanation: str,
        data_quality_warning: str | None = None,
        rubric_level_label: str | None = None,
        needs_more_ignored: bool = False,
    ) -> GapCriterionEvaluation:
        crit_flag, crit_reason = _criticality_for(criterion, status)
        return GapCriterionEvaluation(
            criterion_id=criterion.criterion_id,
            criterion_code=criterion.criterion_code,
            criterion_description=criterion.description,
            nos_id=criterion.nos_id,
            nos_code=criterion.nos_code,
            nos_title=criterion.nos_title,
            status=status,
            is_mandatory=criterion.mandatory,
            is_safety_critical=criterion.safety_critical,
            critical=crit_flag,
            critical_reason=crit_reason,
            data_quality_warning=data_quality_warning,
            required_level=criterion.required_level,
            assessed_score=result.score if result else None,
            assessed_outcome=result.outcome if result else None,
            rubric_level_label=rubric_level_label,
            verified_evidence_ids=verified_ids,
            needs_more_evidence_ignored=needs_more_ignored,
            worker_reason_code=worker_reason_code,
            explanation=explanation,
            sort_order=criterion.sort_order,
        )

    # 1. Missing or empty result row -> PENDING_VERIFICATION
    empty_outcome = result is None or result.outcome is None or not result.outcome.strip()
    if result is None or (result.score is None and empty_outcome):
        return _finish(
            status=STATUS_PENDING_VERIFICATION,
            worker_reason_code="PENDING_NOT_SCORED",
            explanation=(
                f"Criterion {criterion.criterion_code} has no recorded assessment score or outcome "
                "yet and cannot be evaluated for gaps."
            ),
        )

    clean_outcome = result.outcome.strip() if result.outcome is not None else None

    # 2. Explicit NOT_ASSESSED -> always PENDING_VERIFICATION (Golden Rule 4 / P12 contract)
    if clean_outcome == "NOT_ASSESSED":
        reason_detail = (
            f" Assessor reason: {result.observation.strip()}."
            if result.observation and result.observation.strip()
            else ""
        )
        return _finish(
            status=STATUS_PENDING_VERIFICATION,
            worker_reason_code="PENDING_NOT_ASSESSED",
            explanation=(
                f"Criterion {criterion.criterion_code} was marked NOT_ASSESSED and is kept "
                f"pending verification (never counted as a gap or pass).{reason_detail}"
            ),
        )

    # 3. Evidence verification gate (Golden Rule 4): at least one VERIFIED evidence item required.
    if ev.verified_count == 0:
        if result.needs_more_evidence:
            return _finish(
                status=STATUS_PENDING_VERIFICATION,
                worker_reason_code="PENDING_EVIDENCE_NEEDS_MORE",
                explanation=(
                    f"Criterion {criterion.criterion_code} is awaiting verification: assessor "
                    "flagged needs_more_evidence and 0 VERIFIED evidence items exist "
                    f"(pending verification: {ev.pending_verification_count}, "
                    f"rejected: {ev.rejected_count}, "
                    f"additional requested: {ev.additional_evidence_required_count})."
                ),
            )
        if ev.pending_verification_count > 0 or ev.usable_count > 0:
            return _finish(
                status=STATUS_PENDING_VERIFICATION,
                worker_reason_code="PENDING_EVIDENCE_REVIEW",
                explanation=(
                    f"Criterion {criterion.criterion_code} has {ev.pending_verification_count} "
                    "evidence item(s) pending verification and 0 VERIFIED items; recorded result "
                    "cannot be finalized until evidence is verified."
                ),
            )
        if (
            ev.rejected_count > 0
            or ev.additional_evidence_required_count > 0
            or ev.failed_count > 0
        ):
            return _finish(
                status=STATUS_PENDING_VERIFICATION,
                worker_reason_code="PENDING_EVIDENCE_REJECTED_OR_FAILED",
                explanation=(
                    f"Criterion {criterion.criterion_code} has 0 VERIFIED evidence items "
                    f"(rejected: {ev.rejected_count}, additional evidence required: "
                    f"{ev.additional_evidence_required_count}, failed: {ev.failed_count})."
                ),
            )
        return _finish(
            status=STATUS_PENDING_VERIFICATION,
            worker_reason_code="PENDING_NO_EVIDENCE",
            explanation=(
                f"Criterion {criterion.criterion_code} has 0 VERIFIED evidence items "
                "(no evidence attached yet)."
            ),
        )

    # At least one VERIFIED evidence item exists: needs_more_evidence is ignored (Rule 5).
    ignored_flag = bool(result.needs_more_evidence)
    ignored_note = (
        " Note: assessor 'needs_more_evidence' flag was ignored because verified evidence exists."
        if ignored_flag
        else ""
    )

    # 4. Evaluate strictly by scoring_type against official rubric / required_level.
    st = criterion.scoring_type
    if st == "NUMERIC":
        # Rule 3: NEVER fall back to max_score when required_level is None.
        if criterion.required_level is None:
            warning = (
                f"Numeric criterion {criterion.criterion_code} is missing required_level in the "
                "qualification rubric; no fallback to max_score was applied."
            )
            return _finish(
                status=STATUS_PENDING_VERIFICATION,
                worker_reason_code="PENDING_RUBRIC_DATA_ISSUE",
                data_quality_warning=warning,
                needs_more_ignored=ignored_flag,
                explanation=f"{warning} {ev_suffix}{ignored_note}".strip(),
            )
        if result.score is None:
            warning = (
                f"Numeric criterion {criterion.criterion_code} is missing a numeric score value."
            )
            return _finish(
                status=STATUS_PENDING_VERIFICATION,
                worker_reason_code="PENDING_RUBRIC_DATA_ISSUE",
                data_quality_warning=warning,
                needs_more_ignored=ignored_flag,
                explanation=f"{warning} {ev_suffix}{ignored_note}".strip(),
            )

        score_val = Decimal(str(result.score))
        req_val = Decimal(str(criterion.required_level))
        matched_label = next(
            (
                lvl.label
                for lvl in criterion.rubric_levels
                if lvl.score_value is not None and Decimal(str(lvl.score_value)) == score_val
            ),
            None,
        )
        label_note = f" (rubric level '{matched_label}')" if matched_label else ""
        if score_val >= req_val:
            return _finish(
                status=STATUS_DEMONSTRATED,
                worker_reason_code="DEMONSTRATED_MEETS_STANDARD",
                rubric_level_label=matched_label,
                needs_more_ignored=ignored_flag,
                explanation=(
                    f"Criterion {criterion.criterion_code} scored "
                    f"{_dec_str(score_val)}{label_note}, "
                    f"meeting or exceeding required level {_dec_str(req_val)}. "
                    f"{ev_suffix}{ignored_note}"
                ).strip(),
            )
        if score_val > Decimal("0"):
            return _finish(
                status=STATUS_PARTIALLY_DEMONSTRATED,
                worker_reason_code="PARTIAL_BELOW_STANDARD",
                rubric_level_label=matched_label,
                needs_more_ignored=ignored_flag,
                explanation=(
                    f"Criterion {criterion.criterion_code} scored "
                    f"{_dec_str(score_val)}{label_note}, "
                    f"above 0 but below required level {_dec_str(req_val)}. "
                    f"{ev_suffix}{ignored_note}"
                ).strip(),
            )
        return _finish(
            status=STATUS_GAP_IDENTIFIED,
            worker_reason_code="GAP_BELOW_STANDARD",
            rubric_level_label=matched_label,
            needs_more_ignored=ignored_flag,
            explanation=(
                f"Criterion {criterion.criterion_code} scored {_dec_str(score_val)}{label_note}, "
                f"below required level {_dec_str(req_val)} (zero score). "
                f"{ev_suffix}{ignored_note}"
            ).strip(),
        )

    if st == "CATEGORICAL":
        # Rule 4: exact outcome_value match -> compare score_value to required_level.
        if criterion.required_level is None:
            warning = (
                f"Categorical criterion {criterion.criterion_code} is missing required_level in "
                "the qualification rubric."
            )
            return _finish(
                status=STATUS_PENDING_VERIFICATION,
                worker_reason_code="PENDING_RUBRIC_DATA_ISSUE",
                data_quality_warning=warning,
                needs_more_ignored=ignored_flag,
                explanation=f"{warning} {ev_suffix}{ignored_note}".strip(),
            )
        if not clean_outcome:
            warning = f"Categorical criterion {criterion.criterion_code} has an empty outcome."
            return _finish(
                status=STATUS_PENDING_VERIFICATION,
                worker_reason_code="PENDING_RUBRIC_DATA_ISSUE",
                data_quality_warning=warning,
                needs_more_ignored=ignored_flag,
                explanation=f"{warning} {ev_suffix}{ignored_note}".strip(),
            )

        matched_level = next(
            (
                lvl
                for lvl in criterion.rubric_levels
                if lvl.outcome_value is not None and lvl.outcome_value.strip() == clean_outcome
            ),
            None,
        )
        if matched_level is None:
            warning = (
                f"Categorical outcome '{clean_outcome}' for criterion {criterion.criterion_code} "
                "does not match any rubric level outcome_value."
            )
            return _finish(
                status=STATUS_PENDING_VERIFICATION,
                worker_reason_code="PENDING_RUBRIC_DATA_ISSUE",
                data_quality_warning=warning,
                needs_more_ignored=ignored_flag,
                explanation=f"{warning} {ev_suffix}{ignored_note}".strip(),
            )
        if matched_level.score_value is None:
            warning = (
                f"Matched rubric level '{matched_level.label}' for outcome '{clean_outcome}' "
                f"on criterion {criterion.criterion_code} is missing score_value."
            )
            return _finish(
                status=STATUS_PENDING_VERIFICATION,
                worker_reason_code="PENDING_RUBRIC_DATA_ISSUE",
                data_quality_warning=warning,
                rubric_level_label=matched_level.label,
                needs_more_ignored=ignored_flag,
                explanation=f"{warning} {ev_suffix}{ignored_note}".strip(),
            )

        lvl_score = Decimal(str(matched_level.score_value))
        req_val = Decimal(str(criterion.required_level))
        if lvl_score >= req_val:
            return _finish(
                status=STATUS_DEMONSTRATED,
                worker_reason_code="DEMONSTRATED_MEETS_STANDARD",
                rubric_level_label=matched_level.label,
                needs_more_ignored=ignored_flag,
                explanation=(
                    f"Criterion {criterion.criterion_code} outcome '{clean_outcome}' maps to "
                    f"rubric level '{matched_level.label}' (score {_dec_str(lvl_score)}), "
                    f"meeting required level {_dec_str(req_val)}. {ev_suffix}{ignored_note}"
                ).strip(),
            )
        if lvl_score > Decimal("0"):
            return _finish(
                status=STATUS_PARTIALLY_DEMONSTRATED,
                worker_reason_code="PARTIAL_BELOW_STANDARD",
                rubric_level_label=matched_level.label,
                needs_more_ignored=ignored_flag,
                explanation=(
                    f"Criterion {criterion.criterion_code} outcome '{clean_outcome}' maps to "
                    f"rubric level '{matched_level.label}' (score {_dec_str(lvl_score)}), "
                    f"above 0 but below required level {_dec_str(req_val)}. "
                    f"{ev_suffix}{ignored_note}"
                ).strip(),
            )
        return _finish(
            status=STATUS_GAP_IDENTIFIED,
            worker_reason_code="GAP_BELOW_STANDARD",
            rubric_level_label=matched_level.label,
            needs_more_ignored=ignored_flag,
            explanation=(
                f"Criterion {criterion.criterion_code} outcome '{clean_outcome}' maps to "
                f"rubric level '{matched_level.label}' (score {_dec_str(lvl_score)}), "
                f"below required level {_dec_str(req_val)} (zero score). "
                f"{ev_suffix}{ignored_note}"
            ).strip(),
        )

    if st == "PASS_FAIL":
        matched_label = next(
            (
                lvl.label
                for lvl in criterion.rubric_levels
                if lvl.outcome_value is not None
                and clean_outcome is not None
                and lvl.outcome_value.strip() == clean_outcome
            ),
            None,
        )
        if clean_outcome == "PASS":
            return _finish(
                status=STATUS_DEMONSTRATED,
                worker_reason_code="DEMONSTRATED_MEETS_STANDARD",
                rubric_level_label=matched_label,
                needs_more_ignored=ignored_flag,
                explanation=(
                    f"Criterion {criterion.criterion_code} recorded PASS against PASS_FAIL "
                    f"standard. {ev_suffix}{ignored_note}"
                ).strip(),
            )
        if clean_outcome == "FAIL":
            return _finish(
                status=STATUS_GAP_IDENTIFIED,
                worker_reason_code="GAP_BELOW_STANDARD",
                rubric_level_label=matched_label,
                needs_more_ignored=ignored_flag,
                explanation=(
                    f"Criterion {criterion.criterion_code} recorded FAIL against PASS_FAIL "
                    f"standard. {ev_suffix}{ignored_note}"
                ).strip(),
            )
        warning = (
            f"PASS_FAIL criterion {criterion.criterion_code} has unmapped outcome "
            f"'{clean_outcome}'."
        )
        return _finish(
            status=STATUS_PENDING_VERIFICATION,
            worker_reason_code="PENDING_RUBRIC_DATA_ISSUE",
            data_quality_warning=warning,
            rubric_level_label=matched_label,
            needs_more_ignored=ignored_flag,
            explanation=f"{warning} {ev_suffix}{ignored_note}".strip(),
        )

    warning = f"Criterion {criterion.criterion_code} has unsupported scoring_type '{st}'."
    return _finish(
        status=STATUS_PENDING_VERIFICATION,
        worker_reason_code="PENDING_RUBRIC_DATA_ISSUE",
        data_quality_warning=warning,
        needs_more_ignored=ignored_flag,
        explanation=f"{warning} {ev_suffix}{ignored_note}".strip(),
    )


def detect_skill_gaps(payload: GapAnalysisInput) -> GapAnalysisOutput:
    """
    Deterministically evaluate every criterion in a pinned qualification version
    and produce per-criterion evaluations, NOS counts, overall counts, and critical items.
    """
    ordered_criteria = sorted(
        payload.criteria,
        key=lambda c: (c.nos_id, c.sort_order, c.criterion_id),
    )

    empty_ev = GapEvidenceSummaryInput()
    evaluations: list[GapCriterionEvaluation] = []
    critical_items: list[GapCriticalItem] = []

    counts: dict[str, int] = {
        STATUS_DEMONSTRATED: 0,
        STATUS_PARTIALLY_DEMONSTRATED: 0,
        STATUS_GAP_IDENTIFIED: 0,
        STATUS_PENDING_VERIFICATION: 0,
    }
    warning_count = 0

    nos_meta: dict[int, tuple[str, str]] = {}
    nos_counts: dict[int, dict[str, int]] = defaultdict(
        lambda: {
            "total": 0,
            STATUS_DEMONSTRATED: 0,
            STATUS_PARTIALLY_DEMONSTRATED: 0,
            STATUS_GAP_IDENTIFIED: 0,
            STATUS_PENDING_VERIFICATION: 0,
        }
    )

    for criterion in ordered_criteria:
        res = payload.results_by_criterion.get(criterion.criterion_id)
        ev = payload.evidence_by_criterion.get(criterion.criterion_id, empty_ev)
        ev_result = _evaluate_criterion(criterion, res, ev)
        evaluations.append(ev_result)

        counts[ev_result.status] += 1
        if ev_result.data_quality_warning is not None:
            warning_count += 1
        if ev_result.critical and ev_result.critical_reason is not None:
            critical_items.append(
                GapCriticalItem(
                    criterion_id=ev_result.criterion_id,
                    criterion_code=ev_result.criterion_code,
                    nos_code=ev_result.nos_code,
                    status=ev_result.status,
                    is_mandatory=ev_result.is_mandatory,
                    is_safety_critical=ev_result.is_safety_critical,
                    critical_reason=ev_result.critical_reason,
                )
            )

        nos_meta[criterion.nos_id] = (criterion.nos_code, criterion.nos_title)
        nc = nos_counts[criterion.nos_id]
        nc["total"] += 1
        nc[ev_result.status] += 1

    nos_summaries = tuple(
        GapNosSummary(
            nos_id=nid,
            nos_code=nos_meta[nid][0],
            nos_title=nos_meta[nid][1],
            total_criteria=nos_counts[nid]["total"],
            demonstrated_count=nos_counts[nid][STATUS_DEMONSTRATED],
            partially_demonstrated_count=nos_counts[nid][STATUS_PARTIALLY_DEMONSTRATED],
            gap_identified_count=nos_counts[nid][STATUS_GAP_IDENTIFIED],
            pending_verification_count=nos_counts[nid][STATUS_PENDING_VERIFICATION],
        )
        for nid in nos_meta
    )

    fingerprint = compute_gap_input_fingerprint(payload)
    return GapAnalysisOutput(
        engine_version=GAP_ENGINE_VERSION,
        input_fingerprint=fingerprint,
        total_criteria=len(evaluations),
        demonstrated_count=counts[STATUS_DEMONSTRATED],
        partially_demonstrated_count=counts[STATUS_PARTIALLY_DEMONSTRATED],
        gap_identified_count=counts[STATUS_GAP_IDENTIFIED],
        pending_verification_count=counts[STATUS_PENDING_VERIFICATION],
        data_quality_warning_count=warning_count,
        critical_items=tuple(critical_items),
        nos_summaries=nos_summaries,
        results=tuple(evaluations),
        disclaimer=NON_CERTIFYING_DISCLAIMER,
    )
