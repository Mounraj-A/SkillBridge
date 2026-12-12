import { BarChart3, Download, HelpCircle, RefreshCw, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  type AnalyticsFilters,
  type SuppressedTableSummary,
  downloadAnalyticsExport,
  useAdminAnalyticsQuery,
  useAdminIntegrityFlagsAnalyticsQuery,
} from "./api";

function BarVisualAndTable({
  title,
  summary,
  suppressionLabel,
}: {
  title: string;
  summary: SuppressedTableSummary;
  suppressionLabel: string;
}) {
  const maxVal = Math.max(
    1,
    ...summary.items.map((i) => (i.suppressed ? 0 : (i.count ?? 0))),
  );

  return (
    <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-bold text-slate-900">{title}</h2>
        <span className="text-xs font-semibold text-slate-600">
          Total: {summary.total_suppressed ? suppressionLabel : (summary.total ?? 0)}
        </span>
      </div>

      {summary.items.length === 0 ? (
        <p className="mt-3 text-sm text-slate-500">No records in selected filter window.</p>
      ) : (
        <>
          {/* Accessible SVG bar visual with tabular fallback below */}
          <div className="mt-3 space-y-2" role="img" aria-label={`${title} bar chart`}>
            {summary.items.slice(0, 12).map((item) => {
              const pct = item.suppressed
                ? 0
                : Math.round(((item.count ?? 0) / maxVal) * 100);
              return (
                <div key={item.key} className="space-y-1">
                  <div className="flex justify-between text-xs text-slate-700">
                    <span className="truncate pr-2 font-medium">{item.label}</span>
                    <span className="font-mono font-semibold">
                      {item.suppressed ? item.display : item.count}
                    </span>
                  </div>
                  <svg className="h-2.5 w-full overflow-hidden rounded bg-slate-100" aria-hidden="true">
                    <rect
                      x="0"
                      y="0"
                      width={`${item.suppressed ? 0 : Math.max(2, pct)}%`}
                      height="100%"
                      className="fill-brand-600"
                    />
                  </svg>
                </div>
              );
            })}
          </div>

          <div className="mt-4 overflow-x-auto">
            <table className="min-w-full text-left text-xs text-slate-700">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500">
                  <th className="py-1.5 pr-3">Group</th>
                  <th className="py-1.5 pr-3">Count</th>
                  <th className="py-1.5">Distinct People</th>
                </tr>
              </thead>
              <tbody>
                {summary.items.map((item) => (
                  <tr key={item.key} className="border-b border-slate-100">
                    <td className="py-1.5 pr-3 font-medium">{item.label}</td>
                    <td className="py-1.5 pr-3 font-mono">{item.display}</td>
                    <td className="py-1.5 font-mono">
                      {item.suppressed ? item.display : (item.distinct_persons ?? 0)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </article>
  );
}

export function AdminAnalyticsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [trade, setTrade] = useState("");
  const [region, setRegion] = useState("");
  const [qualId, setQualId] = useState("");
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [showDefs, setShowDefs] = useState(false);

  const filters: AnalyticsFilters = {
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
    trade: trade.trim() || undefined,
    region: region.trim() || undefined,
    qualification_id: qualId ? Number(qualId) : undefined,
  };

  const query = useAdminAnalyticsQuery(filters, refreshNonce);
  const integrityAggQuery = useAdminIntegrityFlagsAnalyticsQuery();

  const handleExport = async (fmt: "csv" | "json") => {
    try {
      await downloadAnalyticsExport(filters, fmt, "all");
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  if (query.isLoading) return <LoadingState />;
  if (query.error || !query.data) {
    const mapped = query.error ? mapApiError(query.error) : null;
    return (
      <ErrorState
        message={mapped?.backendMessage || mapped?.message || t("common.errorTitle")}
        onRetry={() => void query.refetch()}
      />
    );
  }

  const d = query.data;
  const supText = `fewer than ${d.suppression_threshold}`;

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <BarChart3 className="h-6 w-6 text-brand-600" aria-hidden="true" />
              {t("governance.analytics.title")}
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {t("governance.analytics.subtitle")}
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-600">
              <StatusChip
                label={
                  d.cache_hit
                    ? `Cached (${d.cache_ttl_seconds}s TTL)`
                    : "Live read-only snapshot"
                }
                tone="info"
              />
              <span>
                Computed: {new Date(d.computed_at).toLocaleString()}
              </span>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <Button
              variant="secondary"
              onClick={() => setShowDefs((v) => !v)}
              className="min-h-[44px]"
            >
              <HelpCircle className="h-4 w-4" aria-hidden="true" />
              {t("governance.analytics.definitionsBtn")}
            </Button>
            <Button
              variant="secondary"
              onClick={() => setRefreshNonce((n) => n + 1)}
              className="min-h-[44px]"
            >
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
              {t("governance.analytics.refreshBtn")}
            </Button>
            <Button
              variant="secondary"
              onClick={() => void handleExport("csv")}
              className="min-h-[44px]"
            >
              <Download className="h-4 w-4" aria-hidden="true" />
              CSV
            </Button>
            <Button
              variant="secondary"
              onClick={() => void handleExport("json")}
              className="min-h-[44px]"
            >
              <Download className="h-4 w-4" aria-hidden="true" />
              JSON
            </Button>
          </div>
        </div>

        <div
          role="note"
          className="mt-4 flex items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs font-medium text-amber-900"
        >
          <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden="true" />
          {t("governance.analytics.suppressionBanner", {
            threshold: d.suppression_threshold,
          })}
        </div>

        {showDefs && (
          <div className="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-4">
            <h2 className="text-sm font-bold text-slate-900">
              {t("governance.analytics.definitionsTitle")}
            </h2>
            <dl className="mt-2 grid gap-2 text-xs text-slate-700 md:grid-cols-2">
              {Object.entries(d.metric_definitions).map(([k, desc]) => (
                <div key={k} className="rounded-lg bg-white p-2.5 border border-slate-200">
                  <dt className="font-mono font-semibold text-slate-900">{k}</dt>
                  <dd className="mt-0.5 text-slate-600">{desc}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}

        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <label className="text-xs font-medium text-slate-700">
            Date from
            <input
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="mt-1 block min-h-[44px] w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </label>
          <label className="text-xs font-medium text-slate-700">
            Date to
            <input
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="mt-1 block min-h-[44px] w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </label>
          <label className="text-xs font-medium text-slate-700">
            Trade
            <input
              type="text"
              value={trade}
              onChange={(e) => setTrade(e.target.value)}
              placeholder="e.g. Tailoring"
              className="mt-1 block min-h-[44px] w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </label>
          <label className="text-xs font-medium text-slate-700">
            Region
            <input
              type="text"
              value={region}
              onChange={(e) => setRegion(e.target.value)}
              placeholder="e.g. Chennai"
              className="mt-1 block min-h-[44px] w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </label>
          <label className="text-xs font-medium text-slate-700">
            Qualification ID
            <input
              type="number"
              min={1}
              value={qualId}
              onChange={(e) => setQualId(e.target.value)}
              placeholder="All"
              className="mt-1 block min-h-[44px] w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </label>
        </div>
      </section>

      {/* Assessment Funnel & Reassessments / Training KPI row */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-bold text-slate-900">
            {t("governance.analytics.funnelTitle")}
          </h2>
          <span className="text-xs font-semibold text-slate-600">
            Reassessments:{" "}
            {d.reassessment_suppressed ? supText : d.reassessment_display}
          </span>
        </div>
        <div className="mt-3 overflow-x-auto">
          <table className="min-w-full text-left text-xs text-slate-700">
            <thead>
              <tr className="border-b border-slate-200 text-slate-500">
                <th className="py-2 pr-3">Stage</th>
                <th className="py-2 pr-3">Assignments</th>
                <th className="py-2 pr-3">Distinct Workers</th>
                <th className="py-2 pr-3">Conversion</th>
                <th className="py-2">Median Hours</th>
              </tr>
            </thead>
            <tbody>
              {d.assessment_funnel.map((st) => (
                <tr key={st.status} className="border-b border-slate-100">
                  <td className="py-2 pr-3 font-mono font-semibold">{st.status}</td>
                  <td className="py-2 pr-3">{st.display}</td>
                  <td className="py-2 pr-3">
                    {st.suppressed ? supText : (st.distinct_workers ?? 0)}
                  </td>
                  <td className="py-2 pr-3">
                    {st.suppressed || st.conversion_from_previous_pct === null
                      ? "—"
                      : `${st.conversion_from_previous_pct}%`}
                  </td>
                  <td className="py-2">
                    {st.suppressed || st.median_hours_in_stage === null
                      ? "—"
                      : `${st.median_hours_in_stage}h`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Training & Evidence / Assessor Workload */}
      <div className="grid gap-6 lg:grid-cols-3">
        <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-bold text-slate-900">Training Funnel</h2>
          <dl className="mt-3 space-y-2 text-sm">
            <div className="flex justify-between">
              <dt className="text-slate-600">Approved Plans</dt>
              <dd className="font-mono font-semibold">
                {d.training_summary.plans_suppressed
                  ? supText
                  : (d.training_summary.plans_recommended ?? 0)}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-600">Enrolled / Active</dt>
              <dd className="font-mono font-semibold">
                {d.training_summary.enrolments_started_suppressed
                  ? supText
                  : (d.training_summary.enrolments_active_or_started ?? 0)}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-600">Completed</dt>
              <dd className="font-mono font-semibold">
                {d.training_summary.enrolments_completed_suppressed
                  ? supText
                  : (d.training_summary.enrolments_completed ?? 0)}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-600">Median Completion Days</dt>
              <dd className="font-mono font-semibold">
                {d.training_summary.median_suppressed
                  ? supText
                  : (d.training_summary.median_completion_days ?? "—")}
              </dd>
            </div>
          </dl>
        </article>

        <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-bold text-slate-900">Evidence Health</h2>
          <dl className="mt-3 space-y-2 text-sm">
            <div className="flex justify-between">
              <dt className="text-slate-600">Rejection Rate</dt>
              <dd className="font-mono font-semibold">
                {d.evidence_statistics.rejection_rate_suppressed
                  ? supText
                  : `${d.evidence_statistics.rejection_rate_pct ?? 0}%`}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-600">Processing Failure Rate</dt>
              <dd className="font-mono font-semibold">
                {d.evidence_statistics.processing_failure_rate_suppressed
                  ? supText
                  : `${d.evidence_statistics.processing_failure_rate_pct ?? 0}%`}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-600">Median Processing Time</dt>
              <dd className="font-mono font-semibold">
                {d.evidence_statistics.median_processing_suppressed
                  ? supText
                  : d.evidence_statistics.median_processing_seconds !== null
                    ? `${d.evidence_statistics.median_processing_seconds}s`
                    : "—"}
              </dd>
            </div>
          </dl>
        </article>

        <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-bold text-slate-900">
            Assessor Workload Distribution
          </h2>
          <p className="mt-1 text-xs text-slate-500">
            Aggregate open assignments histogram (buckets merged under{" "}
            {d.suppression_threshold}; no assessor names or rankings).
          </p>
          {d.assessor_workload.buckets.length === 0 ? (
            <EmptyState
              title="No active assessors"
              description="No active assessors in scope."
            />
          ) : (
            <ul className="mt-3 space-y-1.5 text-sm">
              {d.assessor_workload.buckets.map((b) => (
                <li
                  key={b.bucket_label}
                  className="flex justify-between rounded bg-slate-50 px-3 py-1.5"
                >
                  <span className="font-mono">{b.bucket_label} open</span>
                  <span className="font-mono font-semibold">{b.display} assessors</span>
                </li>
              ))}
            </ul>
          )}
        </article>
      </div>

      {/* Most Common Gaps */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-bold text-slate-900">Most Common Gaps</h2>
          <span className="text-xs text-slate-500">
            Suppressed small-cell criteria: {d.most_common_gaps.suppressed_criteria_count}
          </span>
        </div>
        {d.most_common_gaps.items.length === 0 ? (
          <p className="mt-2 text-sm text-slate-500">
            No gap criteria meet the distinct-worker suppression threshold ({d.suppression_threshold}).
          </p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="min-w-full text-left text-xs text-slate-700">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500">
                  <th className="py-1.5 pr-3">NOS</th>
                  <th className="py-1.5 pr-3">Criterion</th>
                  <th className="py-1.5 pr-3">Distinct Workers</th>
                  <th className="py-1.5">Occurrences</th>
                </tr>
              </thead>
              <tbody>
                {d.most_common_gaps.items.map((g) => (
                  <tr key={g.criterion_id} className="border-b border-slate-100">
                    <td className="py-1.5 pr-3 font-mono">{g.nos_code}</td>
                    <td className="py-1.5 pr-3">
                      {g.criterion_code} — {g.criterion_description}
                    </td>
                    <td className="py-1.5 pr-3 font-mono font-semibold">
                      {g.distinct_workers}
                    </td>
                    <td className="py-1.5 font-mono">{g.occurrences}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="grid gap-6 lg:grid-cols-2">
        <BarVisualAndTable
          title="Registrations Over Time"
          summary={d.registrations_over_time}
          suppressionLabel={supText}
        />
        <BarVisualAndTable
          title="Workers by Trade"
          summary={d.trade_counts}
          suppressionLabel={supText}
        />
        <BarVisualAndTable
          title="Assessments by Qualification"
          summary={d.qualification_counts}
          suppressionLabel={supText}
        />
        <BarVisualAndTable
          title="Competency Distribution by NOS"
          summary={d.competency_distribution}
          suppressionLabel={supText}
        />
        <BarVisualAndTable
          title="Notification Deliveries"
          summary={d.notification_deliveries}
          suppressionLabel={supText}
        />
        <BarVisualAndTable
          title="Report Decisions"
          summary={d.decision_counts}
          suppressionLabel={supText}
        />
        <BarVisualAndTable
          title="Evidence by Type & Status"
          summary={d.evidence_statistics.by_type_and_status}
          suppressionLabel={supText}
        />
        <BarVisualAndTable
          title="Worker Appeals"
          summary={d.appeal_counts}
          suppressionLabel={supText}
        />
      </div>

      {integrityAggQuery.data && (
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-bold text-slate-900">
              {t("governance.analytics.integrityFlagsTitle", {
                defaultValue: "Advisory Evidence Integrity Signals (Aggregate)",
              })}
            </h2>
            <span className="text-xs font-semibold text-slate-700">
              Total:{" "}
              {integrityAggQuery.data.total_suppressed
                ? supText
                : (integrityAggQuery.data.total_flags ?? 0)}
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-600">{integrityAggQuery.data.innocent_causes_note}</p>
          <div className="mt-3 overflow-x-auto">
            <table className="min-w-full text-left text-xs text-slate-700">
              <thead>
                <tr className="border-b border-slate-200 text-slate-600">
                  <th className="py-2 pr-3">Signal Type</th>
                  <th className="py-2">Flagged Items</th>
                </tr>
              </thead>
              <tbody>
                {integrityAggQuery.data.items.map((row) => (
                  <tr key={row.flag_type} className="border-b border-slate-100">
                    <td className="py-2 pr-3 font-medium text-slate-900">{row.label}</td>
                    <td className="py-2 font-mono font-semibold">
                      {row.suppressed ? (row.suppression_display ?? supText) : (row.count ?? 0)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
