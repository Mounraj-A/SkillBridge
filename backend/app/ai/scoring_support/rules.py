"""
Deterministic advisory scoring-support engine (P17).

Data & Privacy Boundaries:
- Automated checks (Group B) read ONLY data already visible to the assigned assessor on
  the assignment (`assessment_results`, `assessor_observations`, `evidence`,
  `performance_criteria`).
- Uses NO external ML model and makes ZERO network calls.
- Never mutates `assessment_results`, `assessor_observations`, `evidence`, or
  `assessment_assignments`; output flags are purely advisory and assessors decide outcomes.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.ai.scoring_support.lexicon import analyze_note_polarity, load_scoring_note_lexicon
from app.modules.evidence.state_machine import (
    is_usable_evidence_status,
    is_verified_evidence_status,
)

SCORING_SUPPORT_ENGINE_VERSION = "p17-rules-v1"

WORKFLOW_FLAG_TYPES = frozenset(
    {"UNSCORED_CRITERION", "MISSING_EVIDENCE", "UNVERIFIED_EVIDENCE"}
)
AUTOMATED_FLAG_TYPES = frozenset(
    {"LOW_SCORE", "BORDERLINE", "NOTE_SCORE_MISMATCH", "UNUSUAL_PATTERN"}
)
ALL_FLAG_TYPES = WORKFLOW_FLAG_TYPES | AUTOMATED_FLAG_TYPES

_NON_MEETING_OUTCOME_KEYWORDS = (
    "FAIL",
    "NEEDS_IMPROVEMENT",
    "BELOW_STANDARD",
    "NOT_MET",
    "UNSATISFACTORY",
    "INSUFFICIENT",
    "DEFICIENT",
    "NON_COMPLIANT",
    "INCOMPLETE",
)


@dataclass(frozen=True)
class RubricLevelSnapshot:
    label: str
    score_value: Decimal | None
    outcome_value: str | None
    description: str
    sort_order: int


@dataclass(frozen=True)
class CriterionSnapshot:
    criterion_id: int
    criterion_code: str
    nos_code: str
    description: str
    scoring_type: str
    max_score: Decimal | None
    required_level: Decimal | None
    mandatory: bool
    safety_critical: bool
    allowed_outcomes: tuple[str, ...]
    sort_order: int
    rubric_id: int | None
    rubric_title: str | None
    rubric_levels: tuple[RubricLevelSnapshot, ...]


@dataclass(frozen=True)
class ResultSnapshot:
    criterion_id: int
    score: Decimal | None
    outcome: str | None
    observation: str | None
    is_borderline: bool
    needs_more_evidence: bool
    client_id: str | None
    device_id: str | None
    created_at: datetime


@dataclass(frozen=True)
class ObservationSnapshot:
    criterion_id: int | None
    text: str


@dataclass(frozen=True)
class EvidenceSnapshot:
    evidence_id: int
    criterion_id: int
    status: str


@dataclass(frozen=True)
class AssignmentAnalysisSnapshot:
    """Plain immutable data snapshot fetched inside a read-only SQL transaction."""

    assignment_id: int
    assignment_status: str
    qualification_version_id: int
    worker_user_id: int
    ai_consent_granted: bool
    criteria: tuple[CriterionSnapshot, ...]
    results_by_criterion: dict[int, ResultSnapshot]
    observations_by_criterion: dict[int, tuple[ObservationSnapshot, ...]]
    evidence_by_criterion: dict[int, tuple[EvidenceSnapshot, ...]]


@dataclass(frozen=True)
class CandidateScoringFlag:
    criterion_id: int | None
    flag_type: str
    group: str  # "WORKFLOW" | "AUTOMATED"
    severity: str  # "HIGH" | "MEDIUM" | "LOW"
    explanation: str
    evidence_ids: tuple[int, ...]
    confidence: float | None
    input_fingerprint: str
    engine_version: str


@dataclass(frozen=True)
class ScoringAnalysisResult:
    engine_version: str
    automated_status: str  # "COMPLETED" | "CONSENT_REQUIRED"
    workflow_flags: tuple[CandidateScoringFlag, ...]
    automated_flags: tuple[CandidateScoringFlag, ...]


def _hash_fingerprint(payload: dict[str, object]) -> str:
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _dec_str(val: Decimal | None) -> str | None:
    if val is None:
        return None
    return f"{val:.2f}"


def _outcome_fails_rubric(criterion: CriterionSnapshot, outcome: str) -> bool:
    """Return True if a CATEGORICAL/PASS_FAIL outcome does not meet rubric requirements."""
    norm = outcome.strip().upper()
    if not norm or norm == "NOT_ASSESSED":
        return False
    if criterion.scoring_type == "PASS_FAIL":
        if norm == "FAIL":
            return True
        if norm == "PASS":
            return False

    # Inspect rubric level anchors matching this outcome first.
    for lvl in criterion.rubric_levels:
        if lvl.outcome_value and lvl.outcome_value.strip().upper() == norm:
            label_up = lvl.label.upper()
            if any(
                kw in norm or kw.replace("_", " ") in label_up
                for kw in _NON_MEETING_OUTCOME_KEYWORDS
            ):
                return True
            if lvl.score_value is not None and criterion.required_level is not None:
                return lvl.score_value < criterion.required_level
            return False

    return any(kw in norm for kw in _NON_MEETING_OUTCOME_KEYWORDS)


def _has_recorded_entry(res: ResultSnapshot | None) -> bool:
    return res is not None and (res.score is not None or res.outcome is not None)


def _has_substantive_assessment(res: ResultSnapshot | None) -> bool:
    return res is not None and res.outcome != "NOT_ASSESSED" and (
        res.score is not None or res.outcome is not None
    )


def _evidence_fingerprint_pairs(evs: tuple[EvidenceSnapshot, ...]) -> list[list[object]]:
    return [[e.evidence_id, e.status] for e in sorted(evs, key=lambda x: x.evidence_id)]


def _rubric_fingerprint(crit: CriterionSnapshot) -> dict[str, object]:
    return {
        "criterion_id": crit.criterion_id,
        "scoring_type": crit.scoring_type,
        "required_level": _dec_str(crit.required_level),
        "mandatory": crit.mandatory,
        "safety_critical": crit.safety_critical,
        "rubric_id": crit.rubric_id,
        "levels": [
            [_dec_str(lvl.score_value), lvl.outcome_value, lvl.sort_order]
            for lvl in crit.rubric_levels
        ],
    }


def _evaluate_workflow_criterion(
    crit: CriterionSnapshot,
    res: ResultSnapshot | None,
    evs: tuple[EvidenceSnapshot, ...],
    *,
    engine_version: str,
) -> list[CandidateScoringFlag]:
    out: list[CandidateScoringFlag] = []
    ev_fp = _evidence_fingerprint_pairs(evs)

    # 1. UNSCORED_CRITERION
    if not _has_recorded_entry(res):
        sev = "HIGH" if (crit.mandatory or crit.safety_critical) else "MEDIUM"
        fp = _hash_fingerprint(
            {
                "flag": "UNSCORED_CRITERION",
                "engine": engine_version,
                "criterion_id": crit.criterion_id,
                "mandatory": crit.mandatory,
                "safety_critical": crit.safety_critical,
                "score": None,
                "outcome": None,
            }
        )
        out.append(
            CandidateScoringFlag(
                criterion_id=crit.criterion_id,
                flag_type="UNSCORED_CRITERION",
                group="WORKFLOW",
                severity=sev,
                explanation=(
                    f"{crit.criterion_code} has no recorded score or outcome yet."
                ),
                evidence_ids=(),
                confidence=None,
                input_fingerprint=fp,
                engine_version=engine_version,
            )
        )

    # 2 & 3. Disjoint evidence flags using P16 shared helpers strictly:
    # - MISSING_EVIDENCE: assessor flagged needs_more_evidence OR usable evidence count == 0
    # - UNVERIFIED_EVIDENCE: usable evidence exists (> 0) AND verified evidence count == 0
    # Never emit both for the same criterion.
    if _has_substantive_assessment(res) or (res is not None and res.needs_more_evidence):
        non_superseded = tuple(e for e in evs if e.status != "SUPERSEDED")
        usable_evs = tuple(e for e in non_superseded if is_usable_evidence_status(e.status))
        verified_evs = tuple(e for e in non_superseded if is_verified_evidence_status(e.status))
        needs_more = bool(res is not None and res.needs_more_evidence)

        base_ev_fp_payload: dict[str, object] = {
            "criterion_id": crit.criterion_id,
            "mandatory": crit.mandatory,
            "safety_critical": crit.safety_critical,
            "score": _dec_str(res.score if res else None),
            "outcome": res.outcome if res else None,
            "needs_more_evidence": needs_more,
            "evidence": ev_fp,
            "engine": engine_version,
        }

        if needs_more or len(usable_evs) == 0:
            if needs_more:
                reason_code = "ASSESSOR_FLAGGED_NEEDS_MORE_EVIDENCE"
                detail = (
                    f"{crit.criterion_code} is flagged by the assessor as needing more evidence."
                )
            elif len(non_superseded) == 0:
                reason_code = "NO_EVIDENCE"
                detail = f"{crit.criterion_code} has recorded assessment data but NO_EVIDENCE."
            else:
                reason_code = "ONLY_REJECTED_OR_FAILED"
                detail = (
                    f"{crit.criterion_code} has no usable evidence ({reason_code}: "
                    "existing uploads were rejected, marked for more evidence, or failed)."
                )
            sev = "HIGH" if (crit.mandatory or crit.safety_critical) else "MEDIUM"
            fp = _hash_fingerprint(
                {**base_ev_fp_payload, "flag": "MISSING_EVIDENCE", "reason": reason_code}
            )
            out.append(
                CandidateScoringFlag(
                    criterion_id=crit.criterion_id,
                    flag_type="MISSING_EVIDENCE",
                    group="WORKFLOW",
                    severity=sev,
                    explanation=detail,
                    evidence_ids=tuple(e.evidence_id for e in non_superseded),
                    confidence=None,
                    input_fingerprint=fp,
                    engine_version=engine_version,
                )
            )
        elif len(verified_evs) == 0:
            sev = "HIGH" if (crit.mandatory or crit.safety_critical) else "MEDIUM"
            fp = _hash_fingerprint(
                {
                    **base_ev_fp_payload,
                    "flag": "UNVERIFIED_EVIDENCE",
                    "reason": "ONLY_PENDING_VERIFICATION",
                }
            )
            out.append(
                CandidateScoringFlag(
                    criterion_id=crit.criterion_id,
                    flag_type="UNVERIFIED_EVIDENCE",
                    group="WORKFLOW",
                    severity=sev,
                    explanation=(
                        f"{crit.criterion_code} has usable evidence awaiting verification "
                        "(ONLY_PENDING_VERIFICATION; no VERIFIED evidence yet)."
                    ),
                    evidence_ids=tuple(e.evidence_id for e in usable_evs),
                    confidence=None,
                    input_fingerprint=fp,
                    engine_version=engine_version,
                )
            )

    return out


def _evaluate_automated_criterion(
    crit: CriterionSnapshot,
    res: ResultSnapshot | None,
    obs_list: tuple[ObservationSnapshot, ...],
    lexicon_version: str,
    *,
    engine_version: str,
) -> list[CandidateScoringFlag]:
    if not _has_substantive_assessment(res) or res is None:
        return []

    out: list[CandidateScoringFlag] = []
    rubric_fp = _rubric_fingerprint(crit)

    # 4. LOW_SCORE (NUMERIC < required_level; CATEGORICAL/PASS_FAIL rubric non-meeting outcome)
    is_low = False
    low_explanation = ""
    if crit.scoring_type == "NUMERIC":
        if (
            res.score is not None
            and crit.required_level is not None
            and res.score < crit.required_level
        ):
            is_low = True
            low_explanation = (
                f"{crit.criterion_code} score ({res.score}) is below the stated required level "
                f"({crit.required_level})."
            )
    else:
        if res.outcome is not None and _outcome_fails_rubric(crit, res.outcome):
            is_low = True
            low_explanation = (
                f"{crit.criterion_code} recorded entry is below the stated required level "
                "in the criterion rubric."
            )

    if is_low:
        fp = _hash_fingerprint(
            {
                "flag": "LOW_SCORE",
                "engine": engine_version,
                "rubric": rubric_fp,
                "score": _dec_str(res.score),
                "outcome": res.outcome,
            }
        )
        out.append(
            CandidateScoringFlag(
                criterion_id=crit.criterion_id,
                flag_type="LOW_SCORE",
                group="AUTOMATED",
                severity="MEDIUM",
                explanation=low_explanation,
                evidence_ids=(),
                confidence=None,
                input_fingerprint=fp,
                engine_version=engine_version,
            )
        )

    # 5. BORDERLINE (NUMERIC only: at required_level or adjacent lower rubric level)
    if crit.scoring_type == "NUMERIC" and res.score is not None and crit.required_level is not None:
        sorted_levels = sorted(
            {
                lvl.score_value
                for lvl in crit.rubric_levels
                if lvl.score_value is not None
            }
        )
        adjacent_lower = max(
            (val for val in sorted_levels if val < crit.required_level),
            default=None,
        )
        borderline_msg: str | None = None
        if res.score == crit.required_level:
            borderline_msg = (
                f"{crit.criterion_code} score ({res.score}) meets the minimum level with no margin."
            )
        elif adjacent_lower is not None and res.score == adjacent_lower:
            borderline_msg = (
                f"{crit.criterion_code} score ({res.score}) is just below the required level "
                f"({crit.required_level})."
            )
        if borderline_msg is not None:
            fp = _hash_fingerprint(
                {
                    "flag": "BORDERLINE",
                    "engine": engine_version,
                    "rubric": rubric_fp,
                    "score": _dec_str(res.score),
                }
            )
            out.append(
                CandidateScoringFlag(
                    criterion_id=crit.criterion_id,
                    flag_type="BORDERLINE",
                    group="AUTOMATED",
                    severity="LOW",
                    explanation=borderline_msg,
                    evidence_ids=(),
                    confidence=None,
                    input_fingerprint=fp,
                    engine_version=engine_version,
                )
            )

    # 6. NOTE_SCORE_MISMATCH (transparent local English/Tamil lexicon check)
    note_parts: list[str] = []
    if res.observation:
        note_parts.append(res.observation.strip())
    for obs in obs_list:
        clean_t = obs.text.strip()
        if clean_t:
            note_parts.append(clean_t)
    combined_note = " ".join(note_parts).strip()

    if combined_note:
        pol_res = analyze_note_polarity(combined_note)
        entry_is_low = is_low
        entry_is_high = False
        if crit.scoring_type == "NUMERIC" and res.score is not None:
            if crit.required_level is not None:
                entry_is_high = res.score >= crit.required_level
            elif crit.max_score is not None:
                entry_is_high = res.score >= (crit.max_score / Decimal("2"))
        elif res.outcome is not None and res.outcome != "NOT_ASSESSED":
            entry_is_high = not is_low

        mismatch_msg: str | None = None
        if pol_res.polarity == "POSITIVE" and entry_is_low:
            quoted = ", ".join(f'"{w}"' for w in pol_res.trigger_words)
            mismatch_msg = (
                f"Possible note-score mismatch on {crit.criterion_code}: observation notes "
                f"contain positive phrasing ({quoted}) while the recorded entry is below "
                "the stated required level."
            )
        elif pol_res.polarity == "NEGATIVE" and entry_is_high:
            quoted = ", ".join(f'"{w}"' for w in pol_res.trigger_words)
            mismatch_msg = (
                f"Possible note-score mismatch on {crit.criterion_code}: observation notes "
                f"contain negative phrasing ({quoted}) alongside a higher recorded entry."
            )

        if mismatch_msg is not None:
            fp = _hash_fingerprint(
                {
                    "flag": "NOTE_SCORE_MISMATCH",
                    "engine": engine_version,
                    "lexicon": lexicon_version,
                    "rubric": rubric_fp,
                    "score": _dec_str(res.score),
                    "outcome": res.outcome,
                    "note": combined_note,
                }
            )
            out.append(
                CandidateScoringFlag(
                    criterion_id=crit.criterion_id,
                    flag_type="NOTE_SCORE_MISMATCH",
                    group="AUTOMATED",
                    severity="LOW",
                    explanation=mismatch_msg,
                    evidence_ids=(),
                    confidence=pol_res.confidence,
                    input_fingerprint=fp,
                    engine_version=engine_version,
                )
            )

    return out


def _has_offline_or_sync_marker(res: ResultSnapshot) -> bool:
    dev = (res.device_id or "").strip().lower()
    return any(tok in dev for tok in ("offline", "sync", "batch"))


def _evaluate_unusual_pattern(
    snapshot: AssignmentAnalysisSnapshot,
    *,
    min_identical_criteria: int,
    min_interval_seconds: int,
    engine_version: str,
) -> CandidateScoringFlag | None:
    scored_results = [
        snapshot.results_by_criterion[c.criterion_id]
        for c in snapshot.criteria
        if c.criterion_id in snapshot.results_by_criterion
        and _has_substantive_assessment(snapshot.results_by_criterion[c.criterion_id])
    ]
    numeric_scores = [
        r.score
        for r in scored_results
        if r.score is not None
    ]

    identical_detected = (
        len(numeric_scores) >= min_identical_criteria and len(set(numeric_scores)) == 1
    )

    # Evaluate initial creation intervals (created_at, never updated_at); skip if offline/sync.
    short_interval_detected = False
    has_offline_markers = any(_has_offline_or_sync_marker(r) for r in scored_results)
    if not has_offline_markers and len(scored_results) >= min_identical_criteria:
        ordered_times = sorted(r.created_at for r in scored_results)
        deltas = [
            (ordered_times[i] - ordered_times[i - 1]).total_seconds()
            for i in range(1, len(ordered_times))
        ]
        short_deltas = [d for d in deltas if d < float(min_interval_seconds)]
        # Trigger when the majority of consecutive initial entries occurred within threshold.
        if len(deltas) > 0 and len(short_deltas) >= len(deltas):
            short_interval_detected = True

    if not identical_detected and not short_interval_detected:
        return None

    parts: list[str] = []
    if identical_detected:
        parts.append(
            f"all {len(numeric_scores)} numeric criteria share identical score {numeric_scores[0]}"
        )
    if short_interval_detected:
        parts.append(
            f"all consecutive initial entries occurred within {min_interval_seconds}s"
        )
    explanation = (
        "Advisory pattern notice: "
        + "; ".join(parts)
        + ". Legitimate causes such as offline capture, batch entry, and delayed sync can "
        "produce this pattern; this does not evaluate assessor performance."
    )

    fp = _hash_fingerprint(
        {
            "flag": "UNUSUAL_PATTERN",
            "engine": engine_version,
            "identical": identical_detected,
            "short_interval": short_interval_detected,
            "scores": [
                [r.criterion_id, _dec_str(r.score), r.outcome]
                for r in sorted(scored_results, key=lambda x: x.criterion_id)
            ],
            "offline_markers": has_offline_markers,
        }
    )
    return CandidateScoringFlag(
        criterion_id=None,
        flag_type="UNUSUAL_PATTERN",
        group="AUTOMATED",
        severity="LOW",
        explanation=explanation,
        evidence_ids=(),
        confidence=None,
        input_fingerprint=fp,
        engine_version=engine_version,
    )


def analyze_assignment_snapshot(
    snapshot: AssignmentAnalysisSnapshot,
    *,
    min_identical_criteria: int = 4,
    min_interval_seconds: int = 5,
    engine_version: str = SCORING_SUPPORT_ENGINE_VERSION,
) -> ScoringAnalysisResult:
    """
    Execute P17 Group A (workflow) and Group B (automated advisory) checks on an immutable snapshot.
    """
    workflow_flags: list[CandidateScoringFlag] = []
    automated_flags: list[CandidateScoringFlag] = []

    for crit in snapshot.criteria:
        res = snapshot.results_by_criterion.get(crit.criterion_id)
        evs = snapshot.evidence_by_criterion.get(crit.criterion_id, ())
        workflow_flags.extend(
            _evaluate_workflow_criterion(
                crit, res, evs, engine_version=engine_version
            )
        )

    if not snapshot.ai_consent_granted:
        return ScoringAnalysisResult(
            engine_version=engine_version,
            automated_status="CONSENT_REQUIRED",
            workflow_flags=tuple(workflow_flags),
            automated_flags=(),
        )

    lex_version = str(load_scoring_note_lexicon().get("version", "lex-p17-v1"))
    for crit in snapshot.criteria:
        res = snapshot.results_by_criterion.get(crit.criterion_id)
        obs = snapshot.observations_by_criterion.get(crit.criterion_id, ())
        automated_flags.extend(
            _evaluate_automated_criterion(
                crit, res, obs, lex_version, engine_version=engine_version
            )
        )

    pattern_flag = _evaluate_unusual_pattern(
        snapshot,
        min_identical_criteria=min_identical_criteria,
        min_interval_seconds=min_interval_seconds,
        engine_version=engine_version,
    )
    if pattern_flag is not None:
        automated_flags.append(pattern_flag)

    return ScoringAnalysisResult(
        engine_version=engine_version,
        automated_status="COMPLETED",
        workflow_flags=tuple(workflow_flags),
        automated_flags=tuple(automated_flags),
    )
