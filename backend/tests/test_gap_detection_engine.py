"""Pure unit tests (>=35 cases) for the P18 rule-based skill-gap detection engine."""

from __future__ import annotations

import re
from decimal import Decimal

import pytest

from app.ai.gap_detection import (
    GAP_ENGINE_VERSION,
    NON_CERTIFYING_DISCLAIMER,
    STATUS_DEMONSTRATED,
    STATUS_GAP_IDENTIFIED,
    STATUS_PARTIALLY_DEMONSTRATED,
    STATUS_PENDING_VERIFICATION,
    WORKER_REASON_TEXT,
    WORKER_STATUS_LABELS,
    GapAnalysisInput,
    GapCriterionInput,
    GapResultInput,
    GapRubricLevelInput,
    detect_skill_gaps,
    get_worker_reason_text,
    get_worker_status_label,
    summarize_evidence_statuses,
)


def _rubric_cat() -> tuple[GapRubricLevelInput, ...]:
    return (
        GapRubricLevelInput(
            level_id=1, label="Not Yet Competent", score_value=Decimal("0"),
            outcome_value="NYC", sort_order=1,
        ),
        GapRubricLevelInput(
            level_id=2, label="Developing", score_value=Decimal("1"),
            outcome_value="DEVELOPING", sort_order=2,
        ),
        GapRubricLevelInput(
            level_id=3, label="Competent", score_value=Decimal("2"),
            outcome_value="COMPETENT", sort_order=3,
        ),
    )


def _crit(
    cid: int = 10,
    *,
    code: str | None = None,
    nos_id: int = 1,
    nos_code: str = "NOS-01",
    scoring_type: str = "NUMERIC",
    max_score: Decimal | None = Decimal("4.00"),
    required_level: Decimal | None = Decimal("3.00"),
    mandatory: bool = False,
    safety_critical: bool = False,
    allowed_outcomes: tuple[str, ...] = (),
    rubric_levels: tuple[GapRubricLevelInput, ...] = (),
    sort_order: int = 0,
) -> GapCriterionInput:
    return GapCriterionInput(
        criterion_id=cid,
        criterion_code=code or f"PC-{cid}",
        description=f"Perform task {cid}",
        nos_id=nos_id,
        nos_code=nos_code,
        nos_title=f"Title for {nos_code}",
        scoring_type=scoring_type,
        max_score=max_score,
        required_level=required_level,
        mandatory=mandatory,
        safety_critical=safety_critical,
        allowed_outcomes=allowed_outcomes,
        rubric_levels=rubric_levels,
        sort_order=sort_order,
    )


def _run_one(
    crit: GapCriterionInput,
    res: GapResultInput | None,
    ev_pairs: list[tuple[int, str]],
):
    payload = GapAnalysisInput(
        qualification_version_id=101,
        qualification_version=1,
        qualification_code="QP-TEST-01",
        qualification_title="Test Qualification",
        criteria=(crit,),
        results_by_criterion={crit.criterion_id: res} if res is not None else {},
        evidence_by_criterion={crit.criterion_id: summarize_evidence_statuses(ev_pairs)}
        if ev_pairs
        else {},
    )
    return detect_skill_gaps(payload)


