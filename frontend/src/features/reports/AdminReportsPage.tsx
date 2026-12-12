import {
  AlertTriangle,
  Ban,
  FileText,
  RotateCcw,
  ShieldAlert,
  UserCheck,
  UserPlus,
} from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  useAdminReportsListQuery,
  useAdminReviewersQuery,
  useAssignReviewerMutation,
  useRetryReportPdfMutation,
  useRevokeTokenMutation,
} from "./api";

export function AdminReportsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [statusFilter, setStatusFilter] = useState("");
  const [pdfFilter, setPdfFilter] = useState("");
  const [assignAssignmentId, setAssignAssignmentId] = useState<string>("");
  const [assignReviewerId, setAssignReviewerId] = useState<string>("");

  const reviewersQuery = useAdminReviewersQuery();
  const listQuery = useAdminReportsListQuery({
    status: statusFilter || undefined,
    pdf_status: pdfFilter || undefined,
  });
  const assignMut = useAssignReviewerMutation();
  const revokeMut = useRevokeTokenMutation();
  const retryMut = useRetryReportPdfMutation(0);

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

  const handleAssignReviewer = async (e: FormEvent) => {
    e.preventDefault();
    const aId = Number(assignAssignmentId);
    const rId = Number(assignReviewerId);
    if (!Number.isFinite(aId) || aId <= 0 || !Number.isFinite(rId) || rId <= 0) return;
    try {
      await assignMut.mutateAsync({ assignmentId: aId, reviewerUserId: rId });
      pushToast({
        variant: "success",
        title: t("reports.admin.title"),
        message: t("reports.admin.reviewerAssignedMsg"),
      });
    } catch (err) {
      showError(err);
    }
  };

  const handleRevoke = async (tokenId: number) => {
    try {
      await revokeMut.mutateAsync(tokenId);
      pushToast({
        variant: "info",
        title: t("reports.admin.title"),
        message: t("reports.admin.tokenRevokedMsg"),
      });
    } catch (err) {
      showError(err);
    }
  };

  const handleRetry = async (reportId: number) => {
    try {
      await retryMut.mutateAsync(reportId);
      pushToast({
        variant: "info",
        title: t("reports.admin.title"),
        message: t("reports.assessor.retryStarted"),
      });
    } catch (err) {
      showError(err);
    }
  };

  const reviewers = reviewersQuery.data ?? [];
  const reports = listQuery.data ?? [];

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <FileText className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("reports.admin.title")}</span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">{t("reports.admin.subtitle")}</p>
          </div>
          <Link
            to="/admin/users"
            className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-brand-300 bg-brand-50 px-4 py-2 text-sm font-semibold text-brand-800 hover:bg-brand-100"
          >
            <UserPlus className="h-4 w-4" aria-hidden="true" />
            <span>{t("reports.admin.manageReviewersLink")}</span>
          </Link>
        </div>

        <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-950">
          <div className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <p>{t("reports.admin.adminBoundaryNotice")}</p>
          </div>
        </div>
      </section>

      {/* Awarding Reviewer Roster & Assignment */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="flex items-center gap-2 text-lg font-bold text-slate-900">
          <UserCheck className="h-5 w-5 text-brand-600" aria-hidden="true" />
          <span>{t("reports.admin.assignReviewerHeading")}</span>
        </h2>

        <form
          onSubmit={(e) => void handleAssignReviewer(e)}
          className="mt-4 grid gap-3 sm:grid-cols-3"
        >
          <input
            type="number"
            min={1}
            required
            aria-label={t("reports.admin.assignmentIdLabel")}
            value={assignAssignmentId}
            onChange={(e) => setAssignAssignmentId(e.target.value)}
            placeholder={t("reports.admin.assignmentIdPlaceholder")}
            className="min-h-[44px] rounded-xl border border-slate-300 px-3 text-sm"
          />
          <select
            required
            aria-label={t("reports.admin.selectReviewerLabel")}
            value={assignReviewerId}
            onChange={(e) => setAssignReviewerId(e.target.value)}
            className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
          >
            <option value="">{t("reports.admin.selectReviewerPlaceholder")}</option>
            {reviewers
              .filter((r) => r.status === "ACTIVE")
              .map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name} ({r.email || r.mobile || `#${r.id}`})
                </option>
              ))}
          </select>
          <Button type="submit" variant="primary" disabled={assignMut.isPending}>
            {t("reports.admin.assignBtn")}
          </Button>
        </form>

        <div className="mt-4">
          <p className="text-xs font-bold uppercase text-slate-500">
            {t("reports.admin.activeReviewersHeading")} ({reviewers.length})
          </p>
          {reviewers.length === 0 ? (
            <p className="mt-1 text-xs text-slate-600">{t("reports.admin.noReviewers")}</p>
          ) : (
            <ul className="mt-2 flex flex-wrap gap-2 text-xs">
              {reviewers.map((r) => (
                <li
                  key={r.id}
                  className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 font-medium text-slate-800"
                >
                  {r.name} • {r.status} {r.mfa_enabled ? "• MFA" : ""}
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      {/* Read-Only Report List */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-bold text-slate-900">{t("reports.admin.reportsListTitle")}</h2>
          <div className="flex flex-wrap gap-2">
            <select
              aria-label={t("reports.admin.filterStatus")}
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            >
              <option value="">{t("reports.admin.allStatuses")}</option>
              <option value="DRAFT">DRAFT</option>
              <option value="SUBMITTED">SUBMITTED</option>
              <option value="FINAL">FINAL</option>
              <option value="SUPERSEDED">SUPERSEDED</option>
            </select>
            <select
              aria-label={t("reports.admin.filterPdfStatus")}
              value={pdfFilter}
              onChange={(e) => setPdfFilter(e.target.value)}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            >
              <option value="">{t("reports.admin.allPdfStatuses")}</option>
              <option value="PENDING">PENDING</option>
              <option value="READY">READY</option>
              <option value="FAILED">FAILED</option>
            </select>
          </div>
        </div>

        {listQuery.isLoading ? (
          <LoadingState />
        ) : listQuery.error ? (
          <ErrorState
            message={mapApiError(listQuery.error).message}
            onRetry={() => void listQuery.refetch()}
          />
        ) : reports.length === 0 ? (
          <EmptyState description={t("reports.admin.emptyList")} />
        ) : (
          <div className="mt-4 overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead className="bg-slate-50 font-bold uppercase text-slate-600">
                <tr>
                  <th className="px-3 py-2">Report / Assmt</th>
                  <th className="px-3 py-2">{t("reports.common.status")}</th>
                  <th className="px-3 py-2">PDF</th>
                  <th className="px-3 py-2">{t("reports.admin.colReviewers")}</th>
                  <th className="px-3 py-2">{t("reports.common.contentHash")}</th>
                  <th className="px-3 py-2">{t("reports.admin.colToken")}</th>
                  <th className="px-3 py-2">{t("admin.users.colActions")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {reports.map((row) => (
                  <tr key={row.report_id}>
                    <td className="px-3 py-3">
                      <span className="font-bold text-slate-900">
                        #{row.report_id} (v{row.version})
                      </span>
                      <div className="text-slate-600">
                        {t("reports.admin.assignmentShort", { id: row.assignment_id })} •{" "}
                        {row.assignment_status}
                      </div>
                    </td>
                    <td className="px-3 py-3">
                      <StatusChip label={row.status} tone={row.status === "FINAL" ? "success" : "info"} />
                      {row.decision && (
                        <div className="mt-1 font-semibold text-slate-700">{row.decision}</div>
                      )}
                    </td>
                    <td className="px-3 py-3">
                      <StatusChip
                        label={row.pdf_status}
                        tone={
                          row.pdf_status === "READY"
                            ? "success"
                            : row.pdf_status === "FAILED"
                              ? "danger"
                              : "warning"
                        }
                      />
                    </td>
                    <td className="px-3 py-3">
                      {row.awaiting_reviewer_assignment ? (
                        <div className="inline-flex items-center gap-1 rounded-md bg-amber-100 px-2 py-1 font-semibold text-amber-900">
                          <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>{t("reports.assessor.awaitingReviewerChip")}</span>
                        </div>
                      ) : (
                        <span>{row.assigned_reviewer_count}</span>
                      )}
                    </td>
                    <td className="px-3 py-3 font-mono">{row.content_hash.slice(0, 14)}...</td>
                    <td className="px-3 py-3">
                      {row.verification_token_id ? (
                        <div>
                          <StatusChip
                            label={
                              row.verification_token_revoked_at
                                ? t("reports.admin.tokenRevokedLabel")
                                : t("reports.admin.tokenActiveLabel")
                            }
                            tone={row.verification_token_revoked_at ? "danger" : "success"}
                          />
                          <div className="mt-1 text-[11px] text-slate-500">
                            {t("reports.admin.useCountLabel", {
                              count: row.verification_token_use_count,
                            })}
                          </div>
                        </div>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="px-3 py-3">
                      <div className="flex flex-wrap gap-2">
                        {row.pdf_status === "FAILED" && (
                          <Button
                            type="button"
                            variant="secondary"
                            className="min-h-[36px] px-3 py-1 text-xs"
                            onClick={() => void handleRetry(row.report_id)}
                          >
                            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>{t("reports.assessor.retryPdfBtn")}</span>
                          </Button>
                        )}
                        {row.verification_token_id && !row.verification_token_revoked_at && (
                          <Button
                            type="button"
                            variant="danger"
                            className="min-h-[36px] px-3 py-1 text-xs"
                            disabled={revokeMut.isPending}
                            onClick={() => void handleRevoke(row.verification_token_id!)}
                          >
                            <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>{t("reports.admin.revokeTokenBtn")}</span>
                          </Button>
                        )}
                        {row.awaiting_reviewer_assignment && (
                          <Button
                            type="button"
                            variant="secondary"
                            className="min-h-[36px] px-3 py-1 text-xs"
                            onClick={() => setAssignAssignmentId(String(row.assignment_id))}
                          >
                            {t("reports.admin.selectForAssignBtn")}
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
