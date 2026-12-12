import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  FileText,
  FileWarning,
  Info,
  Play,
  RotateCcw,
  ShieldAlert,
  Video,
} from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip, type ChipTone } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { useAssessorCandidatesQuery } from "./api";
import {
  type GapCriterionStatus,
  type GapRunStatus,
  useAnalyzeSkillGapsMutation,
  useApproveSkillGapRunMutation,
  useAssessmentSkillGapsQuery,
  useReturnSkillGapRunMutation,
} from "./skillGapsApi";

function gapStatusTone(status: GapCriterionStatus): ChipTone {
  switch (status) {
    case "DEMONSTRATED":
      return "success";
    case "PARTIALLY_DEMONSTRATED":
      return "warning";
    case "GAP_IDENTIFIED":
      return "danger";
    case "PENDING_VERIFICATION":
      return "info";
  }
}

function runStatusTone(status: GapRunStatus): ChipTone {
  switch (status) {
    case "APPROVED":
      return "success";
    case "DRAFT":
      return "info";
    case "RETURNED":
      return "warning";
    case "SUPERSEDED":
    default:
      return "neutral";
  }
}

export function AssessorSkillGapReviewPage() {
  const { assignmentId } = useParams<{ assignmentId?: string }>();
  const navigate = useNavigate();
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const candidatesQuery = useAssessorCandidatesQuery({});

  const eligibleCandidates = useMemo(
    () =>
      (candidatesQuery.data?.items ?? []).filter((c) =>
        ["SUBMITTED_BY_ASSESSOR", "UNDER_REVIEW", "GAP_ANALYSIS_DONE", "APPROVED"].includes(
          c.status,
        ),
      ),
    [candidatesQuery.data],
  );

  const activeAssignmentId = useMemo(() => {
    if (assignmentId) {
      const parsed = Number(assignmentId);
      return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
    }
    return eligibleCandidates[0]?.assignment_id ?? 0;
  }, [assignmentId, eligibleCandidates]);

  const gapQuery = useAssessmentSkillGapsQuery(activeAssignmentId);
  const analyzeMut = useAnalyzeSkillGapsMutation(activeAssignmentId);
  const approveMut = useApproveSkillGapRunMutation(activeAssignmentId);
  const returnMut = useReturnSkillGapRunMutation(activeAssignmentId);

  const [statusFilter, setStatusFilter] = useState<string>("ALL");
  const [ackPending, setAckPending] = useState(false);
  const [actionComment, setActionComment] = useState("");

  if (!assignmentId && candidatesQuery.isLoading) return <LoadingState />;

  if (!activeAssignmentId) {
    return (
      <div className="space-y-6">
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
            <ShieldAlert className="h-6 w-6 text-brand-600" aria-hidden="true" />
            <span>{t("assessor.gaps.title")}</span>
          </h1>
          <p className="mt-1 text-sm text-slate-600">{t("assessor.gaps.subtitle")}</p>
        </section>
        <EmptyState description={t("assessor.gaps.noEligibleCandidates")} />
      </div>
    );
  }

  if (gapQuery.isLoading) return <LoadingState />;
  if (gapQuery.error || !gapQuery.data) {
    const mapped = mapApiError(gapQuery.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void gapQuery.refetch()}
      />
    );
  }

  const data = gapQuery.data;
  const run = data.latest_run;
  const canRunAnalysis =
    data.assignment_status === "SUBMITTED_BY_ASSESSOR" ||
    data.assignment_status === "UNDER_REVIEW";
  const hasDraft = run?.status === "DRAFT";
  const hasPending = (run?.summary.pending_verification_count ?? 0) > 0;

  const filteredResults = (run?.results ?? []).filter((item) =>
    statusFilter === "ALL" ? true : item.status === statusFilter,
  );

  const handleAnalyze = async () => {
    try {
      await analyzeMut.mutateAsync();
      pushToast({
        variant: "success",
        title: t("assessor.gaps.title"),
        message: t("assessor.gaps.analyzeSuccess"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
        traceId: mapped.traceId,
        code: mapped.code,
        status: mapped.status,
      });
    }
  };

  const handleApprove = async () => {
    if (!run) return;
    try {
      await approveMut.mutateAsync({
        runId: run.id,
        acknowledge_pending: ackPending,
        comment: actionComment.trim() || undefined,
      });
      pushToast({
        variant: "success",
        title: t("assessor.gaps.title"),
        message: t("assessor.gaps.approveSuccess"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
        traceId: mapped.traceId,
        code: mapped.code,
        status: mapped.status,
      });
    }
  };

  const handleReturn = async () => {
    if (!run) return;
    try {
      await returnMut.mutateAsync({
        runId: run.id,
        comment: actionComment.trim() || undefined,
      });
      pushToast({
        variant: "info",
        title: t("assessor.gaps.title"),
        message: t("assessor.gaps.returnSuccess"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
        traceId: mapped.traceId,
        code: mapped.code,
        status: mapped.status,
      });
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <Link
              to={`/assessor/candidates/${data.assignment_id}`}
              className="text-xs font-semibold text-brand-700 hover:underline"
            >
              ← {t("assessor.gaps.backToCandidate")}
            </Link>
            <h1 className="mt-2 flex items-center gap-2 text-2xl font-bold text-slate-900">
              <ShieldAlert className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("assessor.gaps.title")}</span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {data.qualification_code} (v{data.qualification_version}) — {data.qualification_title}
            </p>
            <p className="mt-1 text-xs font-medium text-slate-500">
              {t("assessor.gaps.ruleBasedNote")}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <StatusChip label={data.assignment_status} tone="info" />
            {eligibleCandidates.length > 1 && (
              <select
                aria-label={t("assessor.gaps.selectCandidate")}
                value={activeAssignmentId}
                onChange={(e) => navigate(`/assessor/candidates/${e.target.value}/gaps`)}
                className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800"
              >
                {eligibleCandidates.map((c) => (
                  <option key={c.assignment_id} value={c.assignment_id}>
                    {c.worker_name} ({c.qualification_code})
                  </option>
                ))}
              </select>
            )}
            <Link
              to={`/assessor/candidates/${data.assignment_id}/verify`}
              className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-50"
            >
              <Video className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.gaps.verifyEvidenceBtn")}</span>
            </Link>
            {(data.assignment_status === "GAP_ANALYSIS_DONE" ||
              data.assignment_status === "AWAITING_FINAL_DECISION" ||
              data.assignment_status === "APPROVED" ||
              data.assignment_status === "REJECTED" ||
              data.assignment_status === "REASSESSMENT_REQUIRED") && (
              <>
                <Link
                  to={`/assessor/candidates/${data.assignment_id}/training`}
                  className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-brand-300 bg-brand-50 px-4 py-2 text-sm font-semibold text-brand-800 hover:bg-brand-100"
                >
                  <BookOpen className="h-4 w-4" aria-hidden="true" />
                  <span>{t("assessor.training.openReviewBtn")}</span>
                </Link>
                <Link
                  to={`/assessor/candidates/${data.assignment_id}/reports`}
                  className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-slate-300 bg-slate-50 px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-100"
                >
                  <FileText className="h-4 w-4" aria-hidden="true" />
                  <span>{t("assessor.reports.openReportsBtn")}</span>
                </Link>
              </>
            )}
            {canRunAnalysis && (
              <Button
                type="button"
                variant="primary"
                onClick={() => void handleAnalyze()}
                disabled={analyzeMut.isPending}
              >
                <Play className="h-4 w-4" aria-hidden="true" />
                <span>
                  {run ? t("assessor.gaps.rerunBtn") : t("assessor.gaps.runBtn")}
                </span>
              </Button>
            )}
          </div>
        </div>

        <div className="mt-4 flex items-center gap-2 rounded-xl border border-blue-200 bg-blue-50 px-4 py-2.5 text-xs font-medium text-blue-900">
          <Info className="h-4 w-4 shrink-0 text-blue-700" aria-hidden="true" />
          <span>{run?.disclaimer ?? t("assessor.gaps.disclaimer")}</span>
        </div>
      </section>

      {!run ? (
        <section className="rounded-2xl border border-slate-200 bg-white p-6 text-center shadow-sm">
          <p className="text-sm text-slate-700">{t("assessor.gaps.noRunYet")}</p>
        </section>
      ) : (
        <>
          {/* Counts per status — never an overall pass/competent/percentage */}
          <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-slate-500">
                {t("assessor.gaps.runHeader", { num: run.run_number })}
              </p>
              <div className="mt-2 flex items-center gap-2">
                <StatusChip label={run.status} tone={runStatusTone(run.status)} />
              </div>
              <p className="mt-2 text-xs text-slate-500">{run.engine_version}</p>
            </div>
            <div className="rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-emerald-800">
                {t("assessor.gaps.countDemonstrated")}
              </p>
              <p className="mt-1 text-2xl font-bold text-emerald-900">
                {run.summary.demonstrated_count}
              </p>
            </div>
            <div className="rounded-2xl border border-amber-200 bg-amber-50/70 p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-amber-800">
                {t("assessor.gaps.countPartial")}
              </p>
              <p className="mt-1 text-2xl font-bold text-amber-900">
                {run.summary.partially_demonstrated_count}
              </p>
            </div>
            <div className="rounded-2xl border border-rose-200 bg-rose-50/70 p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-rose-800">
                {t("assessor.gaps.countGap")}
              </p>
              <p className="mt-1 text-2xl font-bold text-rose-900">
                {run.summary.gap_identified_count}
              </p>
            </div>
            <div className="rounded-2xl border border-blue-200 bg-blue-50/70 p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-blue-800">
                {t("assessor.gaps.countPending")}
              </p>
              <p className="mt-1 text-2xl font-bold text-blue-900">
                {run.summary.pending_verification_count}
              </p>
            </div>
          </section>

          {/* Critical items alert (Rule X-24 / mandatory items) */}
          {run.summary.critical_items.length > 0 && (
            <section className="rounded-2xl border border-rose-300 bg-rose-50 p-5 shadow-sm">
              <h2 className="flex items-center gap-2 text-base font-bold text-rose-900">
                <AlertTriangle className="h-5 w-5 text-rose-700" aria-hidden="true" />
                <span>
                  {t("assessor.gaps.criticalHeading", {
                    count: run.summary.critical_items.length,
                  })}
                </span>
              </h2>
              <ul className="mt-3 space-y-2 text-sm text-rose-900">
                {run.summary.critical_items.map((item) => (
                  <li key={item.criterion_id} className="rounded-xl bg-white/80 p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold">{item.criterion_code}</span>
                      <StatusChip label={item.status} tone={gapStatusTone(item.status)} />
                      {item.is_safety_critical && (
                        <StatusChip label={t("assessor.gaps.safetyCriticalTag")} tone="danger" />
                      )}
                      {item.is_mandatory && (
                        <StatusChip label={t("assessor.gaps.mandatoryTag")} tone="warning" />
                      )}
                    </div>
                    <p className="mt-1 text-xs text-rose-900">{item.critical_reason}</p>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {/* Data quality warnings banner */}
          {run.summary.data_quality_warning_count > 0 && (
            <section className="rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950 shadow-sm">
              <div className="flex items-center gap-2 font-semibold">
                <FileWarning className="h-5 w-5 text-amber-700" aria-hidden="true" />
                <span>
                  {t("assessor.gaps.dataQualityBanner", {
                    count: run.summary.data_quality_warning_count,
                  })}
                </span>
              </div>
            </section>
          )}

          {/* Assessor Review Actions (Approve / Return) */}
          {hasDraft && canRunAnalysis && (
            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
              <h2 className="text-lg font-bold text-slate-900">
                {t("assessor.gaps.decisionHeading")}
              </h2>

              {hasPending && (
                <div className="mt-3 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
                  <p className="font-semibold">
                    {t("assessor.gaps.pendingApproveWarning", {
                      count: run.summary.pending_verification_count,
                    })}
                  </p>
                  <label className="mt-3 flex cursor-pointer items-start gap-2">
                    <input
                      type="checkbox"
                      checked={ackPending}
                      onChange={(e) => setAckPending(e.target.checked)}
                      className="mt-1 h-4 w-4 rounded border-slate-300"
                    />
                    <span className="text-sm">{t("assessor.gaps.acknowledgePendingLabel")}</span>
                  </label>
                </div>
              )}

              <div className="mt-4">
                <label
                  htmlFor="skill-gap-comment"
                  className="block text-sm font-semibold text-slate-800"
                >
                  {hasPending
                    ? t("assessor.gaps.commentRequiredLabel")
                    : t("assessor.gaps.commentOptionalLabel")}
                </label>
                <textarea
                  id="skill-gap-comment"
                  rows={2}
                  value={actionComment}
                  onChange={(e) => setActionComment(e.target.value)}
                  placeholder={t("assessor.gaps.commentPlaceholder")}
                  className="mt-1 w-full rounded-xl border border-slate-300 p-3 text-sm text-slate-900"
                />
              </div>

              <div className="mt-4 flex flex-wrap gap-3">
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => void handleReturn()}
                  disabled={returnMut.isPending}
                >
                  <RotateCcw className="h-4 w-4" aria-hidden="true" />
                  <span>{t("assessor.gaps.returnBtn")}</span>
                </Button>
                <Button
                  type="button"
                  variant="primary"
                  onClick={() => void handleApprove()}
                  disabled={approveMut.isPending}
                >
                  <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                  <span>{t("assessor.gaps.approveBtn")}</span>
                </Button>
              </div>
            </section>
          )}

          {/* NOS Breakdown */}
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-lg font-bold text-slate-900">
              {t("assessor.gaps.nosBreakdownHeading")}
            </h2>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              {run.summary.nos_summaries.map((nos) => (
                <div
                  key={nos.nos_id}
                  className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm"
                >
                  <p className="font-mono text-xs font-bold text-slate-600">{nos.nos_code}</p>
                  <p className="mt-0.5 font-semibold text-slate-900">{nos.nos_title}</p>
                  <p className="mt-2 text-xs text-slate-700">
                    {t("assessor.gaps.nosCountsLine", {
                      demo: nos.demonstrated_count,
                      part: nos.partially_demonstrated_count,
                      gap: nos.gap_identified_count,
                      pend: nos.pending_verification_count,
                    })}
                  </p>
                </div>
              ))}
            </div>
          </section>

          {/* Criterion Results */}
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-lg font-bold text-slate-900">
                {t("assessor.gaps.criteriaHeading")}
              </h2>
              <div className="flex flex-wrap gap-2">
                {[
                  "ALL",
                  "GAP_IDENTIFIED",
                  "PARTIALLY_DEMONSTRATED",
                  "PENDING_VERIFICATION",
                  "DEMONSTRATED",
                ].map((f) => (
                  <button
                    key={f}
                    type="button"
                    onClick={() => setStatusFilter(f)}
                    className={`min-h-[38px] rounded-xl border px-3 py-1.5 text-xs font-semibold ${
                      statusFilter === f
                        ? "border-brand-600 bg-brand-600 text-white"
                        : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                    }`}
                  >
                    {f}
                  </button>
                ))}
              </div>
            </div>

            <div className="mt-4 space-y-3">
              {filteredResults.map((item) => (
                <article
                  key={item.id}
                  className="rounded-xl border border-slate-200 bg-slate-50/70 p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-bold text-slate-700">
                          {item.nos_code} • {item.criterion_code}
                        </span>
                        <StatusChip label={item.status} tone={gapStatusTone(item.status)} />
                        {item.is_safety_critical && (
                          <StatusChip label={t("assessor.gaps.safetyCriticalTag")} tone="danger" />
                        )}
                        {item.is_mandatory && (
                          <StatusChip label={t("assessor.gaps.mandatoryTag")} tone="warning" />
                        )}
                      </div>
                      <p className="mt-1.5 text-sm font-semibold text-slate-900">
                        {item.criterion_description}
                      </p>
                    </div>

                    {item.status === "PENDING_VERIFICATION" && (
                      <Link
                        to={`/assessor/candidates/${data.assignment_id}/verify?criterionId=${item.criterion_id}`}
                        className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-brand-300 bg-white px-3 py-1.5 text-xs font-semibold text-brand-700 hover:bg-brand-50"
                      >
                        <ClipboardCheck className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t("assessor.gaps.verifyCriterionLink")}</span>
                      </Link>
                    )}
                  </div>

                  <p className="mt-2 text-xs text-slate-700">{item.explanation}</p>

                  <div className="mt-2 flex flex-wrap gap-4 text-xs text-slate-600">
                    {item.required_level !== null && (
                      <span>
                        {t("assessor.gaps.requiredLabel")}: <strong>{item.required_level}</strong>
                      </span>
                    )}
                    {item.assessed_score !== null && (
                      <span>
                        {t("assessor.gaps.assessedScoreLabel")}:{" "}
                        <strong>{item.assessed_score}</strong>
                      </span>
                    )}
                    {item.assessed_outcome && (
                      <span>
                        {t("assessor.gaps.assessedOutcomeLabel")}:{" "}
                        <strong>{item.assessed_outcome}</strong>
                      </span>
                    )}
                    {item.rubric_level_label && (
                      <span>
                        {t("assessor.gaps.rubricLabel")}:{" "}
                        <strong>{item.rubric_level_label}</strong>
                      </span>
                    )}
                    <span>
                      {t("assessor.gaps.verifiedEvidenceCount", {
                        count: item.verified_evidence_ids.length,
                      })}
                    </span>
                  </div>

                  {item.data_quality_warning && (
                    <p className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-900">
                      {item.data_quality_warning}
                    </p>
                  )}
                </article>
              ))}
            </div>
          </section>

          {/* Run history */}
          {data.runs.length > 0 && (
            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
              <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
                <Clock className="h-4 w-4 text-brand-600" aria-hidden="true" />
                <span>{t("assessor.gaps.historyHeading")}</span>
              </h2>
              <ul className="mt-3 space-y-2 text-xs text-slate-700">
                {data.runs.map((meta) => (
                  <li
                    key={meta.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 px-4 py-2.5"
                  >
                    <div className="flex items-center gap-2">
                      <span className="font-semibold">
                        {t("assessor.gaps.runHeader", { num: meta.run_number })}
                      </span>
                      <StatusChip label={meta.status} tone={runStatusTone(meta.status)} />
                    </div>
                    <span>{new Date(meta.generated_at).toLocaleString()}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}
