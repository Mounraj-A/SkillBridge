import { BookOpen, Clock, Download, FileBarChart, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { useWorkerAssessmentsQuery } from "../worker/api";
import { fetchReportDownloadUrl, useWorkerReportsQuery } from "./api";

export function WorkerReportsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const reportsQuery = useWorkerReportsQuery();
  const assessmentsQuery = useWorkerAssessmentsQuery();
  const [downloadingId, setDownloadingId] = useState<number | null>(null);

  if (reportsQuery.isLoading || assessmentsQuery.isLoading) return <LoadingState />;
  if (reportsQuery.error) {
    const mapped = mapApiError(reportsQuery.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void reportsQuery.refetch()}
      />
    );
  }

  const reports = reportsQuery.data ?? [];
  const assessments = assessmentsQuery.data ?? [];
  const awaitingDecision = assessments.some(
    (a) => a.status === "AWAITING_FINAL_DECISION" || a.status === "GAP_ANALYSIS_DONE",
  );

  const handleDownloadPdf = async (reportId: number) => {
    setDownloadingId(reportId);
    try {
      const res = await fetchReportDownloadUrl(reportId, "WORKER");
      window.open(res.url, "_blank", "noopener,noreferrer");
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    } finally {
      setDownloadingId(null);
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <FileBarChart className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("reports.worker.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("reports.worker.subtitle")}</p>

        <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-950">
          <div className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <p>{t("reports.disclaimer")}</p>
          </div>
        </div>
      </section>

      {reports.length === 0 ? (
        awaitingDecision ? (
          <section className="rounded-2xl border border-blue-200 bg-blue-50 p-6 text-sm text-blue-950">
            <div className="flex items-start gap-3">
              <Clock className="mt-0.5 h-5 w-5 shrink-0 text-blue-700" aria-hidden="true" />
              <div>
                <h2 className="font-bold">{t("reports.worker.awaitingTitle")}</h2>
                <p className="mt-1">{t("reports.worker.awaitingBody")}</p>
              </div>
            </div>
          </section>
        ) : (
          <EmptyState description={t("reports.worker.empty")} />
        )
      ) : (
        <div className="space-y-6">
          {reports.map((rep) => (
            <article
              key={rep.report_id}
              className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusChip
                      label={
                        rep.worker_snapshot.approval_status?.public_decision_label ||
                        "Decision recorded"
                      }
                      tone="success"
                    />
                    {rep.is_illustrative && (
                      <StatusChip
                        label={t("worker.qualifications.illustrativeBadge")}
                        tone="warning"
                      />
                    )}
                  </div>
                  <h2 className="mt-2 text-lg font-bold text-slate-900">
                    {rep.qualification_title} (v{rep.qualification_version})
                  </h2>
                  <p className="mt-2 text-sm font-semibold text-brand-900">
                    {rep.neutral_decision_label}
                  </p>
                  <p className="mt-0.5 text-xs text-slate-600">
                    {t("reports.worker.recordedOn", {
                      date: new Date(rep.decided_at).toLocaleString(),
                    })}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {rep.pdf_ready && (
                    <Button
                      type="button"
                      variant="primary"
                      disabled={downloadingId === rep.report_id}
                      onClick={() => void handleDownloadPdf(rep.report_id)}
                    >
                      <Download className="h-4 w-4" aria-hidden="true" />
                      <span>{t("reports.worker.downloadPdfBtn")}</span>
                    </Button>
                  )}
                  <Link
                    to={`/worker/appeals?assignmentId=${rep.assignment_id}&subjectType=REPORT_DECISION`}
                    className="inline-flex min-h-[44px] items-center rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-100"
                  >
                    {t("appeals.worker.raiseAppealLink")}
                  </Link>
                </div>
              </div>

              {rep.comment_for_worker && (
                <div className="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-900">
                  <p className="text-xs font-bold uppercase text-slate-600">
                    {t("reports.worker.reviewerNoteHeading")}
                  </p>
                  <p className="mt-1 whitespace-pre-wrap">{rep.comment_for_worker}</p>
                </div>
              )}

              {/* Worker-safe criteria breakdown (neutral statuses + number-free reasons only) */}
              <div className="mt-4 space-y-3">
                <h3 className="text-sm font-bold text-slate-900">
                  {t("reports.worker.criteriaHeading")}
                </h3>
                {rep.worker_snapshot.nos_groups.map((grp) => (
                  <div key={grp.nos_title} className="space-y-2">
                    <h4 className="text-xs font-bold uppercase tracking-wide text-slate-500">
                      {grp.nos_title}
                    </h4>
                    {grp.items.map((c, idx) => (
                      <div
                        key={`${rep.report_id}-${grp.nos_title}-${idx}`}
                        className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-semibold text-slate-900">
                            {c.criterion_description}
                          </span>
                          <div className="flex flex-wrap gap-1.5">
                            {c.is_required_item && (
                              <StatusChip label={t("reports.common.requiredItem")} tone="warning" />
                            )}
                            <StatusChip label={c.status_label} tone="info" />
                          </div>
                        </div>
                        <p className="mt-1 text-xs text-slate-600">{c.worker_reason}</p>
                      </div>
                    ))}
                  </div>
                ))}
              </div>

              {rep.worker_snapshot.training_titles.length > 0 && (
                <div className="mt-4 rounded-xl border border-brand-200 bg-brand-50 p-4">
                  <h3 className="flex items-center gap-1.5 text-sm font-bold text-brand-950">
                    <BookOpen className="h-4 w-4" aria-hidden="true" />
                    <span>{t("reports.worker.approvedTrainingHeading")}</span>
                  </h3>
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-brand-900">
                    {rep.worker_snapshot.training_titles.map((title) => (
                      <li key={title}>{title}</li>
                    ))}
                  </ul>
                </div>
              )}

              <p className="mt-4 text-xs text-slate-600">{rep.disclaimer}</p>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
