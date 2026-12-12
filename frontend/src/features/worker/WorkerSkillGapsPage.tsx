import { Info, TrendingUp } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip, type ChipTone } from "../../components/StatusChip";
import { mapApiError } from "../../services/errorMapper";
import type { GapCriterionStatus } from "../assessor/skillGapsApi";
import { useWorkerSkillGapsQuery } from "./workerSkillGapsApi";

function workerStatusTone(status: GapCriterionStatus): ChipTone {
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

export function WorkerSkillGapsPage() {
  const { t } = useTranslation();
  const query = useWorkerSkillGapsQuery();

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

  const reports = query.data ?? [];

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <TrendingUp className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("worker.gaps.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("worker.gaps.subtitle")}</p>
      </section>

      {reports.length === 0 ? (
        <EmptyState description={t("worker.gaps.empty")} />
      ) : (
        <div className="space-y-6">
          {reports.map((report) => (
            <section
              key={report.assignment_id}
              className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="text-xl font-bold text-slate-900">
                    {report.qualification_title}
                  </h2>
                  <p className="mt-1 text-xs text-slate-500">
                    {t("worker.gaps.approvedOn", {
                      date: new Date(report.approved_at).toLocaleDateString(),
                    })}
                  </p>
                </div>
                <Link
                  to={`/worker/appeals?assignmentId=${report.assignment_id}&subjectType=GAP_RESULT`}
                  className="inline-flex min-h-[40px] items-center rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-800 hover:bg-slate-100"
                >
                  {t("appeals.worker.raiseAppealLink")}
                </Link>
              </div>

              <div className="flex items-center gap-2 rounded-xl border border-blue-200 bg-blue-50 px-4 py-2.5 text-xs font-medium text-blue-900">
                <Info className="h-4 w-4 shrink-0 text-blue-700" aria-hidden="true" />
                <span>{t("worker.gaps.disclaimer", { defaultValue: report.disclaimer })}</span>
              </div>

              <div className="space-y-5">
                {report.nos_groups.map((group) => (
                  <div key={group.nos_id} className="space-y-2.5">
                    <h3 className="text-base font-bold text-slate-900">{group.nos_title}</h3>
                    <div className="space-y-2.5">
                      {group.items.map((item) => (
                        <article
                          key={item.criterion_id}
                          className="rounded-xl border border-slate-200 bg-slate-50/70 p-4"
                        >
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <p className="text-sm font-semibold text-slate-900">
                              {item.criterion_description}
                            </p>
                            <div className="flex flex-wrap items-center gap-2">
                              {item.is_required_item && (
                                <StatusChip label={t("worker.gaps.requiredItem")} tone="neutral" />
                              )}
                              <StatusChip
                                label={t(`worker.gaps.statuses.${item.status}`, {
                                  defaultValue: item.status_label,
                                })}
                                tone={workerStatusTone(item.status)}
                              />
                            </div>
                          </div>
                          <p className="mt-2 text-xs text-slate-700">{item.worker_reason}</p>
                        </article>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
