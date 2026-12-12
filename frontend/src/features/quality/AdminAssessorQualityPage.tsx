import {
  AlertTriangle,
  BarChart3,
  Download,
  HelpCircle,
  PlayCircle,
  Plus,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  type ReviewerRole,
  type StudyCondition,
  downloadQualityCsv,
  useAdminReviewerAssignments,
  useAnalyzeQuality,
  useCreateReviewerAssignment,
  useQualityAnalytics,
} from "./api";

export function AdminAssessorQualityPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [includeSynthetic, setIncludeSynthetic] = useState(false);
  const [conditionFilter, setConditionFilter] = useState("");
  const [tradeFilter, setTradeFilter] = useState("");
  const [qualFilter, setQualFilter] = useState("");
  const [criterionFilter, setCriterionFilter] = useState("");

  // Assign reviewer form
  const [assnIdInput, setAssnIdInput] = useState("");
  const [reviewerIdInput, setReviewerIdInput] = useState("");
  const [roleInput, setRoleInput] = useState<ReviewerRole>("SECOND");
  const [condInput, setCondInput] = useState<StudyCondition>("SKILLBRIDGE");
  const [randomAllocate, setRandomAllocate] = useState(true);

  const analyticsQuery = useQualityAnalytics({
    condition: conditionFilter || undefined,
    trade: tradeFilter.trim() || undefined,
    qualification_code: qualFilter.trim() || undefined,
    criterion_code: criterionFilter.trim() || undefined,
    include_synthetic: includeSynthetic,
  });
  const assignmentsQuery = useAdminReviewerAssignments(null, includeSynthetic);
  const analyzeMutation = useAnalyzeQuality();
  const createAssignMutation = useCreateReviewerAssignment();

  const handleAnalyze = async () => {
    try {
      await analyzeMutation.mutateAsync(includeSynthetic);
      pushToast({
        variant: "success",
        title: t("quality.admin.analyzedToast"),
        message: t("quality.admin.analyzedToast"),
      });
    } catch (err) {
      pushToast({ variant: "error", title: t("common.errorTitle"), message: mapApiError(err).message });
    }
  };

  const handleDownloadCsv = async () => {
    try {
      const csvText = await downloadQualityCsv(includeSynthetic);
      const blob = new Blob([csvText], { type: "text/csv;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "assessor_consistency_study.csv";
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      pushToast({ variant: "error", title: t("common.errorTitle"), message: mapApiError(err).message });
    }
  };

  const handleCreateAssignment = async (e: React.FormEvent) => {
    e.preventDefault();
    const assignment_id = Number(assnIdInput);
    const reviewer_id = Number(reviewerIdInput);
    if (!Number.isInteger(assignment_id) || !Number.isInteger(reviewer_id)) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: t("quality.admin.invalidAssignmentIds"),
      });
      return;
    }
    try {
      await createAssignMutation.mutateAsync({
        assignment_id,
        reviewer_id,
        role: roleInput,
        condition: randomAllocate ? null : condInput,
        random_allocate: randomAllocate,
      });
      setAssnIdInput("");
      setReviewerIdInput("");
      pushToast({
        variant: "success",
        title: t("quality.admin.assignedToast"),
        message: t("quality.admin.assignedToast"),
      });
    } catch (err) {
      pushToast({ variant: "error", title: t("common.errorTitle"), message: mapApiError(err).message });
    }
  };

  const data = analyticsQuery.data;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">{t("quality.admin.title")}</h1>
          <p className="mt-1 text-sm text-slate-600">{t("quality.admin.subtitle")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex cursor-pointer items-center gap-2 rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700">
            <input
              type="checkbox"
              checked={includeSynthetic}
              onChange={(e) => setIncludeSynthetic(e.target.checked)}
            />
            {t("quality.admin.includeSyntheticLabel")}
          </label>
          <Button
            variant="secondary"
            disabled={analyzeMutation.isPending}
            onClick={() => void handleAnalyze()}
          >
            <RefreshCw className="mr-1.5 h-4 w-4" />
            {t("quality.admin.runAnalyzeBtn")}
          </Button>
          <Button variant="primary" onClick={() => void handleDownloadCsv()}>
            <Download className="mr-1.5 h-4 w-4" />
            {t("quality.admin.exportCsvBtn")}
          </Button>
        </div>
      </div>

      {data?.synthetic_warning_banner && (
        <div className="rounded-lg border-2 border-rose-300 bg-rose-50 p-3 text-sm font-medium text-rose-900">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-5 w-5 shrink-0 text-rose-600" />
            <span>{data.synthetic_warning_banner}</span>
          </div>
        </div>
      )}

      <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
        <div className="flex items-start gap-2">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
          <div className="space-y-1">
            <p className="font-semibold">
              {data?.official_non_mutation_notice ?? t("quality.notices.researchOnlyTitle")}
            </p>
            <p>{data?.baseline_information_notice}</p>
            <p>{data?.metrics_before_discussion_notice}</p>
          </div>
        </div>
      </div>

      {/* Filters */}
      <div className="grid gap-3 rounded-lg border border-slate-200 bg-white p-3 sm:grid-cols-4">
        <div>
          <label className="block text-xs font-medium text-slate-600">
            {t("quality.filters.condition")}
          </label>
          <select
            value={conditionFilter}
            onChange={(e) => setConditionFilter(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            <option value="">{t("common.all")}</option>
            <option value="BASELINE">BASELINE</option>
            <option value="SKILLBRIDGE">SKILLBRIDGE</option>
          </select>
        </div>
        <div>
          <label className="block text-xs font-medium text-slate-600">
            {t("quality.filters.trade")}
          </label>
          <input
            type="text"
            value={tradeFilter}
            onChange={(e) => setTradeFilter(e.target.value)}
            placeholder="Tailoring"
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
        <div>
          <label className="block text-xs font-medium text-slate-600">
            {t("quality.filters.qualification")}
          </label>
          <input
            type="text"
            value={qualFilter}
            onChange={(e) => setQualFilter(e.target.value)}
            placeholder="QP-..."
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
        <div>
          <label className="block text-xs font-medium text-slate-600">
            {t("quality.filters.criterion")}
          </label>
          <input
            type="text"
            value={criterionFilter}
            onChange={(e) => setCriterionFilter(e.target.value)}
            placeholder="CRIT-..."
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
      </div>

      {analyticsQuery.isLoading ? (
        <LoadingState label={t("common.loading")} />
      ) : analyticsQuery.isError || !data ? (
        <ErrorState
          title={t("quality.admin.errorTitle")}
          message={mapApiError(analyticsQuery.error).message}
          onRetry={() => void analyticsQuery.refetch()}
        />
      ) : (
        <>
          {/* Summary KPI cards */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <div className="rounded-lg border border-slate-200 bg-white p-3">
              <p className="text-xs text-slate-500">{t("quality.admin.kpiAssessments")}</p>
              <p className="mt-1 text-xl font-bold text-slate-900">{data.total_assessments}</p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-white p-3">
              <p className="text-xs text-slate-500">{t("quality.admin.kpiValidItems")}</p>
              <p className="mt-1 text-xl font-bold text-slate-900">{data.total_valid_items}</p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-white p-3">
              <p className="text-xs text-slate-500">{t("quality.admin.kpiNotRatedByBoth")}</p>
              <p className="mt-1 text-xl font-bold text-slate-900">
                {data.not_rated_by_both_count}
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-white p-3">
              <p className="text-xs text-slate-500">{t("quality.admin.kpiConsentExcluded")}</p>
              <p className="mt-1 text-xl font-bold text-slate-900">
                {data.excluded_by_consent_count}
              </p>
              {data.consent_exclusion_dates.length > 0 && (
                <p className="mt-0.5 text-[11px] text-slate-500">
                  {data.consent_exclusion_dates.join(", ")}
                </p>
              )}
            </div>
            <div className="rounded-lg border border-slate-200 bg-white p-3">
              <p className="text-xs text-slate-500">{t("quality.admin.kpiBootstrap")}</p>
              <p className="mt-1 text-sm font-semibold text-slate-900">
                {data.bootstrap_resamples_completed} / {data.bootstrap_resamples_requested}
              </p>
              <p className="mt-0.5 truncate font-mono text-[11px] text-slate-500">
                {data.cached_from_fingerprint ? "CACHED" : "FRESH"} · {data.input_fingerprint.slice(0, 10)}
              </p>
            </div>
          </div>

          {/* Condition Comparison */}
          <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
            <h2 className="flex items-center gap-2 text-base font-semibold text-slate-900">
              <BarChart3 className="h-4 w-4 text-sky-600" />
              {t("quality.admin.comparisonTitle")}
            </h2>
            {data.condition_comparisons.length === 0 ? (
              <p className="mt-2 text-sm text-slate-500">{t("quality.admin.noDataYet")}</p>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-xs">
                  <thead>
                    <tr className="text-left text-slate-500">
                      <th className="py-2 pr-3">Scoring Type</th>
                      <th className="py-2 pr-3">Metric</th>
                      <th className="py-2 pr-3">Baseline (CI)</th>
                      <th className="py-2 pr-3">SkillBridge (CI)</th>
                      <th className="py-2 pr-3">Difference (CI)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {data.condition_comparisons.map((cc) => (
                      <tr key={cc.scoring_type}>
                        <td className="py-2 pr-3 font-medium text-slate-900">{cc.scoring_type}</td>
                        <td className="py-2 pr-3 font-mono">{cc.metric_name}</td>
                        {cc.available ? (
                          <>
                            <td className="py-2 pr-3 font-mono">
                              {cc.baseline_value ?? "N/A"} [{cc.baseline_ci_low ?? "—"},{" "}
                              {cc.baseline_ci_high ?? "—"}] (n={cc.baseline_assessments})
                            </td>
                            <td className="py-2 pr-3 font-mono">
                              {cc.skillbridge_value ?? "N/A"} [{cc.skillbridge_ci_low ?? "—"},{" "}
                              {cc.skillbridge_ci_high ?? "—"}] (n={cc.skillbridge_assessments})
                            </td>
                            <td className="py-2 pr-3 font-mono font-semibold text-sky-800">
                              {cc.observed_difference ?? "N/A"} [{cc.difference_ci_low ?? "—"},{" "}
                              {cc.difference_ci_high ?? "—"}]
                            </td>
                          </>
                        ) : (
                          <td colSpan={3} className="py-2 text-amber-700">
                            {cc.unavailable_reason}
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* Separate Per-Scoring-Type Buckets */}
          <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
            <h2 className="text-base font-semibold text-slate-900">
              {t("quality.admin.overallBucketsTitle")}
            </h2>
            {data.overall_buckets.length === 0 ? (
              <EmptyState
                title={t("quality.admin.noDataYet")}
                description={t("quality.admin.noDataDesc")}
              />
            ) : (
              <div className="mt-3 grid gap-3 md:grid-cols-2">
                {data.overall_buckets.map((b) => (
                  <div key={b.scoring_type} className="rounded border border-slate-200 p-3 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-slate-900">{b.scoring_type}</span>
                      <span className="text-slate-500">
                        n={b.n_items} · assessments={b.n_assessments} · NA={b.not_rated_by_both_count}
                      </span>
                    </div>
                    <p className="mt-1 text-slate-600">
                      Exact agreement: {b.exact_agreement_rate ?? "N/A"}
                      {b.mean_absolute_difference !== null
                        ? ` · MAD: ${b.mean_absolute_difference}`
                        : ""}
                    </p>
                    <div className="mt-2 space-y-1 border-t border-slate-100 pt-2">
                      {b.metrics.map((m) => (
                        <div key={m.metric} className="flex flex-wrap justify-between gap-2">
                          <span className="font-medium text-slate-700">
                            {m.metric} ({m.method})
                          </span>
                          <span className="font-mono text-slate-900">
                            {m.value ?? "N/A"}{" "}
                            {m.ci_low !== null && m.ci_high !== null
                              ? `[${m.ci_low}, ${m.ci_high}]`
                              : ""}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Disputed Criteria & Rubric Ambiguity */}
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
              <h3 className="text-sm font-semibold text-slate-900">
                {t("quality.admin.disputedCriteriaTitle")}
              </h3>
              {data.most_disputed_criteria.length === 0 ? (
                <p className="mt-2 text-xs text-slate-500">{t("quality.admin.noDataYet")}</p>
              ) : (
                <ul className="mt-2 divide-y divide-slate-100 text-xs">
                  {data.most_disputed_criteria.slice(0, 8).map((c) => (
                    <li key={c.criterion_id} className="flex justify-between py-1.5">
                      <span>
                        <strong>{c.criterion_code}</strong> ({c.scoring_type})
                      </span>
                      <span className="font-mono">
                        {c.disagreement_count}/{c.n_items} ({Number(c.disagreement_rate) * 100}%)
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
              <h3 className="text-sm font-semibold text-slate-900">
                {t("quality.admin.rubricAmbiguityTitle")}
              </h3>
              <p className="mt-0.5 text-[11px] text-slate-500">{data.rubric_clarity_notice}</p>
              {data.rubric_ambiguity.length === 0 ? (
                <p className="mt-2 text-xs text-slate-500">{t("quality.admin.noDataYet")}</p>
              ) : (
                <ul className="mt-2 divide-y divide-slate-100 text-xs">
                  {data.rubric_ambiguity.slice(0, 8).map((r) => (
                    <li key={r.criterion_id} className="flex justify-between py-1.5">
                      <span>
                        <strong>{r.criterion_code}</strong> (B:{r.baseline_items} / SB:
                        {r.skillbridge_items})
                      </span>
                      <span className="font-mono">
                        Gap: {r.disagreement_rate_gap ?? "N/A"}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          {/* Explainer */}
          <div className="rounded-lg border border-sky-200 bg-sky-50 p-4 text-xs text-sky-950">
            <h3 className="flex items-center gap-1.5 text-sm font-semibold">
              <HelpCircle className="h-4 w-4" />
              {t("quality.admin.explainerTitle")}
            </h3>
            <p className="mt-1">{t("quality.admin.explainerBody")}</p>
          </div>
        </>
      )}

      {/* Assign Reviewer Card */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
        <h2 className="flex items-center gap-2 text-base font-semibold text-slate-900">
          <PlayCircle className="h-4 w-4 text-sky-600" />
          {t("quality.admin.assignReviewerTitle")}
        </h2>
        <form onSubmit={(e) => void handleCreateAssignment(e)} className="mt-3 grid gap-3 sm:grid-cols-5">
          <input
            type="number"
            min={1}
            required
            placeholder={t("quality.admin.assignmentIdPlaceholder")}
            value={assnIdInput}
            onChange={(e) => setAssnIdInput(e.target.value)}
            className="rounded border border-slate-300 px-2.5 py-1.5 text-sm"
          />
          <input
            type="number"
            min={1}
            required
            placeholder={t("quality.admin.reviewerIdPlaceholder")}
            value={reviewerIdInput}
            onChange={(e) => setReviewerIdInput(e.target.value)}
            className="rounded border border-slate-300 px-2.5 py-1.5 text-sm"
          />
          <select
            value={roleInput}
            onChange={(e) => setRoleInput(e.target.value as ReviewerRole)}
            className="rounded border border-slate-300 px-2.5 py-1.5 text-sm"
          >
            <option value="SECOND">SECOND</option>
            <option value="THIRD_ADJUDICATOR">THIRD_ADJUDICATOR</option>
          </select>
          <div className="flex items-center gap-2 text-xs">
            <label className="inline-flex items-center gap-1">
              <input
                type="checkbox"
                checked={randomAllocate}
                onChange={(e) => setRandomAllocate(e.target.checked)}
              />
              Seeded random
            </label>
            {!randomAllocate && (
              <select
                value={condInput}
                onChange={(e) => setCondInput(e.target.value as StudyCondition)}
                className="rounded border border-slate-300 px-2 py-1 text-xs"
              >
                <option value="BASELINE">BASELINE</option>
                <option value="SKILLBRIDGE">SKILLBRIDGE</option>
              </select>
            )}
          </div>
          <Button type="submit" variant="primary" disabled={createAssignMutation.isPending}>
            <Plus className="mr-1 h-4 w-4" />
            {t("quality.admin.assignBtn")}
          </Button>
        </form>

        {assignmentsQuery.data && assignmentsQuery.data.length > 0 && (
          <div className="mt-4 overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-xs">
              <thead>
                <tr className="text-left text-slate-500">
                  <th className="py-1.5 pr-3">Study Code</th>
                  <th className="py-1.5 pr-3">Assessment</th>
                  <th className="py-1.5 pr-3">Reviewer ID</th>
                  <th className="py-1.5 pr-3">Condition</th>
                  <th className="py-1.5 pr-3">Role</th>
                  <th className="py-1.5 pr-3">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {assignmentsQuery.data.slice(0, 15).map((ra) => (
                  <tr key={ra.id}>
                    <td className="py-1.5 pr-3 font-mono font-medium">{ra.study_code}</td>
                    <td className="py-1.5 pr-3">#{ra.assignment_id}</td>
                    <td className="py-1.5 pr-3">User #{ra.reviewer_id}</td>
                    <td className="py-1.5 pr-3">{ra.condition}</td>
                    <td className="py-1.5 pr-3">{ra.role}</td>
                    <td className="py-1.5 pr-3">
                      <StatusChip label={ra.status} tone={ra.status === "SUBMITTED" ? "success" : "info"} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
