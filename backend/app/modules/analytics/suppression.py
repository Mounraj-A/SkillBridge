"""
Shared small-cell suppression helpers for P25 analytics, dashboards, and exports.

Override 1 invariants:
1. ONE shared suppression rule based on distinct-person count (never raw row count).
2. Complementary suppression protects against subtraction attacks on public totals.
3. Applied uniformly to counts, rates, medians, most-common-gaps, and exports.
4. Assessor workload histograms merge adjacent buckets when any non-empty bucket < N.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

HARD_MIN_SMALL_CELL_THRESHOLD = 3


def effective_small_cell_threshold(configured: int | None) -> int:
    """Enforce the code-level hard minimum threshold of 3."""
    val = int(configured) if configured is not None else 5
    return max(HARD_MIN_SMALL_CELL_THRESHOLD, val)


def suppression_display(threshold: int) -> str:
    return f"fewer than {threshold}"


def suppress_scalar(
    *,
    value: float | int | None,
    distinct_persons: int,
    threshold: int,
) -> tuple[float | int | None, bool, str | None]:
    """Suppress a scalar metric (count, median, or rate) when 0 < distinct_persons < threshold."""
    if value is None:
        return None, False, None
    if 0 < distinct_persons < threshold:
        return None, True, suppression_display(threshold)
    return value, False, None


@dataclass
class SuppressibleCell:
    key: str
    label: str
    value: int
    distinct_persons: int
    suppressed: bool = False
    suppression_reason: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def apply_complementary_suppression(
    cells: list[SuppressibleCell],
    *,
    threshold: int,
    total_is_public: bool = True,
) -> tuple[list[SuppressibleCell], int | None, bool]:
    """
    Apply primary suppression (0 < distinct_persons < threshold) and complementary
    suppression to defeat subtraction attacks against public row/table totals.

    Returns (processed_cells, safe_total, total_suppressed).
    """
    out = [
        SuppressibleCell(
            key=c.key,
            label=c.label,
            value=c.value,
            distinct_persons=c.distinct_persons,
            suppressed=c.suppressed,
            suppression_reason=c.suppression_reason,
            extra=dict(c.extra),
        )
        for c in cells
    ]

    for c in out:
        if 0 < c.distinct_persons < threshold:
            c.suppressed = True
            c.suppression_reason = "SMALL_CELL"

    raw_total = sum(c.value for c in out)
    suppressed_cells = [c for c in out if c.suppressed]
    total_suppressed = False

    if total_is_public and len(suppressed_cells) == 1:
        candidates = [
            c
            for c in out
            if not c.suppressed and (c.distinct_persons > 0 or c.value > 0)
        ]
        if candidates:
            partner = min(candidates, key=lambda c: (c.distinct_persons, c.value, c.key))
            partner.suppressed = True
            partner.suppression_reason = "COMPLEMENTARY_SUPPRESSION"
        else:
            # Only 1 non-zero group exists: total itself would disclose its value.
            total_suppressed = True

    return out, (None if total_suppressed else raw_total), total_suppressed


@dataclass
class _WorkloadBin:
    low: int
    high: int | None
    count: int

    def label(self) -> str:
        if self.high is None:
            return f"{self.low}+"
        if self.low == self.high:
            return str(self.low)
        return f"{self.low}-{self.high}"


def build_merged_workload_histogram(
    assessor_open_counts: list[int],
    *,
    threshold: int,
) -> tuple[list[dict[str, Any]], bool, int]:
    """
    Build an aggregate assessor open-assignment histogram where every non-empty
    bucket contains at least ``threshold`` distinct assessors (merging adjacent
    buckets when needed, or suppressing the whole distribution if total < threshold).
    """
    total_assessors = len(assessor_open_counts)
    if total_assessors == 0:
        return [], False, 0

    if total_assessors < threshold:
        return (
            [
                {
                    "bucket_label": "all",
                    "assessor_count": None,
                    "suppressed": True,
                    "display": suppression_display(threshold),
                }
            ],
            True,
            total_assessors,
        )

    bins: list[_WorkloadBin] = [
        _WorkloadBin(0, 0, sum(1 for x in assessor_open_counts if x == 0)),
        _WorkloadBin(1, 2, sum(1 for x in assessor_open_counts if 1 <= x <= 2)),
        _WorkloadBin(3, 5, sum(1 for x in assessor_open_counts if 3 <= x <= 5)),
        _WorkloadBin(6, None, sum(1 for x in assessor_open_counts if x >= 6)),
    ]

    # Iteratively merge any non-empty bin with 0 < count < threshold into an adjacent bin.
    while len(bins) > 1:
        small_indices = [i for i, b in enumerate(bins) if 0 < b.count < threshold]
        if not small_indices:
            break
        idx = small_indices[0]
        if idx == 0:
            neighbor = 1
        elif idx == len(bins) - 1:
            neighbor = idx - 1
        else:
            left_cnt = bins[idx - 1].count
            right_cnt = bins[idx + 1].count
            # Prefer merging into non-empty smaller neighbor (or right if left empty).
            if left_cnt == 0 and right_cnt > 0:
                neighbor = idx + 1
            elif right_cnt == 0 and left_cnt > 0:
                neighbor = idx - 1
            else:
                neighbor = idx - 1 if left_cnt <= right_cnt else idx + 1

        lo_idx, hi_idx = min(idx, neighbor), max(idx, neighbor)
        merged = _WorkloadBin(
            low=bins[lo_idx].low,
            high=bins[hi_idx].high,
            count=bins[lo_idx].count + bins[hi_idx].count,
        )
        bins[lo_idx : hi_idx + 1] = [merged]

    result = [
        {
            "bucket_label": b.label(),
            "assessor_count": b.count,
            "suppressed": False,
            "display": str(b.count),
        }
        for b in bins
        if b.count > 0
    ]
    return result, False, total_assessors


def csv_formula_safe(val: Any) -> str:
    """Neutralize spreadsheet formula characters before CSV serialization."""
    s = "" if val is None else str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s
