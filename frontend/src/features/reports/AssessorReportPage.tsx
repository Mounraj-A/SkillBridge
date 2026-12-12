import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileText,
  History,
  RefreshCw,
  RotateCcw,
  Send,
  ShieldAlert,
} from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip, type ChipTone } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { useAssessorCandidatesQuery } from "../assessor/api";
import {
  fetchReportDownloadUrl,
  type PdfStatus,
  type ReportStatus,
  useAssessmentReportsWorkspaceQuery,
  useGenerateReportMutation,
  useRetryReportPdfMutation,
  useSubmitReportMutation,
  useWithdrawReportMutation,
} from "./api";

function statusTone(status: ReportStatus | PdfStatus): ChipTone {
  switch (status) {
    case "FINAL":
    case "READY":
      return "success";
    case "SUBMITTED":
    case "PENDING":
      return "info";
    case "FAILED":
      return "danger";
    case "DRAFT":
      return "warning";
    case "SUPERSEDED":
    default:
      return "neutral";
  }
}

export function AssessorReportPage() {
  const { assignmentId } = useParams<{ assignmentId?: string }>();
  const navigate = useNavigate();
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const candidatesQuery = useAssessorCandidatesQuery({});
  const eligibleCandidates = useMemo(
    () =>
      (candidatesQuery.data?.items ?? []).filter((c) =>
        [
          "GAP_ANALYSIS_DONE",
          "AWAITING_FINAL_DECISION",
          "APPROVED",
          "REJECTED",
          "REASSESSMENT_REQUIRED",
        ].includes(c.status),
      ),
    [candidatesQuery.data],
  );

  const activeAssignmentId = useMemo(() => {
    if (assignmentId) {
      const n = Number(assignmentId);
      return Number.isFinite(n) && n > 0 ? n : 0;
    }
    return eligibleCandidates[0]?.assignment_id ?? 0;
  }, [assignmentId, eligibleCandidates]);

  const workspaceQuery = useAssessmentReportsWorkspaceQuery(activeAssignmentId);
  const generateMut = useGenerateReportMutation(activeAssignmentId);
  const retryPdfMut = useRetryReportPdfMutation(activeAssignmentId);
  const submitMut = useSubmitReportMutation(activeAssignmentId);
  const withdrawMut = useWithdrawReportMutation(activeAssignmentId);

  const [acknowledged, setAcknowledged] = useState(false);
  const [confirmWithdraw, setConfirmWithdraw] = useState(false);
  const [downloadingId, setDownloadingId] = useState<number | null>(null);

  const showError = (err: unknown) => {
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
      setAcknowledged(false);
      pushToast({
        variant: "success",
        title: t("reports.assessor.title"),
        message: t("reports.assessor.generatedSuccess"),
      });
    } catch (err) {
      showError(err);
    }
  };

  const handleRetryPdf = async (reportId: number) => {
    try {
      await retryPdfMut.mutateAsync(reportId);
      pushToast({
        variant: "info",
        title: t("reports.assessor.title"),
        message: t("reports.assessor.retryStarted"),
      });
    } catch (err) {
      showError(err);
    }
  };

  const handleSubmit = async () => {
    const latest = workspaceQuery.data?.latest_report;
    if (!latest) return;
    try {
      await submitMut.mutateAsync({
        reportId: latest.id,
        acknowledge: acknowledged,
        expectedVersion: latest.version,
      });
      pushToast({
        variant: "success",
        title: t("reports.assessor.title"),
        message: t("reports.assessor.submittedSuccess"),
      });
    } catch (err) {
      showError(err);
    }
  };

  const handleWithdraw = async () => {
    const latest = workspaceQuery.data?.latest_report;
    if (!latest) return;
    try {
      await withdrawMut.mutateAsync(latest.id);
      setConfirmWithdraw(false);
      pushToast({
        variant: "info",
        title: t("reports.assessor.title"),
        message: t("reports.assessor.withdrawnSuccess"),
      });
    } catch (err) {
      setConfirmWithdraw(false);
      showError(err);
    }
  };

  const handleDownloadPdf = async (reportId: number) => {
    setDownloadingId(reportId);
    try {
      // Fresh short-lived signed URL requested on click only; never cached or embedded in DOM.
      const res = await fetchReportDownloadUrl(reportId, "REVIEWER");
      window.open(res.url, "_blank", "noopener,noreferrer");
    } catch (err) {
      showError(err);
    } finally {
      setDownloadingId(null);
    }
  };

  if (!assignmentId && candidatesQuery.isLoading) return <LoadingState />;

  if (!activeAssignmentId) {
    return (
      <div className="space-y-6">
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
            <FileText className="h-6 w-6 text-brand-600" aria-hidden="true" />
            <span>{t("reports.assessor.title")}</span>
          </h1>
          <p className="mt-1 text-sm text-slate-600">{t("reports.assessor.subtitle")}</p>
        </section>
        <EmptyState description={t("reports.assessor.noEligibleCandidates")} />
      </div>
    );
  }

  if (workspaceQuery.isLoading) return <LoadingState />;
  if (workspaceQuery.error || !workspaceQuery.data) {
    const mapped = mapApiError(workspaceQuery.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void workspaceQuery.refetch()}
      />
    );
  }

  const ws = workspaceQuery.data;
  const latest = ws.latest_report;
  const canGenerate =
    ws.assignment_status === "GAP_ANALYSIS_DONE" && ws.has_approved_gap_run;
  const canSubmit =
    Boolean(latest) &&
    latest?.status === "DRAFT" &&
    latest?.pdf_status === "READY" &&
    ws.assignment_status === "GAP_ANALYSIS_DONE";
  const canWithdraw =
    Boolean(latest) &&
    latest?.status === "SUBMITTED" &&
    ws.assignment_status === "AWAITING_FINAL_DECISION" &&
    !latest?.decision;

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <Link
              to={`/assessor/candidates/${ws.assignment_id}`}
              className="text-xs font-semibold text-brand-700 hover:underline"
            >
              ← {t("assessor.gaps.backToCandidate")}
            </Link>
            <h1 className="mt-2 flex items-center gap-2 text-2xl font-bold text-slate-900">
              <FileText className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("reports.assessor.title")}</span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">{t("reports.assessor.subtitle")}</p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <StatusChip label={ws.assignment_status} tone="info" />
            {eligibleCandidates.length > 1 && (
              <select
                aria-label={t("reports.assessor.selectCandidate")}
                value={activeAssignmentId}
                onChange={(e) => navigate(`/assessor/candidates/${e.target.value}/reports`)}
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
                disabled={generateMut.isPending}
                onClick={() => void handleGenerate()}
              >
                <RefreshCw className="h-4 w-4" aria-hidden="true" />
                <span>
                  {latest
                    ? t("reports.assessor.regenerateBtn")
                    : t("reports.assessor.generateBtn")}
                </span>
              </Button>
            )}
          </div>
        </div>

        {/* Mandatory Disclaimer Banner */}
        <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-950">
          <div className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <div>
              <p className="font-bold">{t("reports.disclaimer")}</p>
              <p className="mt-0.5 text-amber-900">{t("reports.aiNotice")}</p>
            </div>
          </div>
        </div>
      </section>

      {!ws.has_approved_gap_run && (
        <section className="rounded-2xl border border-rose-200 bg-rose-50 p-5 text-sm text-rose-950">
          <p className="font-semibold">{t("reports.assessor.approvedGapRequired")}</p>
          <Link
            to={`/assessor/candidates/${ws.assignment_id}/gaps`}
            className="mt-2 inline-flex font-semibold text-rose-800 underline"
          >
            {t("assessor.gaps.openGapReviewBtn")} →
          </Link>
        </section>
      )}

      {latest && (
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-lg font-bold text-slate-900">
                  {t("reports.assessor.reportVersionLabel", { version: latest.version })}
                </h2>
                <StatusChip label={latest.status} tone={statusTone(latest.status)} />
                <StatusChip
                  label={`PDF: ${latest.pdf_status}`}
                  tone={statusTone(latest.pdf_status)}
                />
                {latest.awaiting_reviewer_assignment && (
                  <StatusChip
                    label={t("reports.assessor.awaitingReviewerChip")}
                    tone="warning"
                  />
                )}
              </div>
              <p className="mt-1 text-xs text-slate-600">
                {t("reports.assessor.generatedAtLabel", {
                  date: new Date(latest.generated_at).toLocaleString(),
                })}
              </p>
            </div>

            <div className="flex flex-wrap gap-2">
              {latest.pdf_status === "READY" && (
                <Button
                  type="button"
                  variant="secondary"
                  disabled={downloadingId === latest.id}
                  onClick={() => void handleDownloadPdf(latest.id)}
                >
                  <Download className="h-4 w-4" aria-hidden="true" />
                  <span>{t("reports.assessor.downloadPdfBtn")}</span>
                </Button>
              )}
              {latest.pdf_status === "FAILED" && (
                <Button
                  type="button"
                  variant="primary"
                  disabled={retryPdfMut.isPending}
                  onClick={() => void handleRetryPdf(latest.id)}
                >
                  <RotateCcw className="h-4 w-4" aria-hidden="true" />
                  <span>{t("reports.assessor.retryPdfBtn")}</span>
                </Button>
              )}
            </div>
          </div>

          {latest.pdf_status === "FAILED" && latest.failure_reason && (
            <div className="mt-4 flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-900">
              <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{latest.failure_reason}</span>
            </div>
          )}

          {/* Metadata preview (no embedded PDF storage URLs) */}
          <dl className="mt-4 grid gap-4 rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt className="font-semibold uppercase text-slate-500">
                {t("reports.common.candidate")}
              </dt>
              <dd className="mt-1 font-bold text-slate-900">
                {latest.reviewer_snapshot.worker_display_name}
              </dd>
            </div>
            <div>
              <dt className="font-semibold uppercase text-slate-500">
                {t("reports.common.qualification")}
              </dt>
              <dd className="mt-1 font-medium text-slate-900">
                {latest.reviewer_snapshot.qualification.code} (v
                {latest.reviewer_snapshot.qualification.version})
              </dd>
            </div>
            <div>
              <dt className="font-semibold uppercase text-slate-500">
                {t("reports.common.contentHash")}
              </dt>
              <dd className="mt-1 break-all font-mono text-[11px] text-slate-800">
                {latest.content_hash}
              </dd>
            </div>
            <div>
              <dt className="font-semibold uppercase text-slate-500">
                {t("reports.common.pdfSha256")}
              </dt>
              <dd className="mt-1 break-all font-mono text-[11px] text-slate-800">
                {latest.pdf_sha256 ?? t("reports.common.pending")}
              </dd>
            </div>
          </dl>

          {/* Summary counts */}
          <div className="mt-4 grid gap-3 sm:grid-cols-5">
            <div className="rounded-xl border border-slate-200 p-3 text-center">
              <p className="text-xs text-slate-500">{t("reports.counts.total")}</p>
              <p className="text-xl font-bold text-slate-900">
                {latest.reviewer_snapshot.gap_summary.total_criteria}
              </p>
            </div>
            <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-center">
              <p className="text-xs text-emerald-800">{t("reports.counts.demonstrated")}</p>
              <p className="text-xl font-bold text-emerald-900">
                {latest.reviewer_snapshot.gap_summary.demonstrated_count}
              </p>
            </div>
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-center">
              <p className="text-xs text-amber-800">{t("reports.counts.partly")}</p>
              <p className="text-xl font-bold text-amber-900">
                {latest.reviewer_snapshot.gap_summary.partially_demonstrated_count}
              </p>
            </div>
            <div className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-center">
              <p className="text-xs text-rose-800">{t("reports.counts.gap")}</p>
              <p className="text-xl font-bold text-rose-900">
                {latest.reviewer_snapshot.gap_summary.gap_identified_count}
              </p>
            </div>
            <div className="rounded-xl border border-blue-200 bg-blue-50 p-3 text-center">
              <p className="text-xs text-blue-800">{t("reports.counts.pending")}</p>
              <p className="text-xl font-bold text-blue-900">
                {latest.reviewer_snapshot.gap_summary.pending_verification_count}
              </p>
            </div>
          </div>

          {/* Submit acknowledgement workflow */}
          {latest.status === "DRAFT" && (
            <div className="mt-6 rounded-xl border border-brand-200 bg-brand-50/40 p-5">
              <h3 className="text-base font-bold text-slate-900">
                {t("reports.assessor.submitHeading")}
              </h3>
              <label className="mt-3 flex min-h-[44px] cursor-pointer items-start gap-3 text-sm text-slate-800">
                <input
                  type="checkbox"
                  checked={acknowledged}
                  disabled={latest.pdf_status !== "READY"}
                  onChange={(e) => setAcknowledged(e.target.checked)}
                  className="mt-1 h-5 w-5 rounded border-slate-300 text-brand-600 focus:ring-brand-600"
                />
                <span>{t("reports.assessor.acknowledgeLabel")}</span>
              </label>
              <div className="mt-4 flex flex-wrap items-center gap-3">
                <Button
                  type="button"
                  variant="primary"
                  disabled={!canSubmit || !acknowledged || submitMut.isPending}
                  onClick={() => void handleSubmit()}
                >
                  <Send className="h-4 w-4" aria-hidden="true" />
                  <span>{t("reports.assessor.submitBtn")}</span>
                </Button>
                {latest.pdf_status !== "READY" && (
                  <span className="text-xs text-slate-600">
                    {t("reports.assessor.waitForPdfReady")}
                  </span>
                )}
              </div>
            </div>
          )}

          {/* Withdraw before decision */}
          {canWithdraw && (
            <div className="mt-6 rounded-xl border border-slate-200 bg-slate-50 p-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2 text-sm text-slate-800">
                  <CheckCircle2 className="h-5 w-5 text-blue-600" aria-hidden="true" />
                  <span>{t("reports.assessor.awaitingDecisionNotice")}</span>
                </div>
                {!confirmWithdraw ? (
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => setConfirmWithdraw(true)}
                  >
                    {t("reports.assessor.withdrawBtn")}
                  </Button>
                ) : (
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      variant="danger"
                      disabled={withdrawMut.isPending}
                      onClick={() => void handleWithdraw()}
                    >
                      {t("reports.assessor.confirmWithdrawBtn")}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      onClick={() => setConfirmWithdraw(false)}
                    >
                      {t("admin.qualifications.cancel")}
                    </Button>
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Final Decision Recorded */}
          {latest.decision && (
            <div className="mt-6 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-950">
              <p className="font-bold">
                {t("reports.assessor.finalDecisionLabel")}: {latest.decision.decision}
              </p>
              <p className="mt-1 text-xs text-emerald-900">
                {new Date(latest.decision.decided_at).toLocaleString()}
              </p>
              {latest.decision.comment && (
                <p className="mt-2 rounded-lg bg-white/80 p-3 text-xs text-slate-800">
                  {latest.decision.comment}
                </p>
              )}
            </div>
          )}
        </section>
      )}

      {/* Version History */}
      {ws.history.length > 0 && (
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h2 className="flex items-center gap-2 text-lg font-bold text-slate-900">
            <History className="h-5 w-5 text-brand-600" aria-hidden="true" />
            <span>{t("reports.assessor.historyHeading")}</span>
          </h2>
          <div className="mt-4 overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead className="bg-slate-50 font-bold uppercase text-slate-600">
                <tr>
                  <th className="px-3 py-2">{t("reports.common.version")}</th>
                  <th className="px-3 py-2">{t("reports.common.status")}</th>
                  <th className="px-3 py-2">PDF</th>
                  <th className="px-3 py-2">{t("reports.common.contentHash")}</th>
                  <th className="px-3 py-2">{t("reports.common.generatedAt")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {ws.history.map((h) => (
                  <tr key={h.id}>
                    <td className="px-3 py-2 font-bold">v{h.version}</td>
                    <td className="px-3 py-2">
                      <StatusChip label={h.status} tone={statusTone(h.status)} />
                    </td>
                    <td className="px-3 py-2">
                      <StatusChip label={h.pdf_status} tone={statusTone(h.pdf_status)} />
                    </td>
                    <td className="px-3 py-2 font-mono">{h.content_hash.slice(0, 18)}...</td>
                    <td className="px-3 py-2">{new Date(h.generated_at).toLocaleString()}</td>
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
