"""
High-level deterministic consistency analysis engine (P20).

Enforces:
- Strict separation by `scoring_type`: `NUMERIC_DISCRETE`, `NUMERIC_CONTINUOUS`,
  `CATEGORICAL`, `PASS_FAIL` are never pooled together.
- `NOT_ASSESSED` items dropped and reported in `not_rated_by_both_count`.
- Two raters use Cohen's / weighted kappa + ICC; 3+ raters use Fleiss' kappa + ICC.
- Cluster bootstrap CIs resampled strictly by `assignment_id` with configurable
  resample count, fixed seed, and wall-clock time cap.
- Condition comparisons withheld until both `BASELINE` and `SKILLBRIDGE` meet
  `min_assessments_per_condition`.
- Zero p-values; zero claims of "improvement".
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Literal

from app.ai.consistency.metrics import (
    cohen_kappa,
    exact_agreement_rate,
    fleiss_kappa,
    icc_pingouin,
    mean_absolute_difference,
    weighted_kappa,
)
from app.core.engine_versions import (
    CONSISTENCY_ENGINE_VERSION as CONSISTENCY_ENGINE_VERSION,
)

ScoringBucketType = Literal[
    "NUMERIC_DISCRETE",
    "NUMERIC_CONTINUOUS",
    "CATEGORICAL",
    "PASS_FAIL",
]
StudyCondition = Literal["BASELINE", "SKILLBRIDGE"]


@dataclass(frozen=True)
class ConsistencyConfig:
    min_sample_items: int = 10
    min_assessments_per_condition: int = 10
    prevalence_threshold: float = 0.85
    bootstrap_resamples: int = 1000
    bootstrap_seed: int = 42
    bootstrap_timeout_seconds: float = 10.0
    numeric_disagreement_tolerance: float = 0.5


@dataclass(frozen=True)
class RatingObservation:
    """
    One unit of analysis: `(assignment_id, criterion_id)` rated by the original
    submitted assessor plus submitted non-voided `SECOND` reviewer(s).
    `THIRD_ADJUDICATOR`, `VOIDED`, and `EXCLUDED` reviews must never be passed here.
    """

    assignment_id: int
    criterion_id: int
    criterion_code: str
    criterion_description: str
    scoring_type: ScoringBucketType
    condition: StudyCondition
    original_rater_code: str
    original_value: str | int | float | None
    reviewer_values: tuple[tuple[str, str | int | float | None], ...]
    num_rubric_levels: int | None = None
    is_not_assessed_any: bool = False


@dataclass(frozen=True)
class MetricEstimate:
    metric: str
    value: float | None
    ci_low: float | None
    ci_high: float | None
    n_items: int
    n_raters: int
    method: str
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class BucketMetrics:
    scoring_type: ScoringBucketType
    n_items: int
    n_assessments: int
    not_rated_by_both_count: int
    exact_agreement_rate: float | None
    mean_absolute_difference: float | None
    metrics: tuple[MetricEstimate, ...]


@dataclass(frozen=True)
class ConditionComparison:
    scoring_type: ScoringBucketType
    metric_name: str
    available: bool
    unavailable_reason: str | None
    baseline_assessments: int
    skillbridge_assessments: int
    baseline_reviewers: int
    skillbridge_reviewers: int
    baseline_value: float | None
    baseline_ci_low: float | None
    baseline_ci_high: float | None
    skillbridge_value: float | None
    skillbridge_ci_low: float | None
    skillbridge_ci_high: float | None
    observed_difference: float | None
    difference_ci_low: float | None
    difference_ci_high: float | None
    bootstrap_resamples_completed: int
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class DisputedCriterionSummary:
    criterion_id: int
    criterion_code: str
    criterion_description: str
    scoring_type: ScoringBucketType
    n_items: int
    disagreement_count: int
    disagreement_rate: float
    mean_absolute_difference: float | None


@dataclass(frozen=True)
class RubricAmbiguityItem:
    criterion_id: int
    criterion_code: str
    criterion_description: str
    scoring_type: ScoringBucketType
    baseline_items: int
    skillbridge_items: int
    baseline_disagreement_rate: float | None
    skillbridge_disagreement_rate: float | None
    disagreement_rate_gap: float | None


@dataclass(frozen=True)
class ConsistencyAnalysisOutput:
    engine_version: str
    input_fingerprint: str
    total_assessments: int
    total_valid_items: int
    not_rated_by_both_count: int
    excluded_by_consent_count: int
    overall_buckets: tuple[BucketMetrics, ...]
    condition_buckets: dict[StudyCondition, tuple[BucketMetrics, ...]]
    condition_comparisons: tuple[ConditionComparison, ...]
    most_disputed_criteria: tuple[DisputedCriterionSummary, ...]
    rubric_ambiguity: tuple[RubricAmbiguityItem, ...]
    bootstrap_resamples_requested: int
    bootstrap_resamples_completed: int
    warnings: tuple[str, ...]


def compute_consistency_fingerprint(
    observations: tuple[RatingObservation, ...],
    *,
    config: ConsistencyConfig,
    excluded_by_consent_count: int,
    consent_exclusion_dates: tuple[str, ...],
) -> str:
    """Compute canonical SHA-256 fingerprint for idempotent analytics caching."""
    canonical = {
        "engine_version": CONSISTENCY_ENGINE_VERSION,
        "config": {
            "min_sample_items": config.min_sample_items,
            "min_assessments_per_condition": config.min_assessments_per_condition,
            "prevalence_threshold": config.prevalence_threshold,
            "bootstrap_resamples": config.bootstrap_resamples,
            "bootstrap_seed": config.bootstrap_seed,
            "numeric_disagreement_tolerance": config.numeric_disagreement_tolerance,
        },
        "excluded_by_consent_count": excluded_by_consent_count,
        "consent_exclusion_dates": list(sorted(consent_exclusion_dates)),
        "observations": [
            {
                "assignment_id": o.assignment_id,
                "criterion_id": o.criterion_id,
                "scoring_type": o.scoring_type,
                "condition": o.condition,
                "orig": o.original_value,
                "revs": [[r_id, val] for r_id, val in o.reviewer_values],
                "levels": o.num_rubric_levels,
                "na": o.is_not_assessed_any,
            }
            for o in sorted(observations, key=lambda x: (x.assignment_id, x.criterion_id))
        ],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _split_valid_and_na(
    items: list[RatingObservation],
) -> tuple[list[RatingObservation], int]:
    valid: list[RatingObservation] = []
    na_count = 0
    for item in items:
        all_vals = [item.original_value, *(v for _, v in item.reviewer_values)]
        if (
            item.is_not_assessed_any
            or len(all_vals) < 2
            or any(v is None or v == "NOT_ASSESSED" for v in all_vals)
        ):
            na_count += 1
        else:
            valid.append(item)
    return valid, na_count


def _percentile_ci(samples: list[float]) -> tuple[float | None, float | None]:
    if len(samples) < 20:
        return None, None
    ordered = sorted(samples)
    low_idx = int(0.025 * (len(ordered) - 1))
    high_idx = int(0.975 * (len(ordered) - 1))
    return ordered[low_idx], ordered[high_idx]


def _cluster_bootstrap_scalar(
    valid_items: list[RatingObservation],
    estimator: Any,
    *,
    resamples: int,
    seed: int,
    deadline_monotonic: float,
) -> tuple[float | None, float | None, int, bool]:
    """
    Resample by `assignment_id` cluster (NOT by criterion) so within-assessment
    correlation is preserved. Returns `(ci_low, ci_high, completed_resamples, timed_out)`.
    """
    by_assn: dict[int, list[RatingObservation]] = defaultdict(list)
    for item in valid_items:
        by_assn[item.assignment_id].append(item)
    assn_ids = sorted(by_assn.keys())
    if len(assn_ids) < 2 or resamples <= 0:
        return None, None, 0, False

    rng = random.Random(seed)
    boot_vals: list[float] = []
    completed = 0
    timed_out = False
    n_clusters = len(assn_ids)

    for idx in range(resamples):
        if idx > 0 and idx % 25 == 0 and time.monotonic() >= deadline_monotonic:
            timed_out = True
            break
        sampled_ids = [assn_ids[rng.randrange(n_clusters)] for _ in range(n_clusters)]
        sampled_items: list[RatingObservation] = []
        for aid in sampled_ids:
            sampled_items.extend(by_assn[aid])
        est = estimator(sampled_items)
        completed += 1
        if est is not None and math.isfinite(est):
            boot_vals.append(float(est))

    lo, hi = _percentile_ci(boot_vals)
    return lo, hi, completed, timed_out


def _compute_bucket_point_estimates(
    scoring_type: ScoringBucketType,
    valid: list[RatingObservation],
    *,
    config: ConsistencyConfig,
) -> dict[str, tuple[float | None, float | None, float | None, str, tuple[str, ...]]]:
    """Return mapping metric_key -> (value, ci_low, ci_high, method, warnings)."""
    out: dict[str, tuple[float | None, float | None, float | None, str, tuple[str, ...]]] = {}
    if not valid:
        return out

    rater_counts = {1 + len(item.reviewer_values) for item in valid}
    two_rater_only = rater_counts == {2}

    if scoring_type in ("CATEGORICAL", "PASS_FAIL"):
        if two_rater_only:
            r1 = [str(item.original_value) for item in valid]
            r2 = [str(item.reviewer_values[0][1]) for item in valid]
            res = cohen_kappa(r1, r2, prevalence_threshold=config.prevalence_threshold)
            out["cohen_kappa"] = (res.value, res.ci_low, res.ci_high, res.method, res.warnings)
        else:
            # 3+ raters (or mixed): compute Fleiss' kappa across matching rater-count subset.
            max_k = max(rater_counts)
            balanced = [
                [str(item.original_value), *(str(v) for _, v in item.reviewer_values)]
                for item in valid
                if 1 + len(item.reviewer_values) == max_k
            ]
            res = fleiss_kappa(balanced, prevalence_threshold=config.prevalence_threshold)
            extra = (
                (
                    "MIXED_RATER_COUNTS: Fleiss kappa restricted to assessments "
                    "with equal rater counts.",
                )
                if len(rater_counts) > 1
                else ()
            )
            out["fleiss_kappa"] = (
                res.value,
                res.ci_low,
                res.ci_high,
                res.method,
                (*res.warnings, *extra),
            )
        return out

    if scoring_type == "NUMERIC_DISCRETE":
        # Discrete ordinal level indices 0..num_rubric_levels-1
        level_counts = {
            int(item.num_rubric_levels) for item in valid if item.num_rubric_levels is not None
        }
        if two_rater_only and len(level_counts) == 1:
            k_lvls = next(iter(level_counts))
            idx_a = [int(item.original_value) for item in valid]  # type: ignore[arg-type]
            idx_b = [int(item.reviewer_values[0][1]) for item in valid]  # type: ignore[arg-type]
            w_lin = weighted_kappa(
                idx_a,
                idx_b,
                num_levels=k_lvls,
                weights="linear",
                prevalence_threshold=config.prevalence_threshold,
            )
            w_quad = weighted_kappa(
                idx_a,
                idx_b,
                num_levels=k_lvls,
                weights="quadratic",
                prevalence_threshold=config.prevalence_threshold,
            )
            out["weighted_kappa_linear"] = (
                w_lin.value,
                w_lin.ci_low,
                w_lin.ci_high,
                w_lin.method,
                w_lin.warnings,
            )
            out["weighted_kappa_quadratic"] = (
                w_quad.value,
                w_quad.ci_low,
                w_quad.ci_high,
                w_quad.method,
                w_quad.warnings,
            )
        elif not two_rater_only:
            max_k = max(rater_counts)
            balanced_cat = [
                [str(int(item.original_value)), *(str(int(v)) for _, v in item.reviewer_values)]  # type: ignore[arg-type]
                for item in valid
                if 1 + len(item.reviewer_values) == max_k
            ]
            f_res = fleiss_kappa(balanced_cat, prevalence_threshold=config.prevalence_threshold)
            out["fleiss_kappa"] = (
                f_res.value,
                f_res.ci_low,
                f_res.ci_high,
                f_res.method,
                f_res.warnings,
            )

        max_k = max(rater_counts)
        icc_rows = [
            [float(item.original_value), *(float(v) for _, v in item.reviewer_values)]  # type: ignore[arg-type]
            for item in valid
            if 1 + len(item.reviewer_values) == max_k
        ]
        icc2, icc3 = icc_pingouin(icc_rows)
        out["icc2"] = (icc2.value, icc2.ci_low, icc2.ci_high, icc2.method, icc2.warnings)
        out["icc3"] = (icc3.value, icc3.ci_low, icc3.ci_high, icc3.method, icc3.warnings)
        return out

    # NUMERIC_CONTINUOUS -> ICC2, ICC3 (MAD stored on BucketMetrics as well as MetricEstimate)
    max_k = max(rater_counts)
    icc_rows = [
        [float(item.original_value), *(float(v) for _, v in item.reviewer_values)]  # type: ignore[arg-type]
        for item in valid
        if 1 + len(item.reviewer_values) == max_k
    ]
    icc2, icc3 = icc_pingouin(icc_rows)
    out["icc2"] = (icc2.value, icc2.ci_low, icc2.ci_high, icc2.method, icc2.warnings)
    out["icc3"] = (icc3.value, icc3.ci_low, icc3.ci_high, icc3.method, icc3.warnings)
    return out


def _compute_single_kappa_scalar(
    scoring_type: ScoringBucketType,
    metric_name: str,
    valid: list[RatingObservation],
    *,
    config: ConsistencyConfig,
) -> float | None:
    """Fast scalar-only estimator used inside cluster bootstrap without re-running pingouin."""
    if not valid:
        return None
    rater_counts = {1 + len(item.reviewer_values) for item in valid}
    two_rater_only = rater_counts == {2}
    if metric_name == "cohen_kappa" and two_rater_only:
        r1 = [str(item.original_value) for item in valid]
        r2 = [str(item.reviewer_values[0][1]) for item in valid]
        return cohen_kappa(r1, r2, prevalence_threshold=config.prevalence_threshold).value
    if metric_name in ("weighted_kappa_linear", "weighted_kappa_quadratic") and two_rater_only:
        level_counts = {
            int(item.num_rubric_levels) for item in valid if item.num_rubric_levels is not None
        }
        if len(level_counts) != 1:
            return None
        w_kind: Literal["linear", "quadratic"] = (
            "linear" if metric_name == "weighted_kappa_linear" else "quadratic"
        )
        return weighted_kappa(
            [int(item.original_value) for item in valid],  # type: ignore[arg-type]
            [int(item.reviewer_values[0][1]) for item in valid],  # type: ignore[arg-type]
            num_levels=next(iter(level_counts)),
            weights=w_kind,
            prevalence_threshold=config.prevalence_threshold,
        ).value
    if metric_name == "fleiss_kappa":
        max_k = max(rater_counts)

        def _fmt_label(raw: Any) -> str:
            return str(int(raw)) if scoring_type == "NUMERIC_DISCRETE" else str(raw)

        balanced = [
            [_fmt_label(item.original_value), *(_fmt_label(v) for _, v in item.reviewer_values)]
            for item in valid
            if 1 + len(item.reviewer_values) == max_k
        ]
        return fleiss_kappa(balanced, prevalence_threshold=config.prevalence_threshold).value
    pts = _compute_bucket_point_estimates(scoring_type, valid, config=config)
    tup = pts.get(metric_name)
    return tup[0] if tup else None


def _analyze_bucket(
    scoring_type: ScoringBucketType,
    items: list[RatingObservation],
    *,
    config: ConsistencyConfig,
    deadline_monotonic: float,
) -> tuple[BucketMetrics, int, bool]:
    valid, na_count = _split_valid_and_na(items)
    if not valid:
        return (
            BucketMetrics(
                scoring_type=scoring_type,
                n_items=0,
                n_assessments=0,
                not_rated_by_both_count=na_count,
                exact_agreement_rate=None,
                mean_absolute_difference=None,
                metrics=(),
            ),
            0,
            False,
        )

    n_items = len(valid)
    n_assessments = len({item.assignment_id for item in valid})
    max_raters = max(1 + len(item.reviewer_values) for item in valid)

    raw_rows = [[item.original_value, *(v for _, v in item.reviewer_values)] for item in valid]
    exact_rate = exact_agreement_rate(raw_rows)

    mad_val: float | None = None
    if scoring_type in ("NUMERIC_DISCRETE", "NUMERIC_CONTINUOUS"):
        num_rows = [
            [float(item.original_value), *(float(v) for _, v in item.reviewer_values)]  # type: ignore[arg-type]
            for item in valid
        ]
        mad_val = mean_absolute_difference(num_rows)

    low_sample_warn = (
        (
            f"LOW_SAMPLE: Only {n_items} rated items "
            f"(below recommended minimum {config.min_sample_items}); "
            "interpret estimates and intervals cautiously.",
        )
        if n_items < config.min_sample_items
        else ()
    )

    points = _compute_bucket_point_estimates(scoring_type, valid, config=config)
    metric_estimates: list[MetricEstimate] = []
    max_boot_done = 0
    any_timeout = False

    for metric_name, (val, ci_lo, ci_hi, method, warns) in points.items():
        all_warns = list(warns) + list(low_sample_warn)
        final_lo = ci_lo
        final_hi = ci_hi
        final_method = method

        # Cluster-bootstrap kappa CIs by assessment.
        if val is not None and ("kappa" in metric_name):
            def _boot_fn(sub: list[RatingObservation], m_name: str = metric_name) -> float | None:
                return _compute_single_kappa_scalar(scoring_type, m_name, sub, config=config)

            b_lo, b_hi, b_done, b_to = _cluster_bootstrap_scalar(
                valid,
                _boot_fn,
                resamples=config.bootstrap_resamples,
                seed=config.bootstrap_seed,
                deadline_monotonic=deadline_monotonic,
            )
            max_boot_done = max(max_boot_done, b_done)
            any_timeout = any_timeout or b_to
            final_lo, final_hi = b_lo, b_hi
            final_method = f"{method}+cluster_bootstrap(n={b_done})"
            if b_to:
                all_warns.append(f"BOOTSTRAP_TIME_CAPPED: Stopped early at {b_done} resamples.")

        metric_estimates.append(
            MetricEstimate(
                metric=metric_name,
                value=val,
                ci_low=final_lo,
                ci_high=final_hi,
                n_items=n_items,
                n_raters=max_raters,
                method=final_method,
                warnings=tuple(dict.fromkeys(all_warns)),
            )
        )

    if mad_val is not None:
        metric_estimates.append(
            MetricEstimate(
                metric="mean_absolute_difference",
                value=mad_val,
                ci_low=None,
                ci_high=None,
                n_items=n_items,
                n_raters=max_raters,
                method="pairwise_mad",
                warnings=low_sample_warn,
            )
        )

    return (
        BucketMetrics(
            scoring_type=scoring_type,
            n_items=n_items,
            n_assessments=n_assessments,
            not_rated_by_both_count=na_count,
            exact_agreement_rate=exact_rate,
            mean_absolute_difference=mad_val,
            metrics=tuple(metric_estimates),
        ),
        max_boot_done,
        any_timeout,
    )


def _is_disagreement(
    item: RatingObservation, *, numeric_tolerance: float
) -> tuple[bool, float | None]:
    vals = [item.original_value, *(v for _, v in item.reviewer_values)]
    if item.scoring_type in ("CATEGORICAL", "PASS_FAIL"):
        return len(set(str(v) for v in vals)) > 1, None
    floats = [float(v) for v in vals]  # type: ignore[arg-type]
    mad = mean_absolute_difference([floats])
    if item.scoring_type == "NUMERIC_DISCRETE":
        return len(set(floats)) > 1, mad
    # NUMERIC_CONTINUOUS
    spread = max(floats) - min(floats)
    return spread > numeric_tolerance, mad


def analyze_consistency(
    observations: tuple[RatingObservation, ...],
    *,
    config: ConsistencyConfig | None = None,
    excluded_by_consent_count: int = 0,
    consent_exclusion_dates: tuple[str, ...] = (),
) -> ConsistencyAnalysisOutput:
    """
    Compute complete P20 consistency metrics, condition comparisons, criterion
    disagreement rankings, and rubric-ambiguity rankings cleanly without DB/network access.
    """
    cfg = config or ConsistencyConfig()
    deadline = time.monotonic() + cfg.bootstrap_timeout_seconds
    fingerprint = compute_consistency_fingerprint(
        observations,
        config=cfg,
        excluded_by_consent_count=excluded_by_consent_count,
        consent_exclusion_dates=consent_exclusion_dates,
    )

    by_type: dict[ScoringBucketType, list[RatingObservation]] = defaultdict(list)
    by_cond_type: dict[StudyCondition, dict[ScoringBucketType, list[RatingObservation]]] = {
        "BASELINE": defaultdict(list),
        "SKILLBRIDGE": defaultdict(list),
    }
    for obs in observations:
        by_type[obs.scoring_type].append(obs)
        by_cond_type[obs.condition][obs.scoring_type].append(obs)

    ordered_types: tuple[ScoringBucketType, ...] = (
        "NUMERIC_DISCRETE",
        "NUMERIC_CONTINUOUS",
        "CATEGORICAL",
        "PASS_FAIL",
    )

    overall_buckets: list[BucketMetrics] = []
    boot_completed_max = 0
    global_warnings: list[str] = []

    for st in ordered_types:
        if by_type[st]:
            bm, b_done, timed_out = _analyze_bucket(
                st, by_type[st], config=cfg, deadline_monotonic=deadline
            )
            overall_buckets.append(bm)
            boot_completed_max = max(boot_completed_max, b_done)
            if timed_out:
                global_warnings.append("BOOTSTRAP_TIME_CAPPED")

    cond_buckets: dict[StudyCondition, tuple[BucketMetrics, ...]] = {}
    for cond in ("BASELINE", "SKILLBRIDGE"):
        c_list: list[BucketMetrics] = []
        for st in ordered_types:
            if by_cond_type[cond][st]:
                bm, b_done, _ = _analyze_bucket(
                    st, by_cond_type[cond][st], config=cfg, deadline_monotonic=deadline
                )
                c_list.append(bm)
                boot_completed_max = max(boot_completed_max, b_done)
        cond_buckets[cond] = tuple(c_list)

    # Condition comparison per scoring type with min_assessments_per_condition gate (Override 4).
    comparisons: list[ConditionComparison] = []
    for st in ordered_types:
        base_valid, _ = _split_valid_and_na(by_cond_type["BASELINE"][st])
        sb_valid, _ = _split_valid_and_na(by_cond_type["SKILLBRIDGE"][st])
        if not base_valid and not sb_valid:
            continue

        base_assns = len({o.assignment_id for o in base_valid})
        sb_assns = len({o.assignment_id for o in sb_valid})
        base_revs = len({rid for o in base_valid for rid, _ in o.reviewer_values})
        sb_revs = len({rid for o in sb_valid for rid, _ in o.reviewer_values})

        primary_metric = (
            "weighted_kappa_quadratic"
            if st == "NUMERIC_DISCRETE"
            else ("icc2" if st == "NUMERIC_CONTINUOUS" else "cohen_kappa")
        )
        # Fallback if 3+ raters used Fleiss
        base_bm = next((b for b in cond_buckets["BASELINE"] if b.scoring_type == st), None)
        sb_bm = next((b for b in cond_buckets["SKILLBRIDGE"] if b.scoring_type == st), None)
        if base_bm and any(m.metric == "fleiss_kappa" for m in base_bm.metrics):
            primary_metric = "fleiss_kappa"

        if (
            base_assns < cfg.min_assessments_per_condition
            or sb_assns < cfg.min_assessments_per_condition
        ):
            comparisons.append(
                ConditionComparison(
                    scoring_type=st,
                    metric_name=primary_metric,
                    available=False,
                    unavailable_reason=(
                        f"Requires at least {cfg.min_assessments_per_condition} assessments per "
                        f"condition (Baseline: {base_assns}, SkillBridge: {sb_assns})."
                    ),
                    baseline_assessments=base_assns,
                    skillbridge_assessments=sb_assns,
                    baseline_reviewers=base_revs,
                    skillbridge_reviewers=sb_revs,
                    baseline_value=None,
                    baseline_ci_low=None,
                    baseline_ci_high=None,
                    skillbridge_value=None,
                    skillbridge_ci_low=None,
                    skillbridge_ci_high=None,
                    observed_difference=None,
                    difference_ci_low=None,
                    difference_ci_high=None,
                    bootstrap_resamples_completed=0,
                    warnings=("INSUFFICIENT_CONDITION_SAMPLE",),
                )
            )
            continue

        m_base = (
            next((m for m in base_bm.metrics if m.metric == primary_metric), None)
            if base_bm
            else None
        )
        m_sb = (
            next((m for m in sb_bm.metrics if m.metric == primary_metric), None)
            if sb_bm
            else None
        )
        b_val = m_base.value if m_base else None
        s_val = m_sb.value if m_sb else None
        obs_diff = (s_val - b_val) if (b_val is not None and s_val is not None) else None

        # Cluster-bootstrap difference (SkillBridge - Baseline) by assessment
        diff_lo: float | None = None
        diff_hi: float | None = None
        diff_done = 0
        comp_warns: list[str] = []
        ratio = max(base_assns, sb_assns) / max(1, min(base_assns, sb_assns))
        if ratio > 1.5:
            comp_warns.append(
                f"IMBALANCED_CONDITIONS: Group sizes differ "
                f"(Baseline={base_assns}, SkillBridge={sb_assns})."
            )

        if obs_diff is not None and cfg.bootstrap_resamples > 0:
            base_by_a: dict[int, list[RatingObservation]] = defaultdict(list)
            sb_by_a: dict[int, list[RatingObservation]] = defaultdict(list)
            for it in base_valid:
                base_by_a[it.assignment_id].append(it)
            for it in sb_valid:
                sb_by_a[it.assignment_id].append(it)
            b_ids = sorted(base_by_a.keys())
            s_ids = sorted(sb_by_a.keys())
            rng = random.Random(cfg.bootstrap_seed + 101)
            diff_samples: list[float] = []
            for idx in range(cfg.bootstrap_resamples):
                if idx > 0 and idx % 25 == 0 and time.monotonic() >= deadline:
                    comp_warns.append("BOOTSTRAP_TIME_CAPPED")
                    break
                b_pick = [
                    item for aid in (rng.choice(b_ids) for _ in b_ids) for item in base_by_a[aid]
                ]
                s_pick = [
                    item for aid in (rng.choice(s_ids) for _ in s_ids) for item in sb_by_a[aid]
                ]
                b_val_s = _compute_single_kappa_scalar(st, primary_metric, b_pick, config=cfg)
                s_val_s = _compute_single_kappa_scalar(st, primary_metric, s_pick, config=cfg)
                diff_done += 1
                if b_val_s is not None and s_val_s is not None:
                    diff_samples.append(s_val_s - b_val_s)
            diff_lo, diff_hi = _percentile_ci(diff_samples)
            boot_completed_max = max(boot_completed_max, diff_done)

        comparisons.append(
            ConditionComparison(
                scoring_type=st,
                metric_name=primary_metric,
                available=True,
                unavailable_reason=None,
                baseline_assessments=base_assns,
                skillbridge_assessments=sb_assns,
                baseline_reviewers=base_revs,
                skillbridge_reviewers=sb_revs,
                baseline_value=b_val,
                baseline_ci_low=m_base.ci_low if m_base else None,
                baseline_ci_high=m_base.ci_high if m_base else None,
                skillbridge_value=s_val,
                skillbridge_ci_low=m_sb.ci_low if m_sb else None,
                skillbridge_ci_high=m_sb.ci_high if m_sb else None,
                observed_difference=obs_diff,
                difference_ci_low=diff_lo,
                difference_ci_high=diff_hi,
                bootstrap_resamples_completed=diff_done,
                warnings=tuple(comp_warns),
            )
        )

    # Disputed criterion ranking & rubric ambiguity view
    valid_all, total_na = _split_valid_and_na(list(observations))
    crit_groups: dict[int, list[RatingObservation]] = defaultdict(list)
    for item in valid_all:
        crit_groups[item.criterion_id].append(item)

    disputed_list: list[DisputedCriterionSummary] = []
    ambiguity_list: list[RubricAmbiguityItem] = []

    for cid, c_items in crit_groups.items():
        first = c_items[0]
        disagreements = 0
        mads: list[float] = []
        b_dis, b_tot = 0, 0
        s_dis, s_tot = 0, 0
        for item in c_items:
            dis, mad = _is_disagreement(item, numeric_tolerance=cfg.numeric_disagreement_tolerance)
            if dis:
                disagreements += 1
            if mad is not None:
                mads.append(mad)
            if item.condition == "BASELINE":
                b_tot += 1
                if dis:
                    b_dis += 1
            else:
                s_tot += 1
                if dis:
                    s_dis += 1

        disputed_list.append(
            DisputedCriterionSummary(
                criterion_id=cid,
                criterion_code=first.criterion_code,
                criterion_description=first.criterion_description,
                scoring_type=first.scoring_type,
                n_items=len(c_items),
                disagreement_count=disagreements,
                disagreement_rate=disagreements / len(c_items),
                mean_absolute_difference=(sum(mads) / len(mads)) if mads else None,
            )
        )
        b_rate = (b_dis / b_tot) if b_tot > 0 else None
        s_rate = (s_dis / s_tot) if s_tot > 0 else None
        gap = abs(b_rate - s_rate) if (b_rate is not None and s_rate is not None) else None
        ambiguity_list.append(
            RubricAmbiguityItem(
                criterion_id=cid,
                criterion_code=first.criterion_code,
                criterion_description=first.criterion_description,
                scoring_type=first.scoring_type,
                baseline_items=b_tot,
                skillbridge_items=s_tot,
                baseline_disagreement_rate=b_rate,
                skillbridge_disagreement_rate=s_rate,
                disagreement_rate_gap=gap,
            )
        )

    disputed_list.sort(
        key=lambda d: (-d.disagreement_rate, -d.disagreement_count, d.criterion_code)
    )
    ambiguity_list.sort(
        key=lambda a: (
            -(a.disagreement_rate_gap if a.disagreement_rate_gap is not None else -1.0),
            a.criterion_code,
        )
    )

    return ConsistencyAnalysisOutput(
        engine_version=CONSISTENCY_ENGINE_VERSION,
        input_fingerprint=fingerprint,
        total_assessments=len({o.assignment_id for o in valid_all}),
        total_valid_items=len(valid_all),
        not_rated_by_both_count=total_na,
        excluded_by_consent_count=excluded_by_consent_count,
        overall_buckets=tuple(overall_buckets),
        condition_buckets=cond_buckets,
        condition_comparisons=tuple(comparisons),
        most_disputed_criteria=tuple(disputed_list),
        rubric_ambiguity=tuple(ambiguity_list),
        bootstrap_resamples_requested=cfg.bootstrap_resamples,
        bootstrap_resamples_completed=boot_completed_max,
        warnings=tuple(dict.fromkeys(global_warnings)),
    )
