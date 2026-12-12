"""
Pure statistical metric primitives for P20 consistency analysis.

Uses `pingouin.intraclass_corr` directly for ICC(2,1) and ICC(3,1) (never hand-rolled).
Cross-checked against `sklearn.metrics.cohen_kappa_score` and published worked examples.
Zero p-values are computed or returned.
"""

from __future__ import annotations

import hashlib
import math
import warnings
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

import pandas as pd  # type: ignore[import-untyped]
import pingouin as pg  # type: ignore[import-untyped]


@dataclass(frozen=True)
class MetricPoint:
    """Point estimate with optional analytic CI bounds and diagnostic warnings."""

    value: float | None
    ci_low: float | None = None
    ci_high: float | None = None
    method: str = "analytic"
    warnings: tuple[str, ...] = ()


def allocate_condition(seed: int, assignment_id: int) -> Literal["BASELINE", "SKILLBRIDGE"]:
    """
    Deterministically allocate an assessment's reviewer pair to BASELINE or SKILLBRIDGE
    using a recorded study seed (never random without seed).
    """
    digest = hashlib.sha256(f"{seed}:{assignment_id}".encode()).digest()
    bit = digest[0] & 1
    return "BASELINE" if bit == 0 else "SKILLBRIDGE"


def exact_agreement_rate(rows: Sequence[Sequence[Any]]) -> float | None:
    """Proportion (0.0..1.0) of items where every rater recorded the exact same value."""
    if not rows:
        return None
    matches = sum(1 for row in rows if len(row) >= 2 and len(set(row)) == 1)
    return matches / len(rows)


def mean_absolute_difference(rows: Sequence[Sequence[float]]) -> float | None:
    """Mean across items of average pairwise absolute difference |r_a - r_b|."""
    if not rows:
        return None
    item_mads: list[float] = []
    for row in rows:
        if len(row) < 2:
            continue
        diffs: list[float] = []
        for i in range(len(row)):
            for j in range(i + 1, len(row)):
                diffs.append(abs(float(row[i]) - float(row[j])))
        if diffs:
            item_mads.append(sum(diffs) / len(diffs))
    if not item_mads:
        return None
    return sum(item_mads) / len(item_mads)


def _check_prevalence(labels: Sequence[Any], threshold: float) -> str | None:
    if not labels:
        return None
    counts = Counter(labels)
    most_common_label, top_count = counts.most_common(1)[0]
    share = top_count / len(labels)
    if share >= threshold:
        return (
            f"PREVALENCE_CAVEAT: Dominant category '{most_common_label}' accounts for "
            f"{share * 100:.1f}% of ratings; kappa can appear lower even under high agreement."
        )
    return None


def cohen_kappa(
    rater_a: Sequence[str],
    rater_b: Sequence[str],
    *,
    prevalence_threshold: float = 0.85,
) -> MetricPoint:
    """
    Unweighted Cohen's kappa for two raters on categorical or binary items.
    Returns value=None with explanatory warning when expected agreement Pe == 1
    or all observations fall in a single zero-variance category.
    """
    n = len(rater_a)
    if n == 0 or n != len(rater_b):
        return MetricPoint(
            value=None,
            method="cohen_kappa",
            warnings=("LOW_SAMPLE: Insufficient paired observations for Cohen's kappa.",),
        )

    po = sum(1 for a, b in zip(rater_a, rater_b, strict=True) if a == b) / n
    categories = sorted(set(rater_a) | set(rater_b))
    counts_a = Counter(rater_a)
    counts_b = Counter(rater_b)
    pe = sum((counts_a[c] / n) * (counts_b[c] / n) for c in categories)

    warn_list: list[str] = []
    prev_warn = _check_prevalence([*rater_a, *rater_b], prevalence_threshold)
    if prev_warn:
        warn_list.append(prev_warn)

    if len(categories) < 2 or math.isclose(1.0 - pe, 0.0, abs_tol=1e-12):
        warn_list.append(
            "ZERO_VARIANCE: Expected chance agreement Pe equals 1.0 (single category used by both "
            "raters); Cohen's kappa is undefined."
        )
        return MetricPoint(value=None, method="cohen_kappa", warnings=tuple(warn_list))

    kappa = (po - pe) / (1.0 - pe)
    return MetricPoint(value=float(kappa), method="cohen_kappa", warnings=tuple(warn_list))