def test_01_numeric_demonstrated_exact_required_level() -> None:
    out = _run_one(
        _crit(required_level=Decimal("3.00")),
        GapResultInput(criterion_id=10, score=Decimal("3.00"), outcome=None, observation=None),
        [(100, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_DEMONSTRATED
    assert r.critical is False
    assert r.critical_reason is None
    assert r.verified_evidence_ids == (100,)
    assert out.demonstrated_count == 1


def test_02_numeric_demonstrated_above_required_level() -> None:
    out = _run_one(
        _crit(required_level=Decimal("3.00"), max_score=Decimal("5.00")),
        GapResultInput(criterion_id=10, score=Decimal("5.00"), outcome=None, observation=None),
        [(101, "VERIFIED")],
    )
    assert out.results[0].status == STATUS_DEMONSTRATED
    assert out.results[0].critical is False


def test_03_numeric_partially_demonstrated() -> None:
    out = _run_one(
        _crit(required_level=Decimal("3.00")),
        GapResultInput(criterion_id=10, score=Decimal("1.50"), outcome=None, observation=None),
        [(101, "VERIFIED")],
    )
    assert out.results[0].status == STATUS_PARTIALLY_DEMONSTRATED
    assert out.results[0].worker_reason_code == "PARTIAL_BELOW_STANDARD"
    assert out.partially_demonstrated_count == 1


def test_04_numeric_gap_identified_at_zero() -> None:
    out = _run_one(
        _crit(required_level=Decimal("3.00")),
        GapResultInput(criterion_id=10, score=Decimal("0.00"), outcome=None, observation=None),
        [(101, "VERIFIED")],
    )
    assert out.results[0].status == STATUS_GAP_IDENTIFIED
    assert out.results[0].worker_reason_code == "GAP_BELOW_STANDARD"
    assert out.gap_identified_count == 1


def test_05_numeric_missing_required_level_does_not_fallback_to_max_score() -> None:
    # Rule 3: Even if score == max_score, missing required_level -> PENDING + warning.
    out = _run_one(
        _crit(required_level=None, max_score=Decimal("4.00")),
        GapResultInput(criterion_id=10, score=Decimal("4.00"), outcome=None, observation=None),
        [(101, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_PENDING_VERIFICATION
    assert r.data_quality_warning is not None
    assert "required_level" in r.data_quality_warning
    assert r.worker_reason_code == "PENDING_RUBRIC_DATA_ISSUE"
    assert out.data_quality_warning_count == 1


def test_06_numeric_missing_score_even_with_verified_evidence() -> None:
    out = _run_one(
        _crit(required_level=Decimal("2.00")),
        GapResultInput(criterion_id=10, score=None, outcome=None, observation="blank"),
        [(101, "VERIFIED")],
    )
    assert out.results[0].status == STATUS_PENDING_VERIFICATION
    assert out.results[0].worker_reason_code == "PENDING_NOT_SCORED"


def test_07_numeric_missing_result_row() -> None:
    out = _run_one(_crit(), None, [(101, "VERIFIED")])
    assert out.results[0].status == STATUS_PENDING_VERIFICATION
    assert out.results[0].worker_reason_code == "PENDING_NOT_SCORED"


def test_08_not_assessed_always_pending_never_gap_or_pass() -> None:
    out = _run_one(
        _crit(mandatory=False, safety_critical=False),
        GapResultInput(
            criterion_id=10,
            score=None,
            outcome="NOT_ASSESSED",
            observation="Machine unavailable",
        ),
        [(101, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_PENDING_VERIFICATION
    assert r.worker_reason_code == "PENDING_NOT_ASSESSED"
    assert "Machine unavailable" in r.explanation


def test_09_no_evidence_blocks_demonstrated() -> None:
    out = _run_one(
        _crit(required_level=Decimal("2.00")),
        GapResultInput(criterion_id=10, score=Decimal("4.00"), outcome=None, observation=None),
        [],
    )
    assert out.results[0].status == STATUS_PENDING_VERIFICATION
    assert out.results[0].worker_reason_code == "PENDING_NO_EVIDENCE"


def test_10_pending_verification_evidence_blocks_gap_and_pass() -> None:
    out = _run_one(
        _crit(required_level=Decimal("2.00")),
        GapResultInput(criterion_id=10, score=Decimal("0.00"), outcome=None, observation=None),
        [(201, "PENDING_VERIFICATION")],
    )
    assert out.results[0].status == STATUS_PENDING_VERIFICATION
    assert out.results[0].worker_reason_code == "PENDING_EVIDENCE_REVIEW"


def test_11_rejected_evidence_only_returns_pending() -> None:
    out = _run_one(
        _crit(required_level=Decimal("2.00")),
        GapResultInput(criterion_id=10, score=Decimal("3.00"), outcome=None, observation=None),
        [(201, "REJECTED")],
    )
    assert out.results[0].status == STATUS_PENDING_VERIFICATION
    assert out.results[0].worker_reason_code == "PENDING_EVIDENCE_REJECTED_OR_FAILED"


def test_12_additional_evidence_required_only_returns_pending() -> None:
    out = _run_one(
        _crit(required_level=Decimal("2.00")),
        GapResultInput(criterion_id=10, score=Decimal("3.00"), outcome=None, observation=None),
        [(201, "ADDITIONAL_EVIDENCE_REQUIRED")],
    )
    assert out.results[0].status == STATUS_PENDING_VERIFICATION
    assert out.results[0].worker_reason_code == "PENDING_EVIDENCE_REJECTED_OR_FAILED"


def test_13_failed_or_superseded_evidence_only_returns_pending() -> None:
    out = _run_one(
        _crit(required_level=Decimal("2.00")),
        GapResultInput(criterion_id=10, score=Decimal("3.00"), outcome=None, observation=None),
        [(201, "PROCESSING_FAILED"), (202, "UPLOAD_FAILED"), (203, "SUPERSEDED")],
    )
    assert out.results[0].status == STATUS_PENDING_VERIFICATION
    assert out.results[0].worker_reason_code == "PENDING_EVIDENCE_REJECTED_OR_FAILED"


def test_14_superseded_only_with_no_failed_returns_pending_no_evidence() -> None:
    out = _run_one(
        _crit(required_level=Decimal("2.00")),
        GapResultInput(criterion_id=10, score=Decimal("3.00"), outcome=None, observation=None),
        [(203, "SUPERSEDED")],
    )
    assert out.results[0].status == STATUS_PENDING_VERIFICATION
    assert out.results[0].worker_reason_code == "PENDING_NO_EVIDENCE"


def test_15_one_verified_among_rejected_and_pending_allows_evaluation() -> None:
    out = _run_one(
        _crit(required_level=Decimal("3.00")),
        GapResultInput(criterion_id=10, score=Decimal("3.00"), outcome=None, observation=None),
        [(201, "REJECTED"), (202, "PENDING_VERIFICATION"), (203, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_DEMONSTRATED
    assert r.verified_evidence_ids == (203,)


def test_16_needs_more_evidence_affects_pending_reason_when_zero_verified() -> None:
    out = _run_one(
        _crit(required_level=Decimal("3.00")),
        GapResultInput(
            criterion_id=10,
            score=Decimal("3.00"),
            outcome=None,
            observation=None,
            needs_more_evidence=True,
        ),
        [(201, "PENDING_VERIFICATION")],
    )
    assert out.results[0].status == STATUS_PENDING_VERIFICATION
    assert out.results[0].worker_reason_code == "PENDING_EVIDENCE_NEEDS_MORE"
    assert out.results[0].needs_more_evidence_ignored is False


def test_17_needs_more_evidence_ignored_when_verified_evidence_exists() -> None:
    # Rule 5 & Test 14: needs_more_evidence ignored when >= 1 VERIFIED exists and noted in reason.
    out = _run_one(
        _crit(required_level=Decimal("3.00")),
        GapResultInput(
            criterion_id=10,
            score=Decimal("3.00"),
            outcome=None,
            observation=None,
            needs_more_evidence=True,
        ),
        [(201, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_DEMONSTRATED
    assert r.needs_more_evidence_ignored is True
    assert "ignored" in r.explanation.lower()


def test_18_categorical_demonstrated_via_outcome_value_and_score_value() -> None:
    out = _run_one(
        _crit(
            scoring_type="CATEGORICAL",
            required_level=Decimal("2.00"),
            allowed_outcomes=("NYC", "DEVELOPING", "COMPETENT"),
            rubric_levels=_rubric_cat(),
        ),
        GapResultInput(criterion_id=10, score=None, outcome="COMPETENT", observation=None),
        [(101, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_DEMONSTRATED
    assert r.rubric_level_label == "Competent"
    assert r.data_quality_warning is None


def test_19_categorical_partial_via_score_value_between_zero_and_required() -> None:
    out = _run_one(
        _crit(
            scoring_type="CATEGORICAL",
            required_level=Decimal("2.00"),
            rubric_levels=_rubric_cat(),
        ),
        GapResultInput(criterion_id=10, score=None, outcome="DEVELOPING", observation=None),
        [(101, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_PARTIALLY_DEMONSTRATED
    assert r.rubric_level_label == "Developing"


def test_20_categorical_gap_via_zero_score_value() -> None:
    out = _run_one(
        _crit(
            scoring_type="CATEGORICAL",
            required_level=Decimal("2.00"),
            rubric_levels=_rubric_cat(),
        ),
        GapResultInput(criterion_id=10, score=None, outcome="NYC", observation=None),
        [(101, "VERIFIED")],
    )
    assert out.results[0].status == STATUS_GAP_IDENTIFIED
    assert out.results[0].rubric_level_label == "Not Yet Competent"


def test_21_categorical_no_name_heuristic_even_if_named_pass_or_competent() -> None:
    # Rule 4: Outcome "COMPETENT" maps strictly via outcome_value -> score_value (here 0 < 2)
    rigged_levels = (
        GapRubricLevelInput(
            level_id=1, label="Competent", score_value=Decimal("0"), outcome_value="COMPETENT"
        ),
    )
    out = _run_one(
        _crit(
            scoring_type="CATEGORICAL",
            required_level=Decimal("2.00"),
            rubric_levels=rigged_levels,
        ),
        GapResultInput(criterion_id=10, score=None, outcome="COMPETENT", observation=None),
        [(101, "VERIFIED")],
    )
    assert out.results[0].status == STATUS_GAP_IDENTIFIED


def test_22_categorical_unmapped_outcome_returns_pending_with_warning() -> None:
    out = _run_one(
        _crit(
            scoring_type="CATEGORICAL",
            required_level=Decimal("2.00"),
            rubric_levels=_rubric_cat(),
        ),
        GapResultInput(criterion_id=10, score=None, outcome="UNMAPPED_X", observation=None),
        [(101, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_PENDING_VERIFICATION
    assert r.data_quality_warning is not None
    assert "outcome_value" in r.data_quality_warning


def test_23_categorical_matched_level_missing_score_value_returns_pending_with_warning() -> None:
    levels = (
        GapRubricLevelInput(level_id=1, label="L1", score_value=None, outcome_value="CUSTOM"),
    )
    out = _run_one(
        _crit(scoring_type="CATEGORICAL", required_level=Decimal("1.00"), rubric_levels=levels),
        GapResultInput(criterion_id=10, score=None, outcome="CUSTOM", observation=None),
        [(101, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_PENDING_VERIFICATION
    assert r.data_quality_warning is not None
    assert "score_value" in r.data_quality_warning


def test_24_categorical_missing_required_level_returns_pending_with_warning() -> None:
    out = _run_one(
        _crit(scoring_type="CATEGORICAL", required_level=None, rubric_levels=_rubric_cat()),
        GapResultInput(criterion_id=10, score=None, outcome="COMPETENT", observation=None),
        [(101, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_PENDING_VERIFICATION
    assert r.data_quality_warning is not None


def test_25_pass_fail_pass_is_demonstrated() -> None:
    out = _run_one(
        _crit(scoring_type="PASS_FAIL", required_level=None, max_score=None),
        GapResultInput(criterion_id=10, score=None, outcome="PASS", observation=None),
        [(101, "VERIFIED")],
    )
    assert out.results[0].status == STATUS_DEMONSTRATED


def test_26_pass_fail_fail_is_gap_never_partial() -> None:
    out = _run_one(
        _crit(scoring_type="PASS_FAIL", required_level=None, max_score=None),
        GapResultInput(criterion_id=10, score=None, outcome="FAIL", observation=None),
        [(101, "VERIFIED")],
    )
    assert out.results[0].status == STATUS_GAP_IDENTIFIED


def test_27_pass_fail_unverified_evidence_is_pending() -> None:
    out = _run_one(
        _crit(scoring_type="PASS_FAIL", required_level=None, max_score=None),
        GapResultInput(criterion_id=10, score=None, outcome="FAIL", observation=None),
        [(101, "PENDING_VERIFICATION")],
    )
    assert out.results[0].status == STATUS_PENDING_VERIFICATION


def test_28_mandatory_demonstrated_is_not_critical() -> None:
    out = _run_one(
        _crit(mandatory=True, required_level=Decimal("3.00")),
        GapResultInput(criterion_id=10, score=Decimal("3.00"), outcome=None, observation=None),
        [(101, "VERIFIED")],
    )
    assert out.results[0].critical is False
    assert out.results[0].critical_reason is None
    assert out.critical_items == ()


def test_29_mandatory_partial_or_gap_sets_critical_true() -> None:
    out = _run_one(
        _crit(mandatory=True, required_level=Decimal("3.00")),
        GapResultInput(criterion_id=10, score=Decimal("2.00"), outcome=None, observation=None),
        [(101, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_PARTIALLY_DEMONSTRATED
    assert r.critical is True
    assert r.critical_reason is not None and "Mandatory" in r.critical_reason
    assert len(out.critical_items) == 1


def test_30_mandatory_pending_sets_critical_true() -> None:
    out = _run_one(
        _crit(mandatory=True, required_level=Decimal("3.00")),
        GapResultInput(criterion_id=10, score=Decimal("3.00"), outcome=None, observation=None),
        [],
    )
    assert out.results[0].status == STATUS_PENDING_VERIFICATION
    assert out.results[0].critical is True
    assert len(out.critical_items) == 1


def test_31_safety_critical_demonstrated_not_critical() -> None:
    out = _run_one(
        _crit(scoring_type="PASS_FAIL", safety_critical=True, mandatory=True),
        GapResultInput(criterion_id=10, score=None, outcome="PASS", observation=None),
        [(101, "VERIFIED")],
    )
    assert out.results[0].critical is False
    assert out.critical_items == ()


def test_32_safety_critical_gap_flags_x24_critical_even_when_all_others_pass() -> None:
    c1 = _crit(cid=1, nos_id=1, nos_code="NOS-01", required_level=Decimal("3.00"))
    c2 = _crit(
        cid=2,
        nos_id=1,
        nos_code="NOS-01",
        scoring_type="PASS_FAIL",
        required_level=None,
        max_score=None,
        safety_critical=True,
        mandatory=True,
    )
    out = detect_skill_gaps(
        GapAnalysisInput(
            qualification_version_id=101,
            qualification_version=1,
            qualification_code="QP-1",
            qualification_title="Test",
            criteria=(c1, c2),
            results_by_criterion={
                1: GapResultInput(
                    criterion_id=1, score=Decimal("4.00"), outcome=None, observation=None
                ),
                2: GapResultInput(criterion_id=2, score=None, outcome="FAIL", observation=None),
            },
            evidence_by_criterion={
                1: summarize_evidence_statuses([(10, "VERIFIED")]),
                2: summarize_evidence_statuses([(11, "VERIFIED")]),
            },
        )
    )
    assert out.demonstrated_count == 1
    assert out.gap_identified_count == 1
    assert len(out.critical_items) == 1
    assert out.critical_items[0].criterion_id == 2
    assert out.critical_items[0].is_safety_critical is True
    assert "Rule X-24" in out.critical_items[0].critical_reason


def test_33_safety_critical_partial_numeric_sets_critical_x24() -> None:
    out = _run_one(
        _crit(safety_critical=True, mandatory=False, required_level=Decimal("4.00")),
        GapResultInput(criterion_id=10, score=Decimal("2.00"), outcome=None, observation=None),
        [(101, "VERIFIED")],
    )
    r = out.results[0]
    assert r.status == STATUS_PARTIALLY_DEMONSTRATED
    assert r.critical is True
    assert "Safety-critical" in (r.critical_reason or "")


def test_34_nos_summaries_aggregate_across_multiple_nos() -> None:
    c1 = _crit(cid=1, nos_id=10, nos_code="NOS-A", required_level=Decimal("2.00"))
    c2 = _crit(cid=2, nos_id=10, nos_code="NOS-A", required_level=Decimal("2.00"))
    c3 = _crit(cid=3, nos_id=20, nos_code="NOS-B", scoring_type="PASS_FAIL", required_level=None)
    out = detect_skill_gaps(
        GapAnalysisInput(
            qualification_version_id=5,
            qualification_version=1,
            qualification_code="QP-M",
            qualification_title="Multi NOS",
            criteria=(c1, c2, c3),
            results_by_criterion={
                1: GapResultInput(
                    criterion_id=1, score=Decimal("2.00"), outcome=None, observation=None
                ),
                2: GapResultInput(
                    criterion_id=2, score=Decimal("1.00"), outcome=None, observation=None
                ),
                3: GapResultInput(criterion_id=3, score=None, outcome="FAIL", observation=None),
            },
            evidence_by_criterion={
                1: summarize_evidence_statuses([(1, "VERIFIED")]),
                2: summarize_evidence_statuses([(2, "VERIFIED")]),
                3: summarize_evidence_statuses([(3, "VERIFIED")]),
            },
        )
    )
    assert len(out.nos_summaries) == 2
    assert out.nos_summaries[0].nos_code == "NOS-A"
    assert out.nos_summaries[0].demonstrated_count == 1
    assert out.nos_summaries[0].partially_demonstrated_count == 1
    assert out.nos_summaries[1].nos_code == "NOS-B"
    assert out.nos_summaries[1].gap_identified_count == 1


def test_35_fingerprint_determinism_and_change_sensitivity() -> None:
    c1 = _crit(cid=1, required_level=Decimal("3.00"))
    base = GapAnalysisInput(
        qualification_version_id=1,
        qualification_version=1,
        qualification_code="QP-1",
        qualification_title="Q",
        criteria=(c1,),
        results_by_criterion={
            1: GapResultInput(
                criterion_id=1, score=Decimal("3.00"), outcome=None, observation="obs A"
            ),
        },
        evidence_by_criterion={1: summarize_evidence_statuses([(50, "VERIFIED")])},
    )
    same_with_diff_obs = GapAnalysisInput(
        qualification_version_id=1,
        qualification_version=1,
        qualification_code="QP-1",
        qualification_title="Q",
        criteria=(c1,),
        results_by_criterion={
            1: GapResultInput(
                criterion_id=1, score=Decimal("3.00"), outcome=None, observation="obs B"
            ),
        },
        evidence_by_criterion={1: summarize_evidence_statuses([(50, "VERIFIED")])},
    )
    diff_score = GapAnalysisInput(
        qualification_version_id=1,
        qualification_version=1,
        qualification_code="QP-1",
        qualification_title="Q",
        criteria=(c1,),
        results_by_criterion={
            1: GapResultInput(
                criterion_id=1, score=Decimal("2.00"), outcome=None, observation="obs A"
            ),
        },
        evidence_by_criterion={1: summarize_evidence_statuses([(50, "VERIFIED")])},
    )
    diff_ev = GapAnalysisInput(
        qualification_version_id=1,
        qualification_version=1,
        qualification_code="QP-1",
        qualification_title="Q",
        criteria=(c1,),
        results_by_criterion={
            1: GapResultInput(
                criterion_id=1, score=Decimal("3.00"), outcome=None, observation="obs A"
            ),
        },
        evidence_by_criterion={1: summarize_evidence_statuses([(50, "PENDING_VERIFICATION")])},
    )
    out1 = detect_skill_gaps(base)
    out2 = detect_skill_gaps(same_with_diff_obs)
    out3 = detect_skill_gaps(diff_score)
    out4 = detect_skill_gaps(diff_ev)

    assert out1.input_fingerprint == out2.input_fingerprint
    assert out1.input_fingerprint != out3.input_fingerprint
    assert out1.input_fingerprint != out4.input_fingerprint
    assert out1.engine_version == GAP_ENGINE_VERSION


def test_36_worker_reason_texts_and_labels_are_completely_number_free() -> None:
    # Rule 1: worker view fixed wording must contain ZERO numbers.
    for code, text in WORKER_REASON_TEXT.items():
        assert not re.search(r"\d", text), f"Number found in {code}: {text}"
        assert get_worker_reason_text(code) == text
    for status, label in WORKER_STATUS_LABELS.items():
        assert not re.search(r"\d", label), f"Number found in label {status}: {label}"
        assert get_worker_status_label(status) == label


def test_37_disclaimer_present_and_non_certifying() -> None:
    out = _run_one(_crit(), None, [])
    assert out.disclaimer == NON_CERTIFYING_DISCLAIMER
    assert "not a certificate" in out.disclaimer.lower()


def test_38_numeric_rubric_level_label_attached_when_matching_score() -> None:
    levels = (
        GapRubricLevelInput(
            level_id=1, label="Below Standard", score_value=Decimal("1.00"), outcome_value=None
        ),
        GapRubricLevelInput(
            level_id=2, label="Proficient", score_value=Decimal("3.00"), outcome_value=None
        ),
    )
    out = _run_one(
        _crit(required_level=Decimal("3.00"), rubric_levels=levels),
        GapResultInput(criterion_id=10, score=Decimal("3.00"), outcome=None, observation=None),
        [(101, "VERIFIED")],
    )
    assert out.results[0].rubric_level_label == "Proficient"
    assert "Proficient" in out.results[0].explanation


@pytest.mark.parametrize(
    ("score", "expected_status"),
    [
        (Decimal("0.00"), STATUS_GAP_IDENTIFIED),
        (Decimal("0.01"), STATUS_PARTIALLY_DEMONSTRATED),
        (Decimal("2.99"), STATUS_PARTIALLY_DEMONSTRATED),
        (Decimal("3.00"), STATUS_DEMONSTRATED),
    ],
)
def test_39_numeric_boundary_thresholds(score: Decimal, expected_status: str) -> None:
    out = _run_one(
        _crit(required_level=Decimal("3.00")),
        GapResultInput(criterion_id=10, score=score, outcome=None, observation=None),
        [(101, "VERIFIED")],
    )
    assert out.results[0].status == expected_status
