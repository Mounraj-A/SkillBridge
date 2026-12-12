import {
  AlertTriangle,
  BookOpen,
  Check,
  CheckCircle2,
  Info,
  Play,
  Plus,
  ShieldAlert,
  X,
} from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip, type ChipTone } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  type RecommendationDecision,
  type TrainingPlanStatus,
  useApproveTrainingPlanMutation,
  useAssessmentTrainingPlanQuery,
  useDecideRecommendationMutation,
  useEligibleModulesQuery,
  useGenerateTrainingPlanMutation,
  useSuggestAlternativeMutation,
} from "../training/api";
import { useAssessorCandidatesQuery } from "./api";

function planStatusTone(status: TrainingPlanStatus): ChipTone {
  switch (status) {
    case "APPROVED":
      return "success";
    case "DRAFT":
      return "info";
    case "SUPERSEDED":
    default:
      return "neutral";
  }
}

function decisionTone(decision: RecommendationDecision): ChipTone {
  switch (decision) {
    case "APPROVED":
      return "success";
    case "REJECTED":
      return "danger";
    case "PENDING":
    default:
      return "warning";
  }
}

export function AssessorTrainingReviewPage() {
  const { assignmentId } = useParams<{ assignmentId?: string }>();
  const navigate = useNavigate();
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const candidatesQuery = useAssessorCandidatesQuery({});
  const eligibleCandidates = useMemo(
    () =>
      (candidatesQuery.data?.items ?? []).filter((c) =>
        ["GAP_ANALYSIS_DONE", "AWAITING_FINAL_DECISION", "APPROVED"].includes(c.status),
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

  const planQuery = useAssessmentTrainingPlanQuery(activeAssignmentId);
  const eligibleModulesQuery = useEligibleModulesQuery();
  const generateMut = useGenerateTrainingPlanMutation(activeAssignmentId);
  const decideMut = useDecideRecommendationMutation(activeAssignmentId);
  const suggestMut = useSuggestAlternativeMutation(activeAssignmentId);
  const approveMut = useApproveTrainingPlanMutation(activeAssignmentId);

  const [rejectingId, setRejectingId] = useState<number | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  const [planComment, setPlanComment] = useState("");

  const [showSuggestForm, setShowSuggestForm] = useState(false);
  const [suggestCode, setSuggestCode] = useState("");
  const [suggestReason, setSuggestReason] = useState("");
  const [suggestAltOf, setSuggestAltOf] = useState<string>("");

  if (!assignmentId && candidatesQuery.isLoading) return <LoadingState />;

  if (!activeAssignmentId) {
    return (
      <div className="space-y-6">
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
            <BookOpen className="h-6 w-6 text-brand-600" aria-hidden="true" />
            <span>{t("assessor.training.title")}</span>
          </h1>
          <p className="mt-1 text-sm text-slate-600">{t("assessor.training.subtitle")}</p>
        </section>
        <EmptyState description={t("assessor.training.noEligibleCandidates")} />
      </div>
    );
  }

  if (planQuery.isLoading) return <LoadingState />;
  if (planQuery.error || !planQuery.data) {
    const mapped = mapApiError(planQuery.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void planQuery.refetch()}
      />
    );
  }

  const data = planQuery.data;
  const plan = data.latest_plan;
  const isDraft = plan?.status === "DRAFT";
  const canGenerate =
    data.assignment_status === "GAP_ANALYSIS_DONE" &&
    data.has_approved_gap_run &&
    plan?.status !== "APPROVED";

  const handleErrorToast = (err: unknown) => {
    const mapped = mapApiError(err);
    pushToast({
      variant: "error",
      title: t("common.errorTitle"),
      message: mapped.backendMessage || mapped.message,
      traceId: mapped.traceId,
      code: mapped.code,
      status: mapped.status,
    });
  };

  const handleGenerate = async () => {
    try {
      await generateMut.mutateAsync();
      pushToast({
        variant: "success",
        title: t("assessor.training.title"),
        message: t("assessor.training.generateSuccess"),
      });
    } catch (err) {
      handleErrorToast(err);
    }
  };

  const handleApproveRec = async (recId: number) => {
    try {
      await decideMut.mutateAsync({ recId, decision: "APPROVED" });
      pushToast({
        variant: "success",
        title: t("assessor.training.title"),
        message: t("assessor.training.recApprovedMsg"),
      });
    } catch (err) {
      handleErrorToast(err);
    }
  };

  const handleConfirmReject = async (recId: number) => {
    const trimmed = rejectReason.trim();
    if (trimmed.length < 3) {
      pushToast({
        variant: "warning",
        title: t("common.errorTitle"),
        message: t("assessor.training.rejectReasonRequired"),
      });
      return;
    }
    try {
      await decideMut.mutateAsync({ recId, decision: "REJECTED", reason: trimmed });
      setRejectingId(null);
      setRejectReason("");
      pushToast({
        variant: "info",
        title: t("assessor.training.title"),
        message: t("assessor.training.recRejectedMsg"),
      });
    } catch (err) {
      handleErrorToast(err);
    }
  };

  const handleSuggestSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!plan || !suggestCode || suggestReason.trim().length < 3) {
      pushToast({
        variant: "warning",
        title: t("common.errorTitle"),
        message: t("assessor.training.suggestValidationErr"),
      });
      return;
    }
    try {
      await suggestMut.mutateAsync({
        planId: plan.id,
        module_code: suggestCode,
        reason: suggestReason.trim(),
        alternative_of: suggestAltOf ? Number(suggestAltOf) : undefined,
      });
      setShowSuggestForm(false);
      setSuggestCode("");
      setSuggestReason("");
      setSuggestAltOf("");
      pushToast({
        variant: "success",
        title: t("assessor.training.title"),
        message: t("assessor.training.suggestAddedMsg"),
      });
    } catch (err) {
      handleErrorToast(err);
    }
  };

  const handleApprovePlan = async () => {
    if (!plan) return;
    try {
      await approveMut.mutateAsync({
        planId: plan.id,
        comment: planComment.trim() || undefined,
      });
      pushToast({
        variant: "success",
        title: t("assessor.training.title"),
        message: t("assessor.training.planApprovedMsg"),
      });
    } catch (err) {
      handleErrorToast(err);
    }
  };

  const recs = plan?.recommendations ?? [];
  const pendingCount = recs.filter((r) => r.decision === "PENDING").length;
  const approvedCount = recs.filter((r) => r.decision === "APPROVED").length;
  const allRejected = recs.length > 0 && pendingCount === 0 && approvedCount === 0;
  const uncoveredGaps = plan?.summary.uncovered_gaps ?? [];
  const dqWarnings = plan?.summary.data_quality_warnings ?? [];
  const unavailableModules = plan?.summary.unavailable_modules ?? [];

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <Link
              to={`/assessor/candidates/${data.assignment_id}/gaps`}
              className="text-xs font-semibold text-brand-700 hover:underline"
            >
              ← {t("assessor.training.backToGaps")}
            </Link>
            <h1 className="mt-2 flex items-center gap-2 text-2xl font-bold text-slate-900">
              <BookOpen className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("assessor.training.title")}</span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {data.qualification_code} — {data.qualification_title}
            </p>
            <p className="mt-1 text-xs font-medium text-slate-500">
              {t("assessor.training.ruleBasedNote")}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Link
              to="/assessor/training/enrolments"
              className="inline-flex min-h-[44px] items-center rounded-xl border border-brand-200 bg-brand-50 px-3 py-2 text-xs font-semibold text-brand-800 hover:bg-brand-100"
            >
              {t("trainingEnrolment.reviewer.title")}
            </Link>
            <StatusChip label={data.assignment_status} tone="info" />
            {eligibleCandidates.length > 1 && (
              <select
                aria-label={t("assessor.training.selectCandidate")}
                value={activeAssignmentId}
                onChange={(e) => navigate(`/assessor/candidates/${e.target.value}/training`)}
                className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800"
              >
                {eligibleCandidates.map((c) => (
                  <option key={c.assignment_id} value={c.assignment_id}>
                    {c.worker_name} ({c.qualification_code})
                  </option>
                ))}
              </select>
            )}
            {canGenerate && (
              <Button
                type="button"
                variant="primary"
                onClick={() => void handleGenerate()}
                disabled={generateMut.isPending}
              >
                <Play className="h-4 w-4" aria-hidden="true" />
                <span>
                  {plan ? t("assessor.training.regenerateBtn") : t("assessor.training.generateBtn")}
                </span>
              </Button>
            )}
          </div>
        </div>

        <div className="mt-4 flex items-center gap-2 rounded-xl border border-blue-200 bg-blue-50 px-4 py-2.5 text-xs font-medium text-blue-900">
          <Info className="h-4 w-4 shrink-0 text-blue-700" aria-hidden="true" />
          <span>{plan?.disclaimer ?? t("assessor.training.disclaimer")}</span>
        </div>
      </section>

      {!plan ? (
        <section className="rounded-2xl border border-slate-200 bg-white p-6 text-center shadow-sm">
          <p className="text-sm text-slate-700">{t("assessor.training.noPlanYet")}</p>
        </section>
      ) : (
        <>
          <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-slate-500">
                {t("assessor.training.planNumberLabel", { num: plan.plan_number })}
              </p>
              <div className="mt-2">
                <StatusChip label={plan.status} tone={planStatusTone(plan.status)} />
              </div>
              <p className="mt-2 text-xs text-slate-500">
                {t("assessor.training.generatedOnIst", { date: plan.generated_on_ist })}
              </p>
            </div>
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-slate-500">
                {t("assessor.training.totalHoursLabel")}
              </p>
              <p className="mt-1 text-2xl font-bold text-slate-900">
                {plan.summary.total_recommended_hours ?? "0.00"} h
              </p>
            </div>
            {plan.summary.full_programme_hours && plan.summary.training_saved_hours !== null && (
              <div className="rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4 shadow-sm">
                <p className="text-xs font-semibold uppercase text-emerald-800">
                  {t("assessor.training.savedHoursLabel")}
                </p>
                <p className="mt-1 text-2xl font-bold text-emerald-900">
                  {plan.summary.training_saved_hours} h
                </p>
                <p className="mt-1 text-xs text-emerald-800">
                  {t("assessor.training.fullProgrammeNote", {
                    full: plan.summary.full_programme_hours,
                  })}
                </p>
              </div>
            )}
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-slate-500">
                {t("assessor.training.decisionsProgressLabel")}
              </p>
              <p className="mt-1 text-sm font-semibold text-slate-900">
                {t("assessor.training.decisionsSummary", {
                  approved: approvedCount,
                  pending: pendingCount,
                })}
              </p>
            </div>
          </section>

          {dqWarnings.length > 0 && (
            <section className="rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
              <h2 className="flex items-center gap-2 font-bold">
                <AlertTriangle className="h-4 w-4 text-amber-700" aria-hidden="true" />
                <span>{t("assessor.training.dataWarningsHeading")}</span>
              </h2>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-xs">
                {dqWarnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </section>
          )}

          {unavailableModules.length > 0 && (
            <section className="rounded-2xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-700">
              <p className="font-bold text-slate-900">
                {t("assessor.training.unavailableHeading")}
              </p>
              <ul className="mt-1.5 list-disc space-y-1 pl-5">
                {unavailableModules.map((um) => (
                  <li key={um.module_code}>
                    {um.module_code} — {um.title} ({um.reason})
                  </li>
                ))}
              </ul>
            </section>
          )}

          {uncoveredGaps.length > 0 && (
            <section className="rounded-2xl border border-amber-300 bg-amber-50/70 p-5 shadow-sm">
              <h2 className="flex items-center gap-2 text-base font-bold text-amber-950">
                <ShieldAlert className="h-5 w-5 text-amber-700" aria-hidden="true" />
                <span>{t("assessor.training.uncoveredHeading")}</span>
              </h2>
              <p className="mt-1 text-xs text-amber-900">
                {t("assessor.training.uncoveredExplanation")}
              </p>
              <ul className="mt-3 space-y-2 text-sm">
                {uncoveredGaps.map((ug) => (
                  <li key={ug.criterion_id} className="rounded-xl bg-white p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold">{ug.criterion_code}</span>
                      <StatusChip label={ug.gap_status} tone="warning" />
                    </div>
                    <p className="mt-1 text-xs text-slate-800">{ug.criterion_description}</p>
                    <p className="mt-0.5 text-xs font-semibold text-amber-900">{ug.reason}</p>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {/* Recommendations list */}
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-lg font-bold text-slate-900">
                {t("assessor.training.recommendationsHeading")}
              </h2>
              {isDraft && (
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setShowSuggestForm((v) => !v)}
                >
                  <Plus className="h-4 w-4" aria-hidden="true" />
                  <span>{t("assessor.training.suggestAlternativeBtn")}</span>
                </Button>
              )}
            </div>

            {showSuggestForm && isDraft && (
              <form
                onSubmit={(e) => void handleSuggestSubmit(e)}
                className="mt-4 space-y-3 rounded-xl border border-brand-200 bg-brand-50/40 p-4"
              >
                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <label
                      htmlFor="suggest-module-select"
                      className="block text-xs font-semibold text-slate-700"
                    >
                      {t("assessor.training.selectModuleLabel")}
                    </label>
                    <select
                      id="suggest-module-select"
                      value={suggestCode}
                      onChange={(e) => setSuggestCode(e.target.value)}
                      className="mt-1 min-h-[42px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm"
                    >
                      <option value="">{t("assessor.training.chooseModuleOpt")}</option>
                      {(eligibleModulesQuery.data ?? []).map((m) => (
                        <option key={m.id} value={m.code}>
                          {m.code} — {m.title} ({m.duration_hours}h, {m.mode})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label
                      htmlFor="suggest-alt-of-select"
                      className="block text-xs font-semibold text-slate-700"
                    >
                      {t("assessor.training.alternativeOfLabel")}
                    </label>
                    <select
                      id="suggest-alt-of-select"
                      value={suggestAltOf}
                      onChange={(e) => setSuggestAltOf(e.target.value)}
                      className="mt-1 min-h-[42px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm"
                    >
                      <option value="">{t("assessor.training.allGapsOpt")}</option>
                      {recs
                        .filter((r) => !r.is_alternative)
                        .map((r) => (
                          <option key={r.id} value={r.id}>
                            {r.module_code} — {r.module_title}
                          </option>
                        ))}
                    </select>
                  </div>
                </div>
                <div>
                  <label
                    htmlFor="suggest-reason-input"
                    className="block text-xs font-semibold text-slate-700"
                  >
                    {t("assessor.training.suggestReasonLabel")}
                  </label>
                  <input
                    id="suggest-reason-input"
                    type="text"
                    value={suggestReason}
                    onChange={(e) => setSuggestReason(e.target.value)}
                    placeholder={t("assessor.training.suggestReasonPlaceholder")}
                    className="mt-1 min-h-[42px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm"
                  />
                </div>
                <div className="flex gap-2">
                  <Button type="submit" variant="primary" disabled={suggestMut.isPending}>
                    {t("assessor.training.submitSuggestBtn")}
                  </Button>
                </div>
              </form>
            )}

            <div className="mt-4 space-y-4">
              {recs.map((rec) => (
                <article
                  key={rec.id}
                  className="rounded-xl border border-slate-200 bg-slate-50/70 p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-bold text-slate-700">
                          {rec.module_code} (Rev {rec.module_revision})
                        </span>
                        <StatusChip label={rec.decision} tone={decisionTone(rec.decision)} />
                        {rec.is_alternative && (
                          <StatusChip label={t("assessor.training.alternativeTag")} tone="info" />
                        )}
                        {rec.is_assessor_suggested && (
                          <StatusChip
                            label={
                              rec.is_unmapped_suggestion
                                ? t("assessor.training.assessorUnmappedTag")
                                : t("assessor.training.assessorSuggestedTag")
                            }
                            tone="warning"
                          />
                        )}
                      </div>
                      <h3 className="mt-1 text-base font-bold text-slate-900">
                        {rec.module_title}
                      </h3>
                      <p className="mt-1 text-xs text-slate-700">{rec.module_description}</p>
                    </div>

                    {isDraft && (
                      <div className="flex flex-wrap gap-2">
                        <Button
                          type="button"
                          variant="primary"
                          onClick={() => void handleApproveRec(rec.id)}
                          disabled={decideMut.isPending}
                        >
                          <Check className="h-4 w-4" aria-hidden="true" />
                          <span>{t("assessor.training.approveRecBtn")}</span>
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          onClick={() => {
                            setRejectingId(rec.id);
                            setRejectReason("");
                          }}
                          disabled={decideMut.isPending}
                        >
                          <X className="h-4 w-4" aria-hidden="true" />
                          <span>{t("assessor.training.rejectRecBtn")}</span>
                        </Button>
                      </div>
                    )}
                  </div>

                  <div className="mt-3 flex flex-wrap gap-4 text-xs text-slate-600">
                    <span>
                      <strong>{rec.duration_hours}h</strong> · {rec.mode}
                    </span>
                    <span>
                      {rec.provider_name} ({rec.provider_city})
                    </span>
                    <span>
                      {t("assessor.training.languagesLabel")}: {rec.languages.join(", ")}
                    </span>
                    {rec.seats_available !== null && (
                      <span>
                        {t("assessor.training.seatsLabel")}: {rec.seats_available}
                      </span>
                    )}
                    {rec.next_start_date && (
                      <span>
                        {t("assessor.training.nextStartLabel")}: {rec.next_start_date}
                      </span>
                    )}
                  </div>

                  {rec.covers.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {rec.covers.map((c) => (
                        <StatusChip
                          key={c.criterion_id}
                          label={`${c.criterion_code} (${c.gap_status})`}
                          tone={c.critical ? "danger" : "neutral"}
                        />
                      ))}
                    </div>
                  )}

                  {rec.reasons.length > 0 && (
                    <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-slate-700">
                      {rec.reasons.map((rs, idx) => (
                        <li key={idx}>
                          <strong>{rs.label}:</strong> {rs.detail}
                        </li>
                      ))}
                    </ul>
                  )}

                  {rec.decision_reason && (
                    <p className="mt-2 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-700">
                      <strong>{t("assessor.training.decisionNoteLabel")}:</strong>{" "}
                      {rec.decision_reason}
                    </p>
                  )}

                  {rejectingId === rec.id && (
                    <div className="mt-3 rounded-xl border border-rose-200 bg-rose-50 p-3">
                      <label
                        htmlFor={`reject-reason-${rec.id}`}
                        className="block text-xs font-semibold text-rose-900"
                      >
                        {t("assessor.training.rejectReasonLabel")}
                      </label>
                      <div className="mt-1 flex flex-wrap gap-2">
                        <input
                          id={`reject-reason-${rec.id}`}
                          type="text"
                          value={rejectReason}
                          onChange={(e) => setRejectReason(e.target.value)}
                          placeholder={t("assessor.training.rejectReasonPlaceholder")}
                          className="min-h-[40px] flex-1 rounded-xl border border-rose-300 bg-white px-3 text-sm"
                        />
                        <Button
                          type="button"
                          variant="primary"
                          onClick={() => void handleConfirmReject(rec.id)}
                          disabled={decideMut.isPending}
                        >
                          {t("assessor.training.confirmRejectBtn")}
                        </Button>
                      </div>
                    </div>
                  )}
                </article>
              ))}
            </div>
          </section>

          {isDraft && (
            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
              <h2 className="text-lg font-bold text-slate-900">
                {t("assessor.training.finalApproveHeading")}
              </h2>
              {allRejected && (
                <p className="mt-2 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs font-semibold text-amber-950">
                  {t("assessor.training.allRejectedWarning")}
                </p>
              )}
              <div className="mt-3">
                <label
                  htmlFor="approve-plan-comment"
                  className="block text-sm font-semibold text-slate-800"
                >
                  {allRejected
                    ? t("assessor.training.planCommentRequired")
                    : t("assessor.training.planCommentOptional")}
                </label>
                <textarea
                  id="approve-plan-comment"
                  rows={2}
                  value={planComment}
                  onChange={(e) => setPlanComment(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-300 p-3 text-sm text-slate-900"
                />
              </div>
              <div className="mt-4">
                <Button
                  type="button"
                  variant="primary"
                  onClick={() => void handleApprovePlan()}
                  disabled={approveMut.isPending}
                >
                  <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                  <span>{t("assessor.training.approvePlanBtn")}</span>
                </Button>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}