def weighted_kappa(
    rater_a: Sequence[int],
    rater_b: Sequence[int],
    *,
    num_levels: int,
    weights: Literal["linear", "quadratic"] = "quadratic",
    prevalence_threshold: float = 0.85,
) -> MetricPoint:
    """
    Linear or quadratic weighted Cohen's kappa over ordinal level indices 0..num_levels-1.
    """
    n = len(rater_a)
    if n == 0 or n != len(rater_b) or num_levels < 2:
        return MetricPoint(
            value=None,
            method=f"weighted_kappa_{weights}",
            warnings=("LOW_SAMPLE: Insufficient ordinal pairs or levels for weighted kappa.",),
        )

    warn_list: list[str] = []
    prev_warn = _check_prevalence([*rater_a, *rater_b], prevalence_threshold)
    if prev_warn:
        warn_list.append(prev_warn)

    obs = [[0] * num_levels for _ in range(num_levels)]
    row_tot = [0] * num_levels
    col_tot = [0] * num_levels
    for a, b in zip(rater_a, rater_b, strict=True):
        if not (0 <= a < num_levels and 0 <= b < num_levels):
            return MetricPoint(
                value=None,
                method=f"weighted_kappa_{weights}",
                warnings=("INVALID_LEVEL: Score index outside rubric level bounds.",),
            )
        obs[a][b] += 1
        row_tot[a] += 1
        col_tot[b] += 1

    span = float(num_levels - 1)
    num = 0.0
    den = 0.0
    for i in range(num_levels):
        for j in range(num_levels):
            diff = abs(i - j) / span
            w = diff if weights == "linear" else diff * diff
            o_ij = obs[i][j] / n
            e_ij = (row_tot[i] / n) * (col_tot[j] / n)
            num += w * o_ij
            den += w * e_ij

    if math.isclose(den, 0.0, abs_tol=1e-12):
        warn_list.append(
            "ZERO_VARIANCE: Expected weighted disagreement equals 0 (all scores in one level); "
            "weighted kappa is undefined."
        )
        return MetricPoint(
            value=None,
            method=f"weighted_kappa_{weights}",
            warnings=tuple(warn_list),
        )

    kappa = 1.0 - (num / den)
    return MetricPoint(
        value=float(kappa), method=f"weighted_kappa_{weights}", warnings=tuple(warn_list)
    )


def fleiss_kappa(
    rows: Sequence[Sequence[str]],
    *,
    prevalence_threshold: float = 0.85,
) -> MetricPoint:
    """
    Fleiss' kappa for k >= 3 raters rating categorical items.
    Uses balanced fixed rater count per item (`n_raters >= 2`, intended for 3+).
    """
    valid_rows = [list(r) for r in rows if len(r) >= 2]
    if not valid_rows:
        return MetricPoint(
            value=None,
            method="fleiss_kappa",
            warnings=("LOW_SAMPLE: Insufficient multi-rater items for Fleiss' kappa.",),
        )

    rater_counts = {len(r) for r in valid_rows}
    if len(rater_counts) != 1:
        return MetricPoint(
            value=None,
            method="fleiss_kappa",
            warnings=("UNBALANCED_RATERS: Varying rater counts per item for Fleiss' kappa.",),
        )

    n_items = len(valid_rows)
    n_raters = next(iter(rater_counts))
    all_labels = [lbl for row in valid_rows for lbl in row]
    categories = sorted(set(all_labels))

    warn_list: list[str] = []
    prev_warn = _check_prevalence(all_labels, prevalence_threshold)
    if prev_warn:
        warn_list.append(prev_warn)

    total_ratings = n_items * n_raters
    cat_totals = Counter(all_labels)
    p_j = {c: cat_totals[c] / total_ratings for c in categories}
    pe = sum(val * val for val in p_j.values())

    if len(categories) < 2 or math.isclose(1.0 - pe, 0.0, abs_tol=1e-12):
        warn_list.append(
            "ZERO_VARIANCE: Expected agreement Pe equals 1.0 (single category); "
            "Fleiss' kappa is undefined."
        )
        return MetricPoint(value=None, method="fleiss_kappa", warnings=tuple(warn_list))

    p_i_sum = 0.0
    denom = float(n_raters * (n_raters - 1))
    for row in valid_rows:
        cnt = Counter(row)
        sum_sq = sum(c * (c - 1) for c in cnt.values())
        p_i_sum += sum_sq / denom
    p_bar = p_i_sum / n_items

    kappa = (p_bar - pe) / (1.0 - pe)
    return MetricPoint(value=float(kappa), method="fleiss_kappa", warnings=tuple(warn_list))


