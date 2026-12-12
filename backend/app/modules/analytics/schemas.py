"""Pydantic schemas for P25 read-only aggregate analytics and exports."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class AnalyticsFilters(BaseModel):
    date_from: date | None = None
    date_to: date | None = None
    trade: str | None = None
    qualification_id: int | None = None
    region: str | None = None


class SuppressedBucketItem(BaseModel):
    key: str
    label: str
    count: int | None = None
    distinct_persons: int | None = None
    suppressed: bool = False
    suppression_reason: str | None = None
    display: str
    extra: dict[str, Any] = Field(default_factory=dict)


class SuppressedTableSummary(BaseModel):
    total: int | None = None
    total_suppressed: bool = False
    items: list[SuppressedBucketItem]


class FunnelStageItem(BaseModel):
    status: str
    assignments_count: int | None = None
    distinct_workers: int | None = None
    conversion_from_previous_pct: float | None = None
    median_hours_in_stage: float | None = None
    suppressed: bool = False
    display: str


class CommonGapItem(BaseModel):
    criterion_id: int
    criterion_code: str
    criterion_description: str
    nos_code: str
    distinct_workers: int
    occurrences: int


class MostCommonGapsSection(BaseModel):
    items: list[CommonGapItem]
    suppressed_criteria_count: int = 0


class TrainingAggregateSection(BaseModel):
    plans_recommended: int | None = None
    plans_suppressed: bool = False
    enrolments_active_or_started: int | None = None
    enrolments_started_suppressed: bool = False
    enrolments_completed: int | None = None
    enrolments_completed_suppressed: bool = False
    median_completion_days: float | None = None
    median_suppressed: bool = False
    distinct_workers_recommended: int | None = None
    distinct_workers_enrolled: int | None = None
    distinct_workers_completed: int | None = None


class EvidenceAggregateSection(BaseModel):
    by_type_and_status: SuppressedTableSummary
    rejection_rate_pct: float | None = None
    rejection_rate_suppressed: bool = False
    processing_failure_rate_pct: float | None = None
    processing_failure_rate_suppressed: bool = False
    median_processing_seconds: float | None = None
    median_processing_suppressed: bool = False


class WorkloadHistogramBucket(BaseModel):
    bucket_label: str
    assessor_count: int | None = None
    suppressed: bool = False
    display: str


class AssessorWorkloadSection(BaseModel):
    buckets: list[WorkloadHistogramBucket]
    suppressed: bool = False
    total_active_assessors: int | None = None


class AdminAnalyticsResponse(BaseModel):
    generated_at: datetime
    computed_at: datetime
    cache_hit: bool
    cache_ttl_seconds: int
    suppression_threshold: int
    filters: AnalyticsFilters
    metric_definitions: dict[str, str]
    registrations_over_time: SuppressedTableSummary
    trade_counts: SuppressedTableSummary
    qualification_counts: SuppressedTableSummary
    assessment_funnel: list[FunnelStageItem]
    competency_distribution: SuppressedTableSummary
    most_common_gaps: MostCommonGapsSection
    training_summary: TrainingAggregateSection
    reassessment_count: int | None = None
    reassessment_suppressed: bool = False
    reassessment_display: str = "0"
    evidence_statistics: EvidenceAggregateSection
    assessor_workload: AssessorWorkloadSection
    notification_deliveries: SuppressedTableSummary
    report_statuses: SuppressedTableSummary
    decision_counts: SuppressedTableSummary
    appeal_counts: SuppressedTableSummary


AnalyticsExportSection = Literal[
    "all",
    "registrations",
    "trades",
    "qualifications",
    "funnel",
    "competency",
    "gaps",
    "training",
    "evidence",
    "workload",
    "notifications",
    "reports",
    "appeals",
]
