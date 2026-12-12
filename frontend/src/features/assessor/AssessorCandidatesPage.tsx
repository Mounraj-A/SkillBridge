import { Award, Calendar, ClipboardCheck, FileText, PlayCircle, Search, Users } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { Button } from "../../components/Button";
import { useLowDataMode } from "../../components/lowDataMode";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { mapApiError } from "../../services/errorMapper";
import { useAssessorCandidatesQuery } from "./api";

const STATUS_OPTIONS = [
  "",
  "PROFILE_SUBMITTED",
  "QUALIFICATION_UNDER_REVIEW",
  "ASSESSMENT_ASSIGNED",
  "SCHEDULED",
  "IN_PROGRESS",
  "SUBMITTED_BY_ASSESSOR",
  "APPROVED",
  "REJECTED",
  "REASSESSMENT_REQUIRED",
];

export function AssessorCandidatesPage() {
  const { t } = useTranslation();
  const { profile } = useLowDataMode();
  const [searchText, setSearchText] = useState("");
  const [tradeFilter, setTradeFilter] = useState("");
  const [qualFilter, setQualFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [page, setPage] = useState(1);

  const query = useAssessorCandidatesQuery({
    q: searchText.trim() || undefined,
    trade: tradeFilter.trim() || undefined,
    qualification: qualFilter.trim() || undefined,
    status: statusFilter || undefined,
    page,
    page_size: profile.pageSize,
  });

  const data = query.data;
  const items = data?.items ?? [];
  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <Users className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("assessor.candidates.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("assessor.candidates.subtitle")}</p>

        <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="block">
            <span className="mb-1 block text-xs font-semibold text-slate-700">
              {t("assessor.candidates.searchLabel")}
            </span>
            <div className="relative">
              <Search
                className="pointer-events-none absolute left-3 top-3.5 h-4 w-4 text-slate-400"
                aria-hidden="true"
              />
              <input
                type="search"
                value={searchText}
                onChange={(e) => {
                  setSearchText(e.target.value);
                  setPage(1);
                }}
                placeholder={t("assessor.candidates.searchPlaceholder")}
                className="min-h-[44px] w-full rounded-xl border border-slate-300 pl-9 pr-3 py-2 text-sm"
              />
            </div>
          </label>

          <label className="block">
            <span className="mb-1 block text-xs font-semibold text-slate-700">
              {t("assessor.candidates.tradeFilterLabel")}
            </span>
            <input
              type="text"
              value={tradeFilter}
              onChange={(e) => {
                setTradeFilter(e.target.value);
                setPage(1);
              }}
              placeholder={t("assessor.candidates.tradeFilterPlaceholder")}
              className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
            />
          </label>

          <label className="block">
            <span className="mb-1 block text-xs font-semibold text-slate-700">
              {t("assessor.candidates.qualFilterLabel")}
            </span>
            <input
              type="text"
              value={qualFilter}
              onChange={(e) => {
                setQualFilter(e.target.value);
                setPage(1);
              }}
              placeholder={t("assessor.candidates.qualFilterPlaceholder")}
              className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
            />
          </label>

          <label className="block">
            <span className="mb-1 block text-xs font-semibold text-slate-700">
              {t("assessor.candidates.statusFilterLabel")}
            </span>
            <select
              aria-label={t("assessor.candidates.statusFilterLabel")}
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
              className="min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="">{t("assessor.candidates.allStatuses")}</option>
              {STATUS_OPTIONS.filter(Boolean).map((st) => (
                <option key={st} value={st}>
                  {st}
                </option>
              ))}
            </select>
          </label>
        </div>
      </section>

      {query.isLoading ? (
        <LoadingState />
      ) : query.error ? (
        <ErrorState
          message={mapApiError(query.error).backendMessage || mapApiError(query.error).message}
          onRetry={() => void query.refetch()}
        />
      ) : items.length === 0 ? (
        <EmptyState description={t("assessor.candidates.empty")} />
      ) : (
        <div className="space-y-4">
          {items.map((c) => (
            <article
              key={c.assignment_id}
              className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-bold text-slate-600">
                      #{c.assignment_id}
                    </span>
                    <StatusChip
                      label={c.status}
                      tone={
                        c.status === "SCHEDULED" || c.status === "APPROVED"
                          ? "success"
                          : c.status === "CANCELLED" || c.status === "REJECTED"
                            ? "danger"
                            : "info"
                      }
                    />
                    <StatusChip label={c.mode} tone="neutral" />
                    {c.choice_status && (
                      <StatusChip
                        label={c.choice_status}
                        tone={
                          c.choice_status === "CONFIRMED_BY_ASSESSOR"
                            ? "success"
                            : c.choice_status === "REJECTED_BY_ASSESSOR"
                              ? "danger"
                              : "warning"
                        }
                      />
                    )}
                    {c.is_illustrative && (
                      <StatusChip
                        label={t("worker.qualifications.illustrativeBadge")}
                        tone="warning"
                      />
                    )}
                  </div>
                  <h2 className="mt-2 text-lg font-bold text-slate-900">{c.worker_name}</h2>
                  <p className="text-sm text-slate-700">
                    {c.worker_trade ?? t("assessor.candidates.noTrade")} •{" "}
                    {c.worker_location ?? t("assessor.candidates.noLocation")}
                  </p>
                  <p className="mt-1 text-xs text-slate-600">
                    {c.qualification_code} (v{c.qualification_version}) — {c.qualification_title}
                  </p>
                  {c.scheduled_at && (
                    <p className="mt-1 text-xs font-medium text-emerald-800">
                      {t("assessor.candidates.scheduledFor", {
                        date: new Date(c.scheduled_at).toLocaleString(),
                        duration: c.duration_minutes,
                      })}
                    </p>
                  )}
                </div>

                <div className="flex flex-wrap gap-2">
                  <Link
                    to={`/assessor/candidates/${c.assignment_id}`}
                    className="inline-flex min-h-[44px] items-center rounded-xl bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
                  >
                    {t("assessor.candidates.openDetailBtn")}
                  </Link>
                  <Link
                    to={`/assessor/candidates/${c.assignment_id}/qualification`}
                    className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-300 px-3.5 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-100"
                  >
                    <Award className="h-4 w-4" aria-hidden="true" />
                    <span>{t("assessor.candidates.reviewQualBtn")}</span>
                  </Link>
                  <Link
                    to={`/assessor/schedule?assignmentId=${c.assignment_id}`}
                    className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-300 px-3.5 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-100"
                  >
                    <Calendar className="h-4 w-4" aria-hidden="true" />
                    <span>{t("assessor.candidates.scheduleBtn")}</span>
                  </Link>
                  {c.status === "SCHEDULED" && (
                    <Link
                      to={`/assessor/candidates/${c.assignment_id}/start`}
                      className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-sm font-semibold text-white hover:bg-emerald-700"
                    >
                      <PlayCircle className="h-4 w-4" aria-hidden="true" />
                      <span>{t("assessor.candidates.startBtn")}</span>
                    </Link>
                  )}
                  {(c.status === "IN_PROGRESS" || c.status === "SUBMITTED_BY_ASSESSOR") && (
                    <Link
                      to={`/assessor/candidates/${c.assignment_id}/checklist`}
                      className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-brand-300 bg-brand-50 px-3.5 py-2 text-sm font-semibold text-brand-800 hover:bg-brand-100"
                    >
                      <ClipboardCheck className="h-4 w-4" aria-hidden="true" />
                      <span>{t("assessor.candidates.checklistBtn")}</span>
                    </Link>
                  )}
                  {(c.status === "GAP_ANALYSIS_DONE" ||
                    c.status === "AWAITING_FINAL_DECISION" ||
                    c.status === "APPROVED" ||
                    c.status === "REJECTED" ||
                    c.status === "REASSESSMENT_REQUIRED") && (
                    <Link
                      to={`/assessor/candidates/${c.assignment_id}/reports`}
                      className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-300 bg-slate-50 px-3.5 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-100"
                    >
                      <FileText className="h-4 w-4" aria-hidden="true" />
                      <span>{t("assessor.reports.openReportsBtn")}</span>
                    </Link>
                  )}
                </div>
              </div>
            </article>
          ))}

          {totalPages > 1 && (
            <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-white px-4 py-3 text-sm">
              <span>
                {t("assessor.candidates.pageInfo", {
                  page,
                  totalPages,
                  total: data?.total ?? 0,
                })}
              </span>
              <div className="flex gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                >
                  {t("assessor.candidates.prevBtn")}
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  disabled={page >= totalPages}
                  onClick={() => setPage((p) => p + 1)}
                >
                  {t("assessor.candidates.nextBtn")}
                </Button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
