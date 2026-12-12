from __future__ import annotations

import json
import math
import random

from sklearn.metrics import cohen_kappa_score

from app.ai.consistency import (
    ConsistencyConfig,
    RatingObservation,
    allocate_condition,
    analyze_consistency,
    cohen_kappa,
    exact_agreement_rate,
    fleiss_kappa,
    icc_pingouin,
    mean_absolute_difference,
    weighted_kappa,
)


def test_01_shrout_fleiss_1979_icc2_and_icc3_published_values() -> None:
    """
    Shrout & Fleiss (1979), Table 2 (6 targets x 4 judges):
    Published single-rater values: ICC(2,1) = 0.29 (0.2898), ICC(3,1) = 0.71 (0.7148).
    """
    sf_rows = [
        [9, 2, 5, 8],
        [6, 1, 3, 2],
        [8, 4, 6, 8],
        [7, 1, 2, 6],
        [10, 5, 6, 9],
        [6, 2, 4, 7],
    ]
    icc2, icc3 = icc_pingouin(sf_rows)
    assert icc2.method == "pingouin:ICC2(A,1)"
    assert icc3.method == "pingouin:ICC3(C,1)"
    assert icc2.value is not None and math.isclose(icc2.value, 0.289764, abs_tol=1e-4)
    assert icc3.value is not None and math.isclose(icc3.value, 0.714841, abs_tol=1e-4)
    assert icc2.ci_low is not None and icc2.ci_high is not None
    assert math.isclose(icc2.ci_low, 0.02, abs_tol=0.015)
    assert math.isclose(icc2.ci_high, 0.76, abs_tol=0.015)
    assert icc3.ci_low is not None and icc3.ci_high is not None
    assert math.isclose(icc3.ci_low, 0.34, abs_tol=0.015)
    assert math.isclose(icc3.ci_high, 0.95, abs_tol=0.015)


def test_02_fleiss_1971_worked_example_10x14() -> None:
    """
    Fleiss (1971) 10 subjects x 14 raters across 5 categories -> kappa ~= 0.210 (0.2096/0.210).
    """
    counts_by_subject = [
        (0, 0, 0, 0, 14),
        (0, 2, 6, 4, 2),
        (0, 0, 3, 5, 6),
        (0, 3, 9, 2, 0),
        (2, 2, 8, 1, 1),
        (7, 7, 0, 0, 0),
        (3, 2, 6, 3, 0),
        (2, 5, 3, 2, 2),
        (6, 5, 2, 1, 0),
        (0, 2, 2, 3, 7),
    ]
    cats = ["A", "B", "C", "D", "E"]
    rows = [
        [cat for cat, count in zip(cats, subj, strict=True) for _ in range(count)]
        for subj in counts_by_subject
    ]
    res = fleiss_kappa(rows)
    assert res.value is not None
    assert math.isclose(res.value, 0.20996, abs_tol=1e-3)


def test_03_cohen_and_weighted_kappa_cross_checked_against_sklearn() -> None:
    """Validate Cohen's, linear-weighted, and quadratic-weighted kappa vs scikit-learn."""
    # Classic two-rater nominal labels
    y1_cat = ["C", "C", "C", "N", "N", "C", "N", "C", "N", "C", "C", "N"]
    y2_cat = ["C", "C", "N", "N", "N", "C", "C", "C", "N", "C", "N", "N"]
    our_cat = cohen_kappa(y1_cat, y2_cat)
    sk_cat = float(cohen_kappa_score(y1_cat, y2_cat))
    assert our_cat.value is not None
    assert math.isclose(our_cat.value, sk_cat, abs_tol=1e-9)

    # Ordinal discrete rubric indices (0..3)
    y1_ord = [0, 1, 2, 3, 1, 2, 3, 0, 2, 1, 3, 2, 0, 1]
    y2_ord = [0, 2, 2, 3, 1, 1, 2, 0, 3, 1, 3, 2, 1, 1]
    our_lin = weighted_kappa(y1_ord, y2_ord, num_levels=4, weights="linear")
    our_quad = weighted_kappa(y1_ord, y2_ord, num_levels=4, weights="quadratic")
    sk_lin = float(cohen_kappa_score(y1_ord, y2_ord, labels=[0, 1, 2, 3], weights="linear"))
    sk_quad = float(cohen_kappa_score(y1_ord, y2_ord, labels=[0, 1, 2, 3], weights="quadratic"))
    assert our_lin.value is not None and our_quad.value is not None
    assert math.isclose(our_lin.value, sk_lin, abs_tol=1e-9)
    assert math.isclose(our_quad.value, sk_quad, abs_tol=1e-9)
    # Quadratic penalizes large errors more heavily -> typically differs from linear
    assert not math.isclose(our_lin.value, our_quad.value, abs_tol=1e-4)


