"""
Read-only aggregate analytics service (P25).

Guarantees:
1. All analytical reads execute inside an isolated `SET TRANSACTION READ ONLY`
   session with a bounded `SET LOCAL statement_timeout`.
2. Every metric uses ONE shared distinct-person suppression engine (`suppression.py`)
   including complementary suppression to prevent subtraction attacks.
3. Zero personal identifiers (names, emails, mobiles, worker/assessor IDs, free text)
   ever appear in responses or CSV/JSON exports.
4. Filter-aware results are cached in `analytics_cache` with `computed_at` and
   rate-limited `force_refresh`.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from statistics import median
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.exceptions import ForbiddenError
from app.core.rate_limit import _check_sliding_counter, get_redis_client
from app.modules.analytics.models import AnalyticsCache
from app.modules.analytics.schemas import (
    AdminAnalyticsResponse,
    AnalyticsExportSection,
    AnalyticsFilters,
    AssessorWorkloadSection,
    CommonGapItem,
    EvidenceAggregateSection,
    FunnelStageItem,
    MostCommonGapsSection,
    SuppressedBucketItem,
    SuppressedTableSummary,
    TrainingAggregateSection,
    WorkloadHistogramBucket,
)
from app.modules.analytics.suppression import (
    HARD_MIN_SMALL_CELL_THRESHOLD,
    SuppressibleCell,
    apply_complementary_suppression,
    build_merged_workload_histogram,
    csv_formula_safe,
    effective_small_cell_threshold,
    suppress_scalar,
    suppression_display,
)
from app.modules.appeals.models import WorkerAppeal
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentStatusHistory,
    Notification,
)
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.service import AuditService
from app.modules.evidence.models import Evidence
from app.modules.notifications.models import NotificationDelivery
from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
)
from app.modules.reports.models import AssessmentReport, ReportDecision
from app.modules.skillgap.models import SkillGapResult, SkillGapRun
from app.modules.training.models import TrainingEnrolment, TrainingPlan
from app.modules.users.models import Role, User
from app.modules.workers.models import WorkerProfile
from app.modules.workers.service import RequestContext

FUNNEL_ORDER = (
    "SCHEDULED",
    "IN_PROGRESS",
    "SUBMITTED_BY_ASSESSOR",
    "UNDER_REVIEW",
    "GAP_ANALYSIS_DONE",
    "AWAITING_FINAL_DECISION",
    "APPROVED",
    "REJECTED",
    "REASSESSMENT_REQUIRED",
)

METRIC_DEFINITIONS: dict[str, str] = {
    "registrations_over_time": (
        "Distinct registered WORKER users grouped by registration month (YYYY-MM), "
        "subject to distinct-person small-cell and complementary suppression."
    ),
    "trade_counts": (
        "Distinct active WORKER profiles grouped by declared trade label, "
        "with small-cell and complementary suppression."
    ),
    "qualification_counts": (
        "Distinct assessments per qualification excluding CANCELLED assignments, "
        "suppressed by distinct-worker count."
    ),
    "assessment_funnel": (
        "Distinct workers and assignments that entered each workflow status stage "
        "with stage-to-stage conversion and median hours spent in stage before transitioning."
    ),
    "competency_distribution": (
        "Approved SkillGapResult criterion outcomes grouped by Qualification NOS and status, "
        "suppressed by distinct-worker count."
    ),
    "most_common_gaps": (
        "Criteria with GAP_IDENTIFIED or PARTIALLY_DEMONSTRATED on approved gap runs, "
        "ranked by distinct worker count and shown only when distinct workers >= threshold."
    ),
    "training_summary": (
        "Distinct workers and counts for approved training plans recommended, "
        "enrolments active/started, enrolments completed, and median completion days."
    ),
    "reassessment_count": (
        "Assessments reaching REASSESSMENT_REQUIRED status, "
        "suppressed when distinct workers < threshold."
    ),
    "evidence_statistics": (
        "Evidence item counts by type and status, rejection rate percentage, processing failure "
        "rate percentage, and median processing duration in seconds."
    ),
    "assessor_workload": (
        "Histogram of open assignments (SCHEDULED, IN_PROGRESS) per active assessor. "
        "Adjacent buckets are merged whenever any non-empty bucket < threshold."
    ),
    "notification_deliveries": (
        "NotificationDelivery counts grouped by channel and status, "
        "suppressed by distinct recipient user count."
    ),
    "report_statuses": (
        "AssessmentReport counts grouped by lifecycle status, suppressed by distinct worker count."
    ),
    "decision_counts": (
        "Final ReportDecision counts grouped by outcome, suppressed by distinct worker count."
    ),
    "appeal_counts": (
        "WorkerAppeal counts grouped by status and subject_type, "
        "suppressed by distinct worker count."
    ),
}


def _to_table_summary(
    cells: list[SuppressibleCell],
    *,
    threshold: int,
    total_is_public: bool = True,
) -> SuppressedTableSummary:
    processed, safe_total, total_sup = apply_complementary_suppression(
        cells, threshold=threshold, total_is_public=total_is_public
    )
    items = [
        SuppressedBucketItem(
            key=c.key,
            label=c.label,
            count=None if c.suppressed else c.value,
            distinct_persons=None if c.suppressed else c.distinct_persons,
            suppressed=c.suppressed,
            suppression_reason=c.suppression_reason,
            display=suppression_display(threshold) if c.suppressed else str(c.value),
            extra=c.extra,
        )
        for c in processed
    ]
    return SuppressedTableSummary(
        total=safe_total,
        total_suppressed=total_sup,
        items=items,
    )


def _date_bounds(filters: AnalyticsFilters) -> tuple[datetime | None, datetime | None]:
    start_dt = (
        datetime.combine(filters.date_from, time.min, tzinfo=UTC)
        if filters.date_from is not None
        else None
    )
    end_dt = (
        datetime.combine(filters.date_to + timedelta(days=1), time.min, tzinfo=UTC)
        if filters.date_to is not None
        else None
    )
    return start_dt, end_dt


class AnalyticsService:
    """Read-only aggregate analytics and suppressed export service (ADMIN only)."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.audit = AuditService(db)

    def _effective_settings(self) -> tuple[int, int]:
        """Resolve (small_cell_threshold, cache_ttl_seconds) from system settings."""
        from app.modules.governance.models import SystemSetting

        rows = {
            row.key: row.value_json
            for row in self.db.scalars(
                select(SystemSetting).where(
                    SystemSetting.key.in_(
                        ["small_cell_threshold", "analytics_cache_ttl_seconds"]
                    )
                )
            ).all()
        }
        raw_thresh = rows.get("small_cell_threshold", {}).get("value")
        raw_ttl = rows.get("analytics_cache_ttl_seconds", {}).get("value")
        threshold = effective_small_cell_threshold(
            int(raw_thresh) if raw_thresh is not None else settings.SMALL_CELL_THRESHOLD
        )
        ttl = max(
            10,
            int(raw_ttl) if raw_ttl is not None else settings.ANALYTICS_CACHE_TTL_SECONDS,
        )
        return max(HARD_MIN_SMALL_CELL_THRESHOLD, threshold), ttl

    def _cache_key(self, filters: AnalyticsFilters, *, threshold: int) -> str:
        canonical = {
            "v": 1,
            "threshold": threshold,
            "date_from": filters.date_from.isoformat() if filters.date_from else None,
            "date_to": filters.date_to.isoformat() if filters.date_to else None,
            "trade": (filters.trade or "").strip().lower() or None,
            "qualification_id": filters.qualification_id,
            "region": (filters.region or "").strip().lower() or None,
        }
        raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
        return "analytics:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get_analytics(
        self,
        ctx: RequestContext,
        filters: AnalyticsFilters,
        *,
        force_refresh: bool = False,
    ) -> AdminAnalyticsResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins may access platform analytics.")

        threshold, ttl_seconds = self._effective_settings()
        key = self._cache_key(filters, threshold=threshold)
        now = datetime.now(UTC)

        if force_refresh:
            _check_sliding_counter(
                get_redis_client(),
                key=f"ratelimit:analytics_refresh:{ctx.user.id}",
                limit=settings.ANALYTICS_REFRESH_RATE_LIMIT_PER_MINUTE,
                path="/api/v1/admin/analytics",
                exceeded_message="Too many forced analytics refreshes. Please wait a minute.",
            )
        else:
            cached_row = self.db.scalar(
                select(AnalyticsCache).where(AnalyticsCache.key == key)
            )
            if cached_row is not None:
                computed_at = (
                    cached_row.computed_at.replace(tzinfo=UTC)
                    if cached_row.computed_at.tzinfo is None
                    else cached_row.computed_at
                )
                effective_ttl = max(10, int(cached_row.ttl_seconds or ttl_seconds))
                if (now - computed_at) < timedelta(seconds=effective_ttl):
                    resp = AdminAnalyticsResponse.model_validate(cached_row.payload)
                    resp.cache_hit = True
                    resp.generated_at = now
                    return resp

        computed = self._compute_readonly(
            filters=filters,
            threshold=threshold,
            ttl_seconds=ttl_seconds,
            now=now,
        )

        # Upsert cache outside the read-only transaction.
        existing = self.db.scalar(
            select(AnalyticsCache).where(AnalyticsCache.key == key)
        )
        payload_dict = computed.model_dump(mode="json")
        if existing is None:
            self.db.add(
                AnalyticsCache(
                    key=key,
                    payload=payload_dict,
                    computed_at=now,
                    ttl_seconds=ttl_seconds,
                )
            )
        else:
            existing.payload = payload_dict
            existing.computed_at = now
            existing.ttl_seconds = ttl_seconds
        self.db.commit()
        return computed

    def _compute_readonly(
        self,
        *,
        filters: AnalyticsFilters,
        threshold: int,
        ttl_seconds: int,
        now: datetime,
    ) -> AdminAnalyticsResponse:
        bind = self.db.get_bind()
        assert isinstance(bind, Engine) or hasattr(bind, "connect")
        ro_maker = sessionmaker(
            bind=bind,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
        timeout_ms = max(500, min(60000, int(settings.ANALYTICS_STATEMENT_TIMEOUT_MS)))
        start_dt, end_dt = _date_bounds(filters)
        trade_pat = (
            f"%{filters.trade.strip()}%"
            if filters.trade and filters.trade.strip()
            else None
        )
        region_pat = (
            f"%{filters.region.strip()}%" if filters.region and filters.region.strip() else None
        )

        with ro_maker() as ro:
            ro.execute(text("SET TRANSACTION READ ONLY"))
            ro.execute(text(f"SET LOCAL statement_timeout = {timeout_ms}"))

            # 1. Filtered Worker IDs & Registration dates
            w_stmt = (
                select(User.id, User.created_at, WorkerProfile.id, WorkerProfile.trade)
                .join(Role, User.role_id == Role.id)
                .outerjoin(WorkerProfile, WorkerProfile.user_id == User.id)
                .where(Role.name == "WORKER")
            )
            if trade_pat is not None:
                w_stmt = w_stmt.where(WorkerProfile.trade.ilike(trade_pat))
            if region_pat is not None:
                w_stmt = w_stmt.where(WorkerProfile.location.ilike(region_pat))
            if start_dt is not None:
                w_stmt = w_stmt.where(User.created_at >= start_dt)
            if end_dt is not None:
                w_stmt = w_stmt.where(User.created_at < end_dt)
            worker_rows = ro.execute(w_stmt).all()

            reg_buckets: dict[str, set[int]] = defaultdict(set)
            trade_buckets: dict[str, set[int]] = defaultdict(set)
            for uid, u_created, _wp_id, w_trade in worker_rows:
                ym = (
                    u_created.astimezone(UTC).strftime("%Y-%m")
                    if u_created.tzinfo
                    else u_created.strftime("%Y-%m")
                )
                reg_buckets[ym].add(int(uid))
                trade_label = (w_trade or "UNSPECIFIED").strip() or "UNSPECIFIED"
                trade_buckets[trade_label].add(int(uid))

            registrations_over_time = _to_table_summary(
                [
                    SuppressibleCell(
                        key=ym,
                        label=ym,
                        value=len(uids),
                        distinct_persons=len(uids),
                    )
                    for ym, uids in sorted(reg_buckets.items())
                ],
                threshold=threshold,
            )

            trade_counts = _to_table_summary(
                [
                    SuppressibleCell(
                        key=tr,
                        label=tr,
                        value=len(uids),
                        distinct_persons=len(uids),
                    )
                    for tr, uids in sorted(trade_buckets.items())
                ],
                threshold=threshold,
            )

            # 2. Filtered Assignments (excluding CANCELLED for outcome/qual aggregates)
            a_stmt = (
                select(
                    AssessmentAssignment.id,
                    AssessmentAssignment.worker_id,
                    AssessmentAssignment.qualification_id,
                    AssessmentAssignment.status,
                    Qualification.code,
                    Qualification.title,
                    WorkerProfile.user_id,
                )
                .join(Qualification, Qualification.id == AssessmentAssignment.qualification_id)
                .join(WorkerProfile, WorkerProfile.id == AssessmentAssignment.worker_id)
            )
            if filters.qualification_id is not None:
                a_stmt = a_stmt.where(
                    AssessmentAssignment.qualification_id == filters.qualification_id
                )
            if trade_pat is not None:
                a_stmt = a_stmt.where(WorkerProfile.trade.ilike(trade_pat))
            if region_pat is not None:
                a_stmt = a_stmt.where(WorkerProfile.location.ilike(region_pat))
            if start_dt is not None:
                a_stmt = a_stmt.where(AssessmentAssignment.created_at >= start_dt)
            if end_dt is not None:
                a_stmt = a_stmt.where(AssessmentAssignment.created_at < end_dt)

            assn_rows = ro.execute(a_stmt).all()
            filtered_assn_ids = [int(r[0]) for r in assn_rows]
            assn_to_worker_user: dict[int, int] = {int(r[0]): int(r[6]) for r in assn_rows}
            filtered_worker_profile_ids = list({int(r[1]) for r in assn_rows})

            qual_buckets: dict[str, tuple[str, int, set[int]]] = {}
            reassessment_assn_ids: list[int] = []
            reassessment_worker_users: set[int] = set()
            for aid, _wid, qid, status, qcode, qtitle, wuid in assn_rows:
                if status == "CANCELLED":
                    continue
                qkey = str(qid)
                prev_lbl, prev_cnt, prev_users = qual_buckets.get(
                    qkey, (f"{qcode} — {qtitle}", 0, set())
                )
                prev_users.add(int(wuid))
                qual_buckets[qkey] = (prev_lbl, prev_cnt + 1, prev_users)
                if status == "REASSESSMENT_REQUIRED":
                    reassessment_assn_ids.append(int(aid))
                    reassessment_worker_users.add(int(wuid))

            qualification_counts = _to_table_summary(
                [
                    SuppressibleCell(
                        key=qkey,
                        label=lbl,
                        value=cnt,
                        distinct_persons=len(users),
                    )
                    for qkey, (lbl, cnt, users) in sorted(
                        qual_buckets.items(), key=lambda kv: (-kv[1][1], kv[0])
                    )
                ],
                threshold=threshold,
            )

            # 3. Assessment Funnel & median hours in stage from AssessmentStatusHistory
            stage_assns: dict[str, set[int]] = defaultdict(set)
            stage_users: dict[str, set[int]] = defaultdict(set)
            stage_durations_hours: dict[str, list[float]] = defaultdict(list)

            if filtered_assn_ids:
                hist_rows = ro.execute(
                    select(
                        AssessmentStatusHistory.assignment_id,
                        AssessmentStatusHistory.from_status,
                        AssessmentStatusHistory.to_status,
                        AssessmentStatusHistory.at,
                    )
                    .where(AssessmentStatusHistory.assignment_id.in_(filtered_assn_ids))
                    .order_by(
                        AssessmentStatusHistory.assignment_id.asc(),
                        AssessmentStatusHistory.at.asc(),
                        AssessmentStatusHistory.id.asc(),
                    )
                ).all()
                by_assn_hist: dict[int, list[tuple[str | None, str, datetime]]] = defaultdict(list)
                for aid, f_st, t_st, at_dt in hist_rows:
                    by_assn_hist[int(aid)].append((f_st, str(t_st), at_dt))
                    stage_assns[str(t_st)].add(int(aid))
                    if int(aid) in assn_to_worker_user:
                        stage_users[str(t_st)].add(assn_to_worker_user[int(aid)])

                for _aid, items_h in by_assn_hist.items():
                    for idx in range(len(items_h) - 1):
                        cur_status = items_h[idx][1]
                        t0 = items_h[idx][2]
                        t1 = items_h[idx + 1][2]
                        hrs = max(0.0, (t1 - t0).total_seconds() / 3600.0)
                        stage_durations_hours[cur_status].append(hrs)

                # Include current assignments without prior status history rows
                for aid, _wid, _qid, status, _qc, _qt, wuid in assn_rows:
                    if status == "CANCELLED":
                        continue
                    stage_assns[str(status)].add(int(aid))
                    stage_users[str(status)].add(int(wuid))

            funnel_items: list[FunnelStageItem] = []
            prev_raw_count: int | None = None
            for st in FUNNEL_ORDER:
                cnt = len(stage_assns.get(st, set()))
                du = len(stage_users.get(st, set()))
                safe_cnt, is_sup, disp = suppress_scalar(
                    value=cnt, distinct_persons=du, threshold=threshold
                )
                if is_sup:
                    conv_pct = None
                    med_hrs = None
                else:
                    if prev_raw_count and prev_raw_count > 0:
                        conv_pct = round((cnt / prev_raw_count) * 100.0, 1)
                    else:
                        conv_pct = None
                    durations = stage_durations_hours.get(st, [])
                    med_hrs = (
                        round(float(median(durations)), 2)
                        if durations and du >= threshold
                        else None
                    )
                funnel_items.append(
                    FunnelStageItem(
                        status=st,
                        assignments_count=int(safe_cnt) if safe_cnt is not None else None,
                        distinct_workers=None if is_sup else du,
                        conversion_from_previous_pct=conv_pct,
                        median_hours_in_stage=med_hrs,
                        suppressed=is_sup,
                        display=disp if disp is not None else str(cnt),
                    )
                )
                prev_raw_count = cnt if cnt > 0 else prev_raw_count

            # 4. Competency Distribution & Most Common Gaps (APPROVED SkillGapRuns only)
            comp_cells_map: dict[tuple[str, str], tuple[str, int, set[int]]] = {}
            gap_criteria_map: dict[int, dict[str, Any]] = {}
            if filtered_assn_ids:
                sg_rows = ro.execute(
                    select(
                        SkillGapResult.criterion_id,
                        PerformanceCriterion.criterion_code,
                        PerformanceCriterion.description,
                        QualificationNOS.nos_code,
                        QualificationNOS.title,
                        SkillGapResult.status,
                        WorkerProfile.user_id,
                    )
                    .join(SkillGapRun, SkillGapRun.id == SkillGapResult.run_id)
                    .join(
                        PerformanceCriterion,
                        PerformanceCriterion.id == SkillGapResult.criterion_id,
                    )
                    .join(QualificationNOS, QualificationNOS.id == SkillGapResult.nos_id)
                    .join(WorkerProfile, WorkerProfile.id == SkillGapRun.worker_id)
                    .where(
                        SkillGapRun.assignment_id.in_(filtered_assn_ids),
                        SkillGapRun.status == "APPROVED",
                    )
                ).all()
                for cid, ccode, cdesc, nos_code, nos_title, g_status, wuid in sg_rows:
                    ckey = (str(nos_code), str(g_status))
                    lbl, prev_cnt, users = comp_cells_map.get(
                        ckey, (f"{nos_code} ({nos_title}) — {g_status}", 0, set())
                    )
                    users.add(int(wuid))
                    comp_cells_map[ckey] = (lbl, prev_cnt + 1, users)

                    if g_status in ("GAP_IDENTIFIED", "PARTIALLY_DEMONSTRATED"):
                        entry = gap_criteria_map.setdefault(
                            int(cid),
                            {
                                "criterion_id": int(cid),
                                "criterion_code": str(ccode),
                                "criterion_description": str(cdesc),
                                "nos_code": str(nos_code),
                                "worker_users": set(),
                                "occurrences": 0,
                            },
                        )
                        entry["worker_users"].add(int(wuid))
                        entry["occurrences"] += 1

            competency_distribution = _to_table_summary(
                [
                    SuppressibleCell(
                        key=f"{nos}::{st}",
                        label=lbl,
                        value=cnt,
                        distinct_persons=len(users),
                        extra={"nos_code": nos, "status": st},
                    )
                    for (nos, st), (lbl, cnt, users) in sorted(comp_cells_map.items())
                ],
                threshold=threshold,
            )

            common_gaps_visible: list[CommonGapItem] = []
            suppressed_gaps_cnt = 0
            for g in gap_criteria_map.values():
                du = len(g["worker_users"])
                if du < threshold:
                    suppressed_gaps_cnt += 1
                else:
                    common_gaps_visible.append(
                        CommonGapItem(
                            criterion_id=g["criterion_id"],
                            criterion_code=g["criterion_code"],
                            criterion_description=g["criterion_description"],
                            nos_code=g["nos_code"],
                            distinct_workers=du,
                            occurrences=int(g["occurrences"]),
                        )
                    )
            common_gaps_visible.sort(
                key=lambda x: (-x.distinct_workers, -x.occurrences, x.criterion_code)
            )
            most_common_gaps = MostCommonGapsSection(
                items=common_gaps_visible[:20],
                suppressed_criteria_count=suppressed_gaps_cnt,
            )

            # 5. Training Summary
            plans_rows = (
                ro.execute(
                    select(TrainingPlan.id, WorkerProfile.user_id)
                    .join(WorkerProfile, WorkerProfile.id == TrainingPlan.worker_id)
                    .where(
                        TrainingPlan.assignment_id.in_(filtered_assn_ids),
                        TrainingPlan.status == "APPROVED",
                    )
                ).all()
                if filtered_assn_ids
                else []
            )
            plans_users = {int(r[1]) for r in plans_rows}

            enrol_rows = (
                ro.execute(
                    select(
                        TrainingEnrolment.id,
                        TrainingEnrolment.status,
                        TrainingEnrolment.enrolled_at,
                        TrainingEnrolment.completed_at,
                        WorkerProfile.user_id,
                    )
                    .join(WorkerProfile, WorkerProfile.id == TrainingEnrolment.worker_id)
                    .where(TrainingEnrolment.worker_id.in_(filtered_worker_profile_ids))
                ).all()
                if filtered_worker_profile_ids
                else []
            )
            enrolled_users: set[int] = set()
            completed_users: set[int] = set()
            enrolled_cnt = 0
            completed_cnt = 0
            completion_days: list[float] = []
            for _eid, est, enr_at, comp_at, wuid in enrol_rows:
                if est in ("ENROLLED", "IN_PROGRESS", "COMPLETED", "PROVISIONAL"):
                    enrolled_cnt += 1
                    enrolled_users.add(int(wuid))
                if est == "COMPLETED":
                    completed_cnt += 1
                    completed_users.add(int(wuid))
                    if enr_at is not None and comp_at is not None:
                        completion_days.append(
                            max(0.0, (comp_at - enr_at).total_seconds() / 86400.0)
                        )

            p_val, p_sup, _ = suppress_scalar(
                value=len(plans_rows), distinct_persons=len(plans_users), threshold=threshold
            )
            e_val, e_sup, _ = suppress_scalar(
                value=enrolled_cnt, distinct_persons=len(enrolled_users), threshold=threshold
            )
            c_val, c_sup, _ = suppress_scalar(
                value=completed_cnt, distinct_persons=len(completed_users), threshold=threshold
            )
            raw_med_days = (
                round(float(median(completion_days)), 2) if completion_days else None
            )
            m_val, m_sup, _ = suppress_scalar(
                value=raw_med_days, distinct_persons=len(completed_users), threshold=threshold
            )
            training_summary = TrainingAggregateSection(
                plans_recommended=int(p_val) if p_val is not None else None,
                plans_suppressed=p_sup,
                enrolments_active_or_started=int(e_val) if e_val is not None else None,
                enrolments_started_suppressed=e_sup,
                enrolments_completed=int(c_val) if c_val is not None else None,
                enrolments_completed_suppressed=c_sup,
                median_completion_days=float(m_val) if m_val is not None else None,
                median_suppressed=m_sup,
                distinct_workers_recommended=None if p_sup else len(plans_users),
                distinct_workers_enrolled=None if e_sup else len(enrolled_users),
                distinct_workers_completed=None if c_sup else len(completed_users),
            )

            # 6. Reassessment count
            re_val, re_sup, re_disp = suppress_scalar(
                value=len(reassessment_assn_ids),
                distinct_persons=len(reassessment_worker_users),
                threshold=threshold,
            )

            # 7. Evidence Statistics
            ev_rows = (
                ro.execute(
                    select(
                        Evidence.type,
                        Evidence.status,
                        Evidence.created_at,
                        Evidence.processed_at,
                        WorkerProfile.user_id,
                    )
                    .join(WorkerProfile, WorkerProfile.id == Evidence.worker_id)
                    .where(Evidence.assignment_id.in_(filtered_assn_ids))
                ).all()
                if filtered_assn_ids
                else []
            )
            ev_buckets: dict[tuple[str, str], tuple[int, set[int]]] = {}
            ev_all_users: set[int] = set()
            ev_decided_cnt = 0
            ev_rejected_cnt = 0
            ev_failed_cnt = 0
            ev_proc_secs: list[float] = []
            for etype, est, e_created, e_proc, wuid in ev_rows:
                wuid_i = int(wuid)
                ev_all_users.add(wuid_i)
                prev_c, prev_u = ev_buckets.get((str(etype), str(est)), (0, set()))
                prev_u.add(wuid_i)
                ev_buckets[(str(etype), str(est))] = (prev_c + 1, prev_u)
                if est in ("VERIFIED", "REJECTED"):
                    ev_decided_cnt += 1
                    if est == "REJECTED":
                        ev_rejected_cnt += 1
                if est in ("PROCESSING_FAILED", "UPLOAD_FAILED"):
                    ev_failed_cnt += 1
                if e_proc is not None and e_created is not None:
                    ev_proc_secs.append(max(0.0, (e_proc - e_created).total_seconds()))

            ev_summary = _to_table_summary(
                [
                    SuppressibleCell(
                        key=f"{et}::{es}",
                        label=f"{et} — {es}",
                        value=cnt,
                        distinct_persons=len(users),
                        extra={"type": et, "status": es},
                    )
                    for (et, es), (cnt, users) in sorted(ev_buckets.items())
                ],
                threshold=threshold,
            )
            rej_pct_raw = (
                round((ev_rejected_cnt / ev_decided_cnt) * 100.0, 1)
                if ev_decided_cnt > 0
                else 0.0
            )
            fail_pct_raw = (
                round((ev_failed_cnt / len(ev_rows)) * 100.0, 1) if ev_rows else 0.0
            )
            med_proc_raw = (
                round(float(median(ev_proc_secs)), 2) if ev_proc_secs else None
            )
            rej_val, rej_sup, _ = suppress_scalar(
                value=rej_pct_raw, distinct_persons=len(ev_all_users), threshold=threshold
            )
            fail_val, fail_sup, _ = suppress_scalar(
                value=fail_pct_raw, distinct_persons=len(ev_all_users), threshold=threshold
            )
            mproc_val, mproc_sup, _ = suppress_scalar(
                value=med_proc_raw, distinct_persons=len(ev_all_users), threshold=threshold
            )
            evidence_statistics = EvidenceAggregateSection(
                by_type_and_status=ev_summary,
                rejection_rate_pct=float(rej_val) if rej_val is not None else None,
                rejection_rate_suppressed=rej_sup,
                processing_failure_rate_pct=(
                    float(fail_val) if fail_val is not None else None
                ),
                processing_failure_rate_suppressed=fail_sup,
                median_processing_seconds=(
                    float(mproc_val) if mproc_val is not None else None
                ),
                median_processing_suppressed=mproc_sup,
            )

            # 8. Assessor Workload (aggregate merged histogram, zero assessor identities)
            active_assessor_ids = [
                int(aid)
                for aid in ro.scalars(
                    select(AssessorProfile.id).where(AssessorProfile.active.is_(True))
                ).all()
            ]
            open_rows = ro.execute(
                select(
                    AssessmentAssignment.assessor_id,
                    func.count(AssessmentAssignment.id),
                )
                .where(AssessmentAssignment.status.in_(("SCHEDULED", "IN_PROGRESS")))
                .group_by(AssessmentAssignment.assessor_id)
            ).all()
            open_by_assessor = {int(aid): int(c) for aid, c in open_rows if aid is not None}
            counts_list = [open_by_assessor.get(aid, 0) for aid in active_assessor_ids]
            w_bins, w_sup, w_total = build_merged_workload_histogram(
                counts_list, threshold=threshold
            )
            assessor_workload = AssessorWorkloadSection(
                buckets=[WorkloadHistogramBucket(**b) for b in w_bins],
                suppressed=w_sup,
                total_active_assessors=None if w_sup else w_total,
            )

            # 9. Notification Deliveries (by channel & status, distinct users)
            nd_stmt = select(
                NotificationDelivery.channel,
                NotificationDelivery.status,
                Notification.user_id,
            ).join(Notification, Notification.id == NotificationDelivery.notification_id)
            if start_dt is not None:
                nd_stmt = nd_stmt.where(NotificationDelivery.queued_at >= start_dt)
            if end_dt is not None:
                nd_stmt = nd_stmt.where(NotificationDelivery.queued_at < end_dt)
            nd_rows = ro.execute(nd_stmt).all()
            nd_buckets: dict[tuple[str, str], tuple[int, set[int]]] = {}
            for ch, st, uid in nd_rows:
                prev_c, prev_u = nd_buckets.get((str(ch), str(st)), (0, set()))
                prev_u.add(int(uid))
                nd_buckets[(str(ch), str(st))] = (prev_c + 1, prev_u)
            notification_deliveries = _to_table_summary(
                [
                    SuppressibleCell(
                        key=f"{ch}::{st}",
                        label=f"{ch} — {st}",
                        value=cnt,
                        distinct_persons=len(users),
                        extra={"channel": ch, "status": st},
                    )
                    for (ch, st), (cnt, users) in sorted(nd_buckets.items())
                ],
                threshold=threshold,
            )

            # 10. Report statuses & Final decision counts
            rep_rows = (
                ro.execute(
                    select(AssessmentReport.status, WorkerProfile.user_id)
                    .join(
                        AssessmentAssignment,
                        AssessmentAssignment.id == AssessmentReport.assignment_id,
                    )
                    .join(WorkerProfile, WorkerProfile.id == AssessmentAssignment.worker_id)
                    .where(AssessmentReport.assignment_id.in_(filtered_assn_ids))
                ).all()
                if filtered_assn_ids
                else []
            )
            rep_buckets: dict[str, tuple[int, set[int]]] = {}
            for rst, wuid in rep_rows:
                prev_c, prev_u = rep_buckets.get(str(rst), (0, set()))
                prev_u.add(int(wuid))
                rep_buckets[str(rst)] = (prev_c + 1, prev_u)
            report_statuses = _to_table_summary(
                [
                    SuppressibleCell(
                        key=rst,
                        label=rst,
                        value=cnt,
                        distinct_persons=len(users),
                    )
                    for rst, (cnt, users) in sorted(rep_buckets.items())
                ],
                threshold=threshold,
            )

            dec_rows = (
                ro.execute(
                    select(ReportDecision.decision, WorkerProfile.user_id)
                    .join(
                        AssessmentAssignment,
                        AssessmentAssignment.id == ReportDecision.assignment_id,
                    )
                    .join(WorkerProfile, WorkerProfile.id == AssessmentAssignment.worker_id)
                    .where(ReportDecision.assignment_id.in_(filtered_assn_ids))
                ).all()
                if filtered_assn_ids
                else []
            )
            dec_buckets: dict[str, tuple[int, set[int]]] = {}
            for dec, wuid in dec_rows:
                prev_c, prev_u = dec_buckets.get(str(dec), (0, set()))
                prev_u.add(int(wuid))
                dec_buckets[str(dec)] = (prev_c + 1, prev_u)
            decision_counts = _to_table_summary(
                [
                    SuppressibleCell(
                        key=dec,
                        label=dec,
                        value=cnt,
                        distinct_persons=len(users),
                    )
                    for dec, (cnt, users) in sorted(dec_buckets.items())
                ],
                threshold=threshold,
            )

            # 11. Appeals counts
            ap_rows = (
                ro.execute(
                    select(
                        WorkerAppeal.status,
                        WorkerAppeal.subject_type,
                        WorkerProfile.user_id,
                    )
                    .join(WorkerProfile, WorkerProfile.id == WorkerAppeal.worker_id)
                    .where(WorkerAppeal.assignment_id.in_(filtered_assn_ids))
                ).all()
                if filtered_assn_ids
                else []
            )
            ap_buckets: dict[tuple[str, str], tuple[int, set[int]]] = {}
            for ast, stype, wuid in ap_rows:
                prev_c, prev_u = ap_buckets.get((str(ast), str(stype)), (0, set()))
                prev_u.add(int(wuid))
                ap_buckets[(str(ast), str(stype))] = (prev_c + 1, prev_u)
            appeal_counts = _to_table_summary(
                [
                    SuppressibleCell(
                        key=f"{ast}::{stype}",
                        label=f"{stype} — {ast}",
                        value=cnt,
                        distinct_persons=len(users),
                        extra={"status": ast, "subject_type": stype},
                    )
                    for (ast, stype), (cnt, users) in sorted(ap_buckets.items())
                ],
                threshold=threshold,
            )

        return AdminAnalyticsResponse(
            generated_at=now,
            computed_at=now,
            cache_hit=False,
            cache_ttl_seconds=ttl_seconds,
            suppression_threshold=threshold,
            filters=filters,
            metric_definitions=dict(METRIC_DEFINITIONS),
            registrations_over_time=registrations_over_time,
            trade_counts=trade_counts,
            qualification_counts=qualification_counts,
            assessment_funnel=funnel_items,
            competency_distribution=competency_distribution,
            most_common_gaps=most_common_gaps,
            training_summary=training_summary,
            reassessment_count=int(re_val) if re_val is not None else None,
            reassessment_suppressed=re_sup,
            reassessment_display=re_disp
            if re_disp is not None
            else str(len(reassessment_assn_ids)),
            evidence_statistics=evidence_statistics,
            assessor_workload=assessor_workload,
            notification_deliveries=notification_deliveries,
            report_statuses=report_statuses,
            decision_counts=decision_counts,
            appeal_counts=appeal_counts,
        )

    def export_analytics(
        self,
        ctx: RequestContext,
        filters: AnalyticsFilters,
        *,
        fmt: str = "csv",
        section: AnalyticsExportSection = "all",
    ) -> tuple[str, str]:
        """Export suppressed aggregate tables as CSV or JSON and audit the export."""
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins may export platform analytics.")

        data = self.get_analytics(ctx, filters, force_refresh=False)
        threshold = data.suppression_threshold
        sup_text = suppression_display(threshold)

        table_rows: list[list[str]] = []

        def _append_summary(sec_name: str, summary: SuppressedTableSummary) -> None:
            for item in summary.items:
                table_rows.append(
                    [
                        sec_name,
                        item.key,
                        item.label,
                        sup_text if item.suppressed else str(item.count or 0),
                        sup_text if item.suppressed else str(item.distinct_persons or 0),
                        "YES" if item.suppressed else "NO",
                        item.suppression_reason or "",
                    ]
                )
            table_rows.append(
                [
                    sec_name,
                    "__TOTAL__",
                    "Total",
                    sup_text if summary.total_suppressed else str(summary.total or 0),
                    "",
                    "YES" if summary.total_suppressed else "NO",
                    "COMPLEMENTARY_OR_SINGLE_CELL" if summary.total_suppressed else "",
                ]
            )

        def _include(name: str) -> bool:
            return section in ("all", name)

        if _include("registrations"):
            _append_summary("registrations_over_time", data.registrations_over_time)
        if _include("trades"):
            _append_summary("trade_counts", data.trade_counts)
        if _include("qualifications"):
            _append_summary("qualification_counts", data.qualification_counts)
        if _include("funnel"):
            for fs in data.assessment_funnel:
                table_rows.append(
                    [
                        "assessment_funnel",
                        fs.status,
                        fs.status,
                        fs.display,
                        sup_text if fs.suppressed else str(fs.distinct_workers or 0),
                        "YES" if fs.suppressed else "NO",
                        "",
                    ]
                )
        if _include("competency"):
            _append_summary("competency_distribution", data.competency_distribution)
        if _include("gaps"):
            for g in data.most_common_gaps.items:
                table_rows.append(
                    [
                        "most_common_gaps",
                        g.criterion_code,
                        f"{g.nos_code}: {g.criterion_description}",
                        str(g.occurrences),
                        str(g.distinct_workers),
                        "NO",
                        "",
                    ]
                )
        if _include("training"):
            ts = data.training_summary
            table_rows.extend(
                [
                    [
                        "training_summary",
                        "plans_recommended",
                        "Approved plans recommended",
                        sup_text if ts.plans_suppressed else str(ts.plans_recommended or 0),
                        sup_text
                        if ts.plans_suppressed
                        else str(ts.distinct_workers_recommended or 0),
                        "YES" if ts.plans_suppressed else "NO",
                        "",
                    ],
                    [
                        "training_summary",
                        "enrolments_completed",
                        "Completed enrolments",
                        sup_text
                        if ts.enrolments_completed_suppressed
                        else str(ts.enrolments_completed or 0),
                        sup_text
                        if ts.enrolments_completed_suppressed
                        else str(ts.distinct_workers_completed or 0),
                        "YES" if ts.enrolments_completed_suppressed else "NO",
                        "",
                    ],
                ]
            )
        if _include("evidence"):
            _append_summary("evidence_by_type_status", data.evidence_statistics.by_type_and_status)
        if _include("workload"):
            for b in data.assessor_workload.buckets:
                table_rows.append(
                    [
                        "assessor_workload",
                        b.bucket_label,
                        f"Open assignments {b.bucket_label}",
                        b.display,
                        b.display,
                        "YES" if b.suppressed else "NO",
                        "",
                    ]
                )
        if _include("notifications"):
            _append_summary("notification_deliveries", data.notification_deliveries)
        if _include("reports"):
            _append_summary("report_statuses", data.report_statuses)
            _append_summary("decision_counts", data.decision_counts)
        if _include("appeals"):
            _append_summary("appeal_counts", data.appeal_counts)

        self.audit.log(
            actor_id=ctx.user.id,
            action="ADMIN_ANALYTICS_EXPORTED",
            entity="analytics_export",
            entity_id=None,
            old=None,
            new={
                "format": fmt,
                "section": section,
                "suppression_threshold": threshold,
                "filters": filters.model_dump(mode="json"),
                "exported_rows": len(table_rows),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        if fmt.lower() == "json":
            payload = {
                "exported_at": datetime.now(UTC).isoformat(),
                "computed_at": data.computed_at.isoformat(),
                "suppression_threshold": threshold,
                "filters": filters.model_dump(mode="json"),
                "section": section,
                "metric_definitions": data.metric_definitions,
                "rows": [
                    {
                        "section": r[0],
                        "key": r[1],
                        "label": r[2],
                        "count": r[3],
                        "distinct_persons": r[4],
                        "suppressed": r[5],
                        "suppression_reason": r[6],
                    }
                    for r in table_rows
                ],
            }
            return json.dumps(payload, indent=2), "application/json"

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "section",
                "key",
                "label",
                "count",
                "distinct_persons",
                "suppressed",
                "suppression_reason",
            ]
        )
        for row in table_rows:
            writer.writerow([csv_formula_safe(cell) for cell in row])
        return buf.getvalue(), "text/csv; charset=utf-8"
