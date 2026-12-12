import { CheckCircle2, ClipboardCheck, ShieldAlert } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { mapApiError } from "../../services/errorMapper";
import { NextStepsCard } from "../help/NextStepsCard";
import { useReviewerQueueQuery } from "./api";

export function ReviewerQueuePage() {
  const { t } = useTranslation();
  const query = useReviewerQueueQuery();

  if (query.isLoading) return <LoadingState />;
  if (query.error) {
    const mapped = mapApiError(query.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void query.refetch()}
      />
    );
  }

  const items = query.data ?? [];

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <ClipboardCheck className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("reports.reviewer.queueTitle")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("reports.reviewer.queueSubtitle")}</p>

        <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-950">
          <div className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <div>
              <p className="font-bold">{t("reports.disclaimer")}</p>
              <p className="mt-0.5">{t("reports.reviewer.coiNotice")}</p>
            </div>
          </div>
        </div>
      </section>

      <NextStepsCard />

      {items.length === 0 ? (
        <EmptyState description={t("reports.reviewer.queueEmpty")} />
      ) : (
        <div className="space-y-4">
          {items.map((item) => (
            <article
              key={item.report_id}
              className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-bold text-slate-700">
                      {item.qualification_code} (v{item.qualification_version})
                    </span>
                    <StatusChip
                      label={item.report_status}
                      tone={item.report_status === "FINAL" ? "success" : "info"}
                    />
                    <StatusChip label={`v${item.version}`} tone="neutral" />
                    {item.is_illustrative && (
                      <StatusChip
                        label={t("worker.qualifications.illustrativeBadge")}
                        tone="warning"
                      />
                    )}
                  </div>
                  <h2 className="mt-2 text-lg font-bold text-slate-900">
                    {item.worker_display_name} — {item.qualification_title}
                  </h2>
                  <p className="mt-1 font-mono text-xs text-slate-500">
                    {t("reports.common.contentHash")}: {item.content_hash.slice(0, 20)}...
                  </p>
                  {item.submitted_at && (
                    <p className="mt-1 text-xs text-slate-600">
                      {t("reports.reviewer.submittedAtLabel", {
                        date: new Date(item.submitted_at).toLocaleString(),
                      })}
                    </p>
                  )}
                  {item.decision && (
                    <p className="mt-2 inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-800">
                      <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                      <span>
                        {t("reports.reviewer.decidedLabel")}: {item.decision.decision}
                      </span>
                    </p>
                  )}
                </div>

                <Link
                  to={`/reviewer/reports/${item.report_id}`}
                  className="inline-flex min-h-[44px] items-center rounded-xl bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
                >
                  {item.decision
                    ? t("reports.reviewer.viewReportBtn")
                    : t("reports.reviewer.reviewAndDecideBtn")}
                </Link>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
