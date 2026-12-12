import { Award, ChevronRight, Upload } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { EmptyState, ErrorState, LoadingState } from "../../../components/StateViews";
import { ChipTone, StatusChip } from "../../../components/StatusChip";
import { mapApiError } from "../../../services/errorMapper";
import { EmbeddingStatus, useAdminQualificationsQuery, VersionStatus } from "./api";

function versionTone(status: VersionStatus): ChipTone {
  if (status === "ACTIVE") return "success";
  if (status === "DRAFT") return "warning";
  return "neutral";
}

function embeddingTone(status: EmbeddingStatus): ChipTone {
  if (status === "DONE") return "success";
  if (status === "FAILED") return "danger";
  return "info";
}

export function AdminQualificationsPage() {
  const { t } = useTranslation();
  const query = useAdminQualificationsQuery();

  if (query.isLoading) return <LoadingState />;
  if (query.error) {
    const mapped = mapApiError(query.error);
    return <ErrorState message={mapped.message} onRetry={() => void query.refetch()} />;
  }

  const qualifications = query.data ?? [];

  return (
    <div className="space-y-6">
      <section className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
            <Award className="h-6 w-6 text-brand-600" aria-hidden="true" />
            <span>{t("admin.qualifications.title")}</span>
          </h1>
          <p className="mt-1 text-sm text-slate-600">{t("admin.qualifications.subtitle")}</p>
        </div>

        <Link
          to="/admin/qualifications/import"
          className="inline-flex min-h-[48px] items-center gap-2 rounded-xl bg-brand-600 px-5 py-2.5 text-base font-semibold text-white shadow-sm hover:bg-brand-700"
        >
          <Upload className="h-5 w-5" aria-hidden="true" />
          <span>{t("admin.qualifications.importCta")}</span>
        </Link>
      </section>

      {qualifications.length === 0 ? (
        <EmptyState description={t("admin.qualifications.empty")} />
      ) : (
        <div className="space-y-4">
          {qualifications.map((qual) => (
            <article
              key={qual.id}
              className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded-lg bg-slate-100 px-2.5 py-0.5 text-xs font-bold text-slate-700">
                      {qual.code}
                    </span>
                    {qual.is_illustrative && (
                      <StatusChip label={t("admin.qualifications.illustrativeBadge")} tone="warning" />
                    )}
                    <StatusChip label={qual.status} tone={qual.status === "ACTIVE" ? "success" : "neutral"} />
                  </div>
                  <h2 className="mt-2 text-lg font-bold text-slate-900">{qual.title}</h2>
                  <p className="mt-1 text-sm text-slate-600">
                    {qual.sector} • {t("admin.qualifications.nsqfLabel")}:{" "}
                    <span className="font-semibold text-slate-800">
                      {qual.nsqf_level !== null ? qual.nsqf_level : t("admin.qualifications.nsqfNotSet")}
                    </span>
                  </p>
                </div>

                <Link
                  to={`/admin/qualifications/${qual.id}`}
                  className="inline-flex min-h-[44px] items-center gap-1 rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-50"
                >
                  <span>{t("admin.qualifications.viewDetail")}</span>
                  <ChevronRight className="h-4 w-4" aria-hidden="true" />
                </Link>
              </div>

              <div className="mt-4 border-t border-slate-100 pt-3">
                <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
                  {t("admin.qualifications.versionsTitle")}
                </p>
                <div className="flex flex-wrap gap-2">
                  {qual.versions.map((ver) => (
                    <div
                      key={ver.id}
                      className="flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs"
                    >
                      <span className="font-bold text-slate-900">v{ver.version}</span>
                      <StatusChip label={ver.status} tone={versionTone(ver.status)} />
                      <StatusChip
                        label={`${t("admin.qualifications.embeddingsShort")}: ${ver.embedding_status}`}
                        tone={embeddingTone(ver.embedding_status)}
                      />
                    </div>
                  ))}
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
