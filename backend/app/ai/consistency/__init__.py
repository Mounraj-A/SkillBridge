"""
Pure, deterministic statistical engine for assessor consistency analysis (P20).

Guarantees:
- Zero database access, zero network calls, zero AI/ML, zero p-values.
- Uses `pingouin.intraclass_corr` as primary ICC implementation (`ICC(A,1)` = ICC2,
  `ICC(C,1)` = ICC3, single rater).
- Never pools across distinct criterion scoring types (`NUMERIC_DISCRETE`,
  `NUMERIC_CONTINUOUS`, `CATEGORICAL`, `PASS_FAIL`).
- Excludes `NOT_ASSESSED`, `VOIDED`, `EXCLUDED`, and `THIRD_ADJUDICATOR` values.
- Cluster-bootstraps kappa and condition differences by `assignment_id` (not criterion).
"""

from app.ai.consistency.engine import (
    CONSISTENCY_ENGINE_VERSION,
    BucketMetrics,
    ConditionComparison,
    ConsistencyAnalysisOutput,
    ConsistencyConfig,
    DisputedCriterionSummary,
    MetricEstimate,
    RatingObservation,
    RubricAmbiguityItem,
    analyze_consistency,
    compute_consistency_fingerprint,
)
from app.ai.consistency.metrics import (
    MetricPoint,
    allocate_condition,
    cohen_kappa,
    exact_agreement_rate,
    fleiss_kappa,
    icc_pingouin,
    mean_absolute_difference,
    weighted_kappa,
)

__all__ = [
    "CONSISTENCY_ENGINE_VERSION",
    "BucketMetrics",
    "ConditionComparison",
    "ConsistencyAnalysisOutput",
    "ConsistencyConfig",
    "DisputedCriterionSummary",
    "MetricEstimate",
    "MetricPoint",
    "RatingObservation",
    "RubricAmbiguityItem",
    "allocate_condition",
    "analyze_consistency",
    "cohen_kappa",
    "compute_consistency_fingerprint",
    "exact_agreement_rate",
    "fleiss_kappa",
    "icc_pingouin",
    "mean_absolute_difference",
    "weighted_kappa",
]