def test_04_perfect_agreement_complete_disagreement_zero_variance_and_prevalence() -> None:
    # Perfect nominal agreement
    p1 = ["PASS"] * 6 + ["FAIL"] * 6
    p2 = list(p1)
    assert math.isclose(cohen_kappa(p1, p2).value or 0.0, 1.0, abs_tol=1e-12)
    assert exact_agreement_rate(list(zip(p1, p2, strict=True))) == 1.0
    assert mean_absolute_difference([[1.0, 1.0], [3.0, 3.0]]) == 0.0

    # Perfect ICC agreement with variance across targets
    icc2_p, icc3_p = icc_pingouin([[1.0, 1.0], [2.0, 2.0], [3.0, 3.0], [4.0, 4.0]])
    assert icc2_p.value is not None and math.isclose(icc2_p.value, 1.0, abs_tol=1e-6)
    assert icc3_p.value is not None and math.isclose(icc3_p.value, 1.0, abs_tol=1e-6)

    # Complete disagreement
    d1 = ["PASS"] * 5 + ["FAIL"] * 5
    d2 = ["FAIL"] * 5 + ["PASS"] * 5
    dis_res = cohen_kappa(d1, d2)
    assert dis_res.value is not None and dis_res.value < 0.0
    assert math.isclose(dis_res.value, -1.0, abs_tol=1e-9)

    # Zero variance -> None + ZERO_VARIANCE warning (NEVER 1.0!)
    z_cat = cohen_kappa(["PASS"] * 12, ["PASS"] * 12)
    assert z_cat.value is None
    assert any("ZERO_VARIANCE" in w for w in z_cat.warnings)
    assert any("PREVALENCE_CAVEAT" in w for w in z_cat.warnings)

    z_ord = weighted_kappa([2] * 10, [2] * 10, num_levels=4, weights="quadratic")
    assert z_ord.value is None
    assert any("ZERO_VARIANCE" in w for w in z_ord.warnings)

    z_fleiss = fleiss_kappa([["OK", "OK", "OK"]] * 5)
    assert z_fleiss.value is None
    assert any("ZERO_VARIANCE" in w for w in z_fleiss.warnings)

    z_icc2, z_icc3 = icc_pingouin([[3.0, 3.0], [3.0, 3.0], [3.0, 3.0]])
    assert z_icc2.value is None and z_icc3.value is None
    assert any("ZERO_VARIANCE" in w for w in z_icc2.warnings)

    # High prevalence with non-zero variance still emits PREVALENCE_CAVEAT
    prev_a = ["PASS"] * 18 + ["FAIL"] * 2
    prev_b = ["PASS"] * 19 + ["FAIL"] * 1
    prev_res = cohen_kappa(prev_a, prev_b, prevalence_threshold=0.85)
    assert prev_res.value is not None
    assert any("PREVALENCE_CAVEAT" in w for w in prev_res.warnings)


