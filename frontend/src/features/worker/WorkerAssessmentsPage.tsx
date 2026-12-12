import { Calendar, ClipboardCheck, MapPin, User } from "lucide-react";
import { useTranslation } from "react-i18next";

import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { mapApiError } from "../../services/errorMapper";
import { useWorkerAssessmentsQuery } from "./api";

export function WorkerAssessmentsPage() {
  const { t } = useTranslation();
  const query = useWorkerAssessmentsQuery();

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

  const assessments = query.data ?? [];

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <ClipboardCheck className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("worker.assessments.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("worker.assessments.subtitle")}</p>
      </section>

      {assessments.length === 0 ? (
        <EmptyState description={t("worker.assessments.empty")} />
      ) : (
        <div className="space-y-4">
          {assessments.map((item) => (
            <article
              key={item.id}
              className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-bold text-slate-700">
                      {item.qualification_code} (v{item.qualification_version})
                    </span>
                    <StatusChip
                      label={item.status}
                      tone={
                        item.status === "SCHEDULED"
                          ? "success"
                          : item.status === "CANCELLED"
                            ? "danger"
                            : "info"
                      }
                    />
                    <StatusChip label={item.mode} tone="neutral" />
                    {item.approval_status_label && (
                      <StatusChip
                        label={item.approval_status_label}
                        tone={
                          item.approval_status_label === "Decision recorded"
                            ? "success"
                            : "info"
                        }
                      />
                    )}
                    {item.is_illustrative && (
                      <StatusChip label={t("worker.qualifications.illustrativeBadge")} tone="warning" />
                    )}
                  </div>
                  <h2 className="mt-2 text-lg font-bold text-slate-900">
                    {item.qualification_title}
                  </h2>
                </div>
              </div>

              <div className="mt-4 grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-800 sm:grid-cols-3">
                <div className="flex items-center gap-2">
                  <User className="h-4 w-4 text-brand-600" aria-hidden="true" />
                  <span>
                    {t("worker.assessments.assessorLabel")}:{" "}
                    <strong>
                      {item.assessor_display_name ?? t("worker.assessments.notYetAssigned")}
                    </strong>
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <Calendar className="h-4 w-4 text-brand-600" aria-hidden="true" />
                  <span>
                    {t("worker.assessments.scheduledLabel")}:{" "}
                    <strong>
                      {item.scheduled_at
                        ? `${new Date(item.scheduled_at).toLocaleString()} (${item.duration_minutes}m)`
                        : t("worker.assessments.notYetScheduled")}
                    </strong>
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <MapPin className="h-4 w-4 text-brand-600" aria-hidden="true" />
                  <span>
                    {t("worker.assessments.venueLabel")}:{" "}
                    <strong>{item.venue ?? t("worker.assessments.venueTbd")}</strong>
                  </span>
                </div>
              </div>

              {item.instructions && (
                <div className="mt-3 rounded-xl border border-blue-200 bg-blue-50 p-3 text-xs text-blue-950">
                  <strong>{t("worker.assessments.instructionsLabel")}: </strong>
                  {item.instructions}
                </div>
              )}

              {item.tasks.length > 0 && (
                <div className="mt-4">
                  <p className="text-xs font-bold uppercase tracking-wide text-slate-500">
                    {t("worker.assessments.nosTasksTitle")}
                  </p>
                  <ul className="mt-2 flex flex-wrap gap-2 text-xs">
                    {item.tasks.map((task) => (
                      <li
                        key={task.id}
                        className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 font-medium text-slate-700"
                      >
                        {task.nos_code}: {task.title}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