def icc_pingouin(rows: Sequence[Sequence[float]]) -> tuple[MetricPoint, MetricPoint]:
    """
    Compute ICC(2,1) (two-way random, absolute agreement, single rater -> pingouin ICC(A,1))
    and ICC(3,1) (two-way mixed, consistency, single rater -> pingouin ICC(C,1)) using pingouin.
    """
    valid_rows = [[float(v) for v in r] for r in rows if len(r) >= 2]
    if len(valid_rows) < 2:
        msg = "LOW_SAMPLE: At least 2 rated items are required to compute ICC."
        return (
            MetricPoint(value=None, method="pingouin:ICC2(A,1)", warnings=(msg,)),
            MetricPoint(value=None, method="pingouin:ICC3(C,1)", warnings=(msg,)),
        )

    rater_counts = {len(r) for r in valid_rows}
    if len(rater_counts) != 1:
        msg = "UNBALANCED_RATERS: ICC requires consistent rater columns across targets."
        return (
            MetricPoint(value=None, method="pingouin:ICC2(A,1)", warnings=(msg,)),
            MetricPoint(value=None, method="pingouin:ICC3(C,1)", warnings=(msg,)),
        )

    flat_vals = [v for row in valid_rows for v in row]
    if len(set(flat_vals)) <= 1:
        msg = "ZERO_VARIANCE: All numeric ratings are identical; ICC is undefined."
        return (
            MetricPoint(value=None, method="pingouin:ICC2(A,1)", warnings=(msg,)),
            MetricPoint(value=None, method="pingouin:ICC3(C,1)", warnings=(msg,)),
        )

    records: list[dict[str, Any]] = []
    for target_idx, row in enumerate(valid_rows):
        for rater_idx, rating in enumerate(row):
            records.append(
                {
                    "target": target_idx,
                    "rater": f"R{rater_idx}",
                    "rating": rating,
                }
            )
    df = pd.DataFrame(records)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        table = pg.intraclass_corr(
            data=df,
            targets="target",
            raters="rater",
            ratings="rating",
        )

    def _extract(pg_type: str, label: str) -> MetricPoint:
        sub = table[table["Type"] == pg_type]
        if sub.empty:
            return MetricPoint(
                value=None,
                method=f"pingouin:{label}",
                warnings=(f"COMPUTATION_UNAVAILABLE: {pg_type} missing from pingouin output.",),
            )
        row = sub.iloc[0]
        raw_icc = float(row["ICC"])
        if not math.isfinite(raw_icc):
            return MetricPoint(
                value=None,
                method=f"pingouin:{label}",
                warnings=("ZERO_VARIANCE: Undefined ICC due to zero target or error variance.",),
            )
        ci_pair = row["CI95"]
        ci_low: float | None = float(ci_pair[0]) if len(ci_pair) == 2 else None
        ci_high: float | None = float(ci_pair[1]) if len(ci_pair) == 2 else None
        extra_warn: list[str] = []
        if ci_low is not None and not math.isfinite(ci_low):
            ci_low = None
        if ci_high is not None and not math.isfinite(ci_high):
            ci_high = None
        if ci_low is None or ci_high is None:
            extra_warn.append("DEGENERATE_CI: Analytic F confidence interval degenerate.")
        return MetricPoint(
            value=raw_icc,
            ci_low=ci_low,
            ci_high=ci_high,
            method=f"pingouin:{label}",
            warnings=tuple(extra_warn),
        )

    return _extract("ICC(A,1)", "ICC2(A,1)"), _extract("ICC(C,1)", "ICC3(C,1)")
