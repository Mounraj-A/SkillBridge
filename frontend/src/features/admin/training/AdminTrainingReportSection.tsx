import { Download, FileBarChart } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../../components/StateViews";
import { useToastStore } from "../../../components/toastStore";
import { mapApiError } from "../../../services/errorMapper";
import {
  downloadAdminCompletionCsv,
  useAdminCompletionReportQuery,
} from "../../training/api";

export function AdminTrainingReportSection() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const [page, setPage] = useState(1);
  const [downloading, setDownloading] = useState(false);

  const reportQuery = useAdminCompletionReportQuery({ page, page_size: 20 });

  if (reportQuery.isLoading) return <LoadingState />;
  if (reportQuery.error) {
    const mapped = mapApiError(reportQuery.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void reportQuery.refetch()}
      />
    );
  }

  const report = reportQuery.data;
  if (!report) return null;

  const handleDownloadCsv = async () => {
    setDownloading(true);
    try {
      await downloadAdminCompletionCsv();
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
    } finally {
      setDownloading(false);
    }
  };

  const totalPages = Math.max(1, Math.ceil(report.total / report.page_size));

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="flex items-center gap-2 text-lg font-bold text-slate-900">
              <FileBarChart className="h-5 w-5 text-brand-600" aria-hidden="true" />
              <span>{t("admin.training.reportHeading")}</span>
            </h2>
            <p className="mt-1 text-xs text-slate-600">{t("admin.training.reportSubtitle")}</p>
          </div>
          <Button
            className="min-h-[44px] px-4 py-2 text-sm"
            disabled={downloading}
            onClick={() => void handleDownloadCsv()}
          >
            <Download className="mr-1.5 h-4 w-4" aria-hidden="true" />
            <span>{t("admin.training.downloadCsvBtn")}</span>
          </Button>
        </div>

        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
            <p className="text-slate-500">{t("admin.training.overallCompletedLabel")}</p>
            <p className="mt-1 text-lg font-bold text-slate-900">
              {report.overall_completed_count}
            </p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
            <p className="text-slate-500">{t("admin.training.overallWithoutProofLabel")}</p>
            <p className="mt-1 text-lg font-bold text-slate-900">
              {report.overall_confirmed_without_proof_count}
            </p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
            <p className="text-slate-500">{t("admin.training.overallAvgHoursLabel")}</p>
            <p className="mt-1 text-lg font-bold text-slate-900">
              {report.overall_avg_completion_hours !== null
                ? `${report.overall_avg_completion_hours} h`
                : "—"}
            </p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
            <p className="text-slate-500">{t("admin.training.overallMedianHoursLabel")}</p>
            <p className="mt-1 text-lg font-bold text-slate-900">
              {report.overall_median_completion_hours !== null
                ? `${report.overall_median_completion_hours} h`
                : "—"}
            </p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
            <p className="text-slate-500">{t("admin.training.overallExcludedLabel")}</p>
            <p className="mt-1 text-lg font-bold text-slate-900">
              {report.overall_excluded_duration_count}
            </p>
          </div>
        </div>

        {report.items.length === 0 ? (
          <div className="mt-4">
            <EmptyState description={t("admin.training.reportEmpty")} />
          </div>
        ) : (
          <div className="mt-5 overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead className="bg-slate-50 font-semibold text-slate-600">
                <tr>
                  <th className="px-3 py-2">{t("admin.training.colModule")}</th>
                  <th className="px-3 py-2">{t("admin.training.colProvider")}</th>
                  <th className="px-3 py-2">{t("admin.training.colTotal")}</th>
                  <th className="px-3 py-2">{t("admin.training.colCompleted")}</th>
                  <th className="px-3 py-2">{t("admin.training.colWithoutProof")}</th>
                  <th className="px-3 py-2">{t("admin.training.colAvgHours")}</th>
                  <th className="px-3 py-2">{t("admin.training.colMedianHours")}</th>
                  <th className="px-3 py-2">{t("admin.training.colExcluded")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {report.items.map((row) => (
                  <tr key={`${row.module_code}-${row.provider_id}`}>
                    <td className="px-3 py-2 font-medium text-slate-900">
                      {row.module_code} — {row.module_title}
                    </td>
                    <td className="px-3 py-2 text-slate-700">
                      {row.provider_name} ({row.provider_city})
                    </td>
                    <td className="px-3 py-2">{row.total_enrolments}</td>
                    <td className="px-3 py-2 font-semibold text-emerald-700">
                      {row.completed_count}
                    </td>
                    <td className="px-3 py-2">{row.confirmed_without_proof_count}</td>
                    <td className="px-3 py-2">
                      {row.avg_completion_hours !== null ? `${row.avg_completion_hours} h` : "—"}
                    </td>
                    <td className="px-3 py-2">
                      {row.median_completion_hours !== null
                        ? `${row.median_completion_hours} h`
                        : "—"}
                    </td>
                    <td className="px-3 py-2">{row.excluded_duration_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {totalPages > 1 && (
          <div className="mt-4 flex items-center justify-end gap-2">
            <Button
              className="min-h-[38px] px-3 py-1.5 text-xs"
              variant="secondary"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              {t("assessor.candidates.prevBtn")}
            </Button>
            <span className="text-xs text-slate-600">
              {page} / {totalPages}
            </span>
            <Button
              className="min-h-[38px] px-3 py-1.5 text-xs"
              variant="secondary"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            >
              {t("assessor.candidates.nextBtn")}
            </Button>
          </div>
        )}
      </section>
    </div>
  );
}