def test_05_engine_low_sample_not_assessed_no_pooling_cluster_bootstrap_and_ordering() -> None:
    # 1) Mixed scoring types stay separated; NOT_ASSESSED is dropped, never disagreement.
    obs = (
        RatingObservation(
            assignment_id=1,
            criterion_id=10,
            criterion_code="C-NUM",
            criterion_description="Discrete score",
            scoring_type="NUMERIC_DISCRETE",
            condition="SKILLBRIDGE",
            original_rater_code="A1",
            original_value=2,
            reviewer_values=(("R1", 2),),
            num_rubric_levels=4,
        ),
        RatingObservation(
            assignment_id=1,
            criterion_id=11,
            criterion_code="C-PASS",
            criterion_description="Safety check",
            scoring_type="PASS_FAIL",
            condition="SKILLBRIDGE",
            original_rater_code="A1",
            original_value="PASS",
            reviewer_values=(("R1", "PASS"),),
        ),
        RatingObservation(
            assignment_id=1,
            criterion_id=12,
            criterion_code="C-NA",
            criterion_description="Optional item",
            scoring_type="PASS_FAIL",
            condition="SKILLBRIDGE",
            original_rater_code="A1",
            original_value="PASS",
            reviewer_values=(("R1", "NOT_ASSESSED"),),
            is_not_assessed_any=True,
        ),
    )
    cfg_low = ConsistencyConfig(
        min_sample_items=10,
        min_assessments_per_condition=10,
        bootstrap_resamples=50,
        bootstrap_seed=77,
    )
    res_low = analyze_consistency(obs, config=cfg_low)
    assert res_low.total_valid_items == 2
    assert res_low.not_rated_by_both_count == 1
    assert {b.scoring_type for b in res_low.overall_buckets} == {
        "NUMERIC_DISCRETE",
        "PASS_FAIL",
    }
    assert all(
        any("LOW_SAMPLE" in w for m in b.metrics for w in m.warnings)
        for b in res_low.overall_buckets
    )
    # Condition comparison unavailable below min_assessments_per_condition=10
    assert all(not c.available for c in res_low.condition_comparisons)
    # Never report p-values anywhere in serialized output
    assert "p_value" not in json.dumps(res_low.warnings).lower()

    # 2) Simulated study with higher SkillBridge agreement recovers ordering deterministically.
    rng = random.Random(12345)
    sim_obs: list[RatingObservation] = []
    for cond, agree_prob in (("BASELINE", 0.55), ("SKILLBRIDGE", 0.90)):
        base_aid = 100 if cond == "BASELINE" else 200
        for a_offset in range(12):
            aid = base_aid + a_offset
            for c_idx in range(2):
                orig_idx = rng.randint(0, 3)
                if rng.random() < agree_prob:
                    rev_idx = orig_idx
                else:
                    rev_idx = (orig_idx + rng.choice([1, 2])) % 4
                sim_obs.append(
                    RatingObservation(
                        assignment_id=aid,
                        criterion_id=500 + c_idx,
                        criterion_code=f"SIM-{c_idx}",
                        criterion_description=f"Criterion {c_idx}",
                        scoring_type="NUMERIC_DISCRETE",
                        condition=cond,
                        original_rater_code=f"OA-{aid}",
                        original_value=orig_idx,
                        reviewer_values=((f"RV-{aid}", rev_idx),),
                        num_rubric_levels=4,
                    )
                )

    cfg_sim = ConsistencyConfig(
        min_sample_items=10,
        min_assessments_per_condition=10,
        bootstrap_resamples=100,
        bootstrap_seed=42,
    )
    run_a = analyze_consistency(tuple(sim_obs), config=cfg_sim)
    run_b = analyze_consistency(tuple(sim_obs), config=cfg_sim)
    assert run_a == run_b  # Deterministic with fixed seed
    assert run_a.input_fingerprint == run_b.input_fingerprint
    assert run_a.bootstrap_resamples_completed == 100

    comp = next(c for c in run_a.condition_comparisons if c.scoring_type == "NUMERIC_DISCRETE")
    assert comp.available is True
    assert comp.baseline_assessments == 12
    assert comp.skillbridge_assessments == 12
    assert comp.baseline_value is not None and comp.skillbridge_value is not None
    assert comp.skillbridge_value > comp.baseline_value
    assert comp.observed_difference is not None and comp.observed_difference > 0
    assert comp.difference_ci_low is not None and comp.difference_ci_high is not None


def test_06_condition_allocator_deterministic_and_fleiss_three_raters_in_engine() -> None:
    c1 = allocate_condition(42, 1001)
    c2 = allocate_condition(42, 1001)
    assert c1 == c2 and c1 in ("BASELINE", "SKILLBRIDGE")

    # 3 raters on CATEGORICAL uses Fleiss' kappa automatically
    obs = tuple(
        RatingObservation(
            assignment_id=aid,
            criterion_id=1,
            criterion_code="CAT-1",
            criterion_description="Categorical criterion",
            scoring_type="CATEGORICAL",
            condition="SKILLBRIDGE",
            original_rater_code="OA",
            original_value="MEETS_STANDARD" if aid % 2 == 0 else "NEEDS_IMPROVEMENT",
            reviewer_values=(
                ("R1", "MEETS_STANDARD" if aid % 3 != 0 else "NEEDS_IMPROVEMENT"),
                ("R2", "MEETS_STANDARD" if aid % 2 == 0 else "NEEDS_IMPROVEMENT"),
            ),
        )
        for aid in range(1, 13)
    )
    out = analyze_consistency(
        obs, config=ConsistencyConfig(min_sample_items=10, bootstrap_resamples=50)
    )
    bucket = out.overall_buckets[0]
    assert any(m.metric == "fleiss_kappa" and m.n_raters == 3 for m in bucket.metrics)
