import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  Eye,
  FolderCheck,
  History,
  Save,
  ShieldAlert,
  X,
} from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  getAdminRetentionSettings,
  getEvidenceAccessLog,
  getEvidenceHistory,
  listAdminEvidence,
  listAdminRejectedMissing,
  updateAdminRetentionSettings,
} from "../evidence/api";
import { EvidenceThumbnail } from "../evidence/EvidenceThumbnail";
import { EvidenceType } from "../evidence/types";
import { verificationStatusLabel } from "../evidence/verificationLabels";

type AdminTab = "all" | "gaps" | "retention";

export function AdminEvidencePage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [tab, setTab] = useState<AdminTab>("all");

  // Tab 1 filters & pagination
  const [statusFilter, setStatusFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState<EvidenceType | "">("");
  const [dupFilter, setDupFilter] = useState<"ALL" | "TRUE" | "FALSE">("ALL");
  const [listOffset, setListOffset] = useState(0);
  const pageSize = 20;

  // Tab 2 filters & pagination
  const [assnStatusFilter, setAssnStatusFilter] = useState("");
  const [gapOffset, setGapOffset] = useState(0);

  // Modal inspection state
  const [inspectEvidenceId, setInspectEvidenceId] = useState<number | null>(null);

  // Retention form state
  const [retentionDraft, setRetentionDraft] = useState<
    Record<EvidenceType, { days: string; notes: string }>
  >({
    VIDEO: { days: "1825", notes: "" },
    PHOTO: { days: "1825", notes: "" },
    AUDIO: { days: "1825", notes: "" },
    DOC: { days: "2555", notes: "" },
  });
  const [retentionReason, setRetentionReason] = useState("");
  const [savingRetention, setSavingRetention] = useState(false);

  const allEvidenceQuery = useQuery({
    queryKey: ["admin-evidence", statusFilter, typeFilter, dupFilter, listOffset],
    enabled: tab === "all",
    queryFn: ({ signal }) =>
      listAdminEvidence({
        status: statusFilter || undefined,
        type: typeFilter || undefined,
        possible_duplicate:
          dupFilter === "TRUE" ? true : dupFilter === "FALSE" ? false : undefined,
        limit: pageSize,
        offset: listOffset,
        signal,
      }),
  });

  const gapsQuery = useQuery({
    queryKey: ["admin-evidence-gaps", assnStatusFilter, gapOffset],
    enabled: tab === "gaps",
    queryFn: ({ signal }) =>
      listAdminRejectedMissing({
        assignment_status: assnStatusFilter || undefined,
        limit: pageSize,
        offset: gapOffset,
        signal,
      }),
  });

  const retentionQuery = useQuery({
    queryKey: ["admin-evidence-retention"],
    enabled: tab === "retention",
    queryFn: ({ signal }) => getAdminRetentionSettings(signal),
  });

  const inspectHistoryQuery = useQuery({
    queryKey: ["admin-inspect-history", inspectEvidenceId],
    enabled: inspectEvidenceId !== null,
    queryFn: ({ signal }) => getEvidenceHistory(inspectEvidenceId!, signal),
  });

  const inspectAccessQuery = useQuery({
    queryKey: ["admin-inspect-access", inspectEvidenceId],
    enabled: inspectEvidenceId !== null,
    queryFn: ({ signal }) => getEvidenceAccessLog(inspectEvidenceId!, signal),
  });

  useEffect(() => {
    if (!retentionQuery.data) return;
    setRetentionDraft((prev) => {
      const next = { ...prev };
      for (const row of retentionQuery.data) {
        next[row.evidence_type] = {
          days: String(row.retention_days),
          notes: row.notes ?? "",
        };
      }
      return next;
    });
  }, [retentionQuery.data]);

  const handleSaveRetention = async (e: FormEvent) => {
    e.preventDefault();
    const cleanReason = retentionReason.trim();
    if (cleanReason.length < 3) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: t("admin.evidence.retentionReasonRequired"),
      });
      return;
    }

    const types: EvidenceType[] = ["VIDEO", "PHOTO", "AUDIO", "DOC"];
    const items = types.map((et) => ({
      evidence_type: et,
      retention_days: Number(retentionDraft[et].days),
      notes: retentionDraft[et].notes.trim() || null,
    }));

    setSavingRetention(true);
    try {
      await updateAdminRetentionSettings({ items, reason: cleanReason });
      setRetentionReason("");
      await retentionQuery.refetch();
      pushToast({
        variant: "success",
        title: t("admin.evidence.retentionSavedTitle"),
        message: t("admin.evidence.retentionSavedMsg"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    } finally {
      setSavingRetention(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <FolderCheck className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("admin.evidence.pageTitle")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("admin.evidence.pageSubtitle")}</p>

        <div className="mt-4 flex flex-wrap gap-2 border-t border-slate-100 pt-4">
          {(
            [
              { id: "all" as const, label: t("admin.evidence.tabAll") },
              { id: "gaps" as const, label: t("admin.evidence.tabGaps") },
              { id: "retention" as const, label: t("admin.evidence.tabRetention") },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={`min-h-[42px] rounded-xl px-4 py-2 text-xs font-semibold ${
                tab === item.id
                  ? "bg-brand-600 text-white"
                  : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {/* Tab 1: All Evidence Browser */}
      {tab === "all" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <select
              aria-label="Filter by status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setListOffset(0);
              }}
              className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-xs font-medium"
            >
              <option value="">All statuses</option>
              <option value="PENDING_VERIFICATION">Pending verification</option>
              <option value="VERIFIED">Verified</option>
              <option value="REJECTED">Rejected</option>
              <option value="ADDITIONAL_EVIDENCE_REQUIRED">More evidence needed</option>
              <option value="PROCESSING">Processing</option>
              <option value="PROCESSING_FAILED">Processing failed</option>
              <option value="UPLOAD_FAILED">Upload failed</option>
              <option value="SUPERSEDED">Superseded</option>
            </select>

            <select
              aria-label="Filter by media type"
              value={typeFilter}
              onChange={(e) => {
                setTypeFilter(e.target.value as EvidenceType | "");
                setListOffset(0);
              }}
              className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-xs font-medium"
            >
              <option value="">All types</option>
              <option value="VIDEO">VIDEO</option>
              <option value="PHOTO">PHOTO</option>
              <option value="AUDIO">AUDIO</option>
              <option value="DOC">DOC</option>
            </select>

            <select
              aria-label="Filter by possible duplicate"
              value={dupFilter}
              onChange={(e) => {
                setDupFilter(e.target.value as "ALL" | "TRUE" | "FALSE");
                setListOffset(0);
              }}
              className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-xs font-medium"
            >
              <option value="ALL">All items (duplicate filter)</option>
              <option value="TRUE">Possible duplicates only</option>
              <option value="FALSE">Non-duplicates only</option>
            </select>
          </div>

          {allEvidenceQuery.isLoading ? (
            <LoadingState label={t("admin.evidence.loadingAll")} />
          ) : allEvidenceQuery.isError ? (
            <ErrorState
              title={t("common.errorTitle")}
              message={mapApiError(allEvidenceQuery.error).message}
              onRetry={() => void allEvidenceQuery.refetch()}
            />
          ) : (allEvidenceQuery.data?.items.length ?? 0) === 0 ? (
            <EmptyState
              title={t("admin.evidence.noItemsTitle")}
              description={t("admin.evidence.noItemsBody")}
            />
          ) : (
            <>
              <ul className="space-y-3">
                {allEvidenceQuery.data?.items.map((row) => {
                  const chip = verificationStatusLabel(row.evidence.status, t);
                  return (
                    <li
                      key={row.evidence.id}
                      className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
                    >
                      <div className="flex min-w-0 flex-1 items-start gap-3.5">
                        <EvidenceThumbnail
                          evidenceId={row.evidence.id}
                          type={row.evidence.type}
                          thumbnailCount={row.evidence.thumbnail_count}
                          status={row.evidence.status}
                        />
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono text-xs font-bold text-slate-800">
                              #{row.evidence.id} · {row.qualification_code} / {row.criterion_code}
                            </span>
                            <StatusChip label={row.evidence.type} tone="neutral" />
                            <StatusChip label={chip.label} tone={chip.tone} />
                            {row.possible_duplicate && (
                              <StatusChip label="Possible duplicate" tone="warning" />
                            )}
                          </div>
                          <p className="truncate text-sm font-semibold text-slate-900">
                            {row.evidence.original_filename}
                          </p>
                          <p className="text-xs text-slate-600">
                            Worker: {row.worker_name} · Assessor:{" "}
                            {row.assessor_name ?? "Unassigned"} · Assignment #{row.evidence.assignment_id} (
                            {row.assignment_status})
                          </p>
                          {row.latest_verification?.comment && (
                            <p className="whitespace-pre-wrap text-xs text-slate-700">
                              Latest note: {row.latest_verification.comment}
                            </p>
                          )}
                        </div>
                      </div>

                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() => setInspectEvidenceId(row.evidence.id)}
                      >
                        <Eye className="h-4 w-4" aria-hidden="true" />
                        <span>{t("admin.evidence.inspectLogsBtn")}</span>
                      </Button>
                    </li>
                  );
                })}
              </ul>

              <div className="flex items-center justify-between text-xs text-slate-600">
                <span>
                  Showing {listOffset + 1}–
                  {Math.min(listOffset + pageSize, allEvidenceQuery.data?.total ?? 0)} of{" "}
                  {allEvidenceQuery.data?.total ?? 0}
                </span>
                <div className="flex gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={listOffset === 0}
                    onClick={() => setListOffset(Math.max(0, listOffset - pageSize))}
                  >
                    Previous
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={listOffset + pageSize >= (allEvidenceQuery.data?.total ?? 0)}
                    onClick={() => setListOffset(listOffset + pageSize)}
                  >
                    Next
                  </Button>
                </div>
              </div>
            </>
          )}
        </div>
      )}

      {/* Tab 2: Rejected & Missing Gaps */}
      {tab === "gaps" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <select
              aria-label="Filter by assignment status"
              value={assnStatusFilter}
              onChange={(e) => {
                setAssnStatusFilter(e.target.value);
                setGapOffset(0);
              }}
              className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-xs font-medium"
            >
              <option value="">All active assignments</option>
              <option value="IN_PROGRESS">IN_PROGRESS</option>
              <option value="SUBMITTED_BY_ASSESSOR">SUBMITTED_BY_ASSESSOR</option>
              <option value="APPROVED">APPROVED</option>
              <option value="REJECTED">REJECTED</option>
            </select>
          </div>

          {gapsQuery.isLoading ? (
            <LoadingState label={t("admin.evidence.loadingGaps")} />
          ) : gapsQuery.isError ? (
            <ErrorState
              title={t("common.errorTitle")}
              message={mapApiError(gapsQuery.error).message}
              onRetry={() => void gapsQuery.refetch()}
            />
          ) : (gapsQuery.data?.items.length ?? 0) === 0 ? (
            <EmptyState
              title={t("admin.evidence.noGapsTitle")}
              description={t("admin.evidence.noGapsBody")}
            />
          ) : (
            <>
              <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-200 bg-slate-50 text-slate-700">
                    <tr>
                      <th className="px-4 py-3">Assignment / Worker</th>
                      <th className="px-4 py-3">Criterion</th>
                      <th className="px-4 py-3">Status Flags</th>
                      <th className="px-4 py-3">Latest Rejection Comment</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {gapsQuery.data?.items.map((item) => (
                      <tr key={`${item.assignment_id}-${item.criterion_id}`}>
                        <td className="px-4 py-3">
                          <p className="font-semibold text-slate-900">
                            #{item.assignment_id} ({item.assignment_status})
                          </p>
                          <p className="text-slate-600">
                            {item.worker_name} · {item.qualification_code}
                          </p>
                        </td>
                        <td className="px-4 py-3">
                          <p className="font-mono font-bold text-slate-800">{item.criterion_code}</p>
                          <p className="max-w-xs text-slate-600">{item.criterion_description}</p>
                        </td>
                        <td className="px-4 py-3 space-y-1">
                          {item.missing_usable_evidence && (
                            <StatusChip label="Missing usable evidence" tone="warning" />
                          )}
                          {item.rejected_count > 0 && (
                            <StatusChip label={`Rejected: ${item.rejected_count}`} tone="danger" />
                          )}
                          {item.additional_evidence_required_count > 0 && (
                            <StatusChip
                              label={`More needed: ${item.additional_evidence_required_count}`}
                              tone="warning"
                            />
                          )}
                        </td>
                        <td className="px-4 py-3 whitespace-pre-wrap text-slate-800">
                          {item.latest_rejection_comment ?? "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="flex items-center justify-between text-xs text-slate-600">
                <span>
                  Showing {gapOffset + 1}–
                  {Math.min(gapOffset + pageSize, gapsQuery.data?.total ?? 0)} of{" "}
                  {gapsQuery.data?.total ?? 0}
                </span>
                <div className="flex gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={gapOffset === 0}
                    onClick={() => setGapOffset(Math.max(0, gapOffset - pageSize))}
                  >
                    Previous
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={gapOffset + pageSize >= (gapsQuery.data?.total ?? 0)}
                    onClick={() => setGapOffset(gapOffset + pageSize)}
                  >
                    Next
                  </Button>
                </div>
              </div>
            </>
          )}
        </div>
      )}

      {/* Tab 3: Retention Policy Settings */}
      {tab === "retention" && (
        <div className="space-y-4">
          <div
            role="note"
            className="flex items-start gap-2.5 rounded-2xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950"
          >
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" aria-hidden="true" />
            <div>
              <p className="font-bold">{t("admin.evidence.retentionLegalWarningTitle")}</p>
              <p className="mt-0.5">{t("admin.evidence.retentionLegalWarningBody")}</p>
            </div>
          </div>

          {retentionQuery.isLoading ? (
            <LoadingState label={t("admin.evidence.loadingRetention")} />
          ) : retentionQuery.isError ? (
            <ErrorState
              title={t("common.errorTitle")}
              message={mapApiError(retentionQuery.error).message}
              onRetry={() => void retentionQuery.refetch()}
            />
          ) : (
            <form
              onSubmit={(e) => void handleSaveRetention(e)}
              className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm text-xs"
            >
              <div className="grid gap-4 sm:grid-cols-2">
                {(["VIDEO", "PHOTO", "AUDIO", "DOC"] as EvidenceType[]).map((et) => (
                  <div key={et} className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3.5">
                    <p className="font-bold text-slate-900">{et}</p>
                    <label className="block space-y-1">
                      <span className="font-semibold text-slate-700">
                        Retention days (30–3650)
                      </span>
                      <input
                        type="number"
                        min={30}
                        max={3650}
                        required
                        value={retentionDraft[et].days}
                        onChange={(e) =>
                          setRetentionDraft((prev) => ({
                            ...prev,
                            [et]: { ...prev[et], days: e.target.value },
                          }))
                        }
                        className="min-h-[38px] w-full rounded-lg border border-slate-300 bg-white px-2.5"
                      />
                    </label>
                    <label className="block space-y-1">
                      <span className="font-semibold text-slate-700">Policy note</span>
                      <input
                        type="text"
                        maxLength={500}
                        value={retentionDraft[et].notes}
                        onChange={(e) =>
                          setRetentionDraft((prev) => ({
                            ...prev,
                            [et]: { ...prev[et], notes: e.target.value },
                          }))
                        }
                        className="min-h-[38px] w-full rounded-lg border border-slate-300 bg-white px-2.5"
                      />
                    </label>
                  </div>
                ))}
              </div>

              <label className="block space-y-1">
                <span className="font-semibold text-slate-800">
                  {t("admin.evidence.retentionReasonLabel")}
                </span>
                <input
                  type="text"
                  required
                  minLength={3}
                  maxLength={500}
                  value={retentionReason}
                  onChange={(e) => setRetentionReason(e.target.value)}
                  placeholder={t("admin.evidence.retentionReasonPlaceholder")}
                  className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3"
                />
              </label>

              <Button type="submit" variant="primary" disabled={savingRetention}>
                <Save className="h-4 w-4" aria-hidden="true" />
                <span>{t("admin.evidence.saveRetentionBtn")}</span>
              </Button>
            </form>
          )}
        </div>
      )}

      {/* Inspection Modal (History & On-Demand Access Log) */}
      {inspectEvidenceId !== null && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
        >
          <div className="max-h-[85vh] w-full max-w-2xl space-y-4 overflow-y-auto rounded-2xl bg-white p-6 shadow-xl text-xs">
            <div className="flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
                <History className="h-4 w-4 text-brand-600" aria-hidden="true" />
                <span>Evidence #{inspectEvidenceId} — History & Access Logs</span>
              </h2>
              <button
                type="button"
                onClick={() => setInspectEvidenceId(null)}
                aria-label="Close"
                className="rounded-lg p-1.5 text-slate-600 hover:bg-slate-100"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            {inspectHistoryQuery.data?.possible_duplicate && (
              <div className="flex items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 p-2.5 text-amber-950">
                <ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>Flagged as possible cross-worker duplicate.</span>
              </div>
            )}

            <div>
              <p className="font-bold text-slate-800">Verification Decisions</p>
              {(inspectHistoryQuery.data?.verifications.length ?? 0) === 0 ? (
                <p className="mt-1 text-slate-500">None recorded yet.</p>
              ) : (
                <ul className="mt-1.5 space-y-1.5">
                  {inspectHistoryQuery.data?.verifications.map((v) => (
                    <li key={v.id} className="rounded-lg border border-slate-200 bg-slate-50 p-2">
                      <span className="font-semibold">{v.decision}</span> by{" "}
                      {v.verifier_name ?? v.verifier_id} ({new Date(v.created_at).toLocaleString()})
                      {v.decided_after_submission && " [Decided after submission]"}
                      {v.comment && <p className="mt-1 whitespace-pre-wrap">{v.comment}</p>}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div>
              <p className="font-bold text-slate-800">Access Log Entries (signed-URL issuances)</p>
              {inspectAccessQuery.isLoading ? (
                <p className="mt-1 text-slate-500">Loading access logs...</p>
              ) : (inspectAccessQuery.data?.length ?? 0) === 0 ? (
                <p className="mt-1 text-slate-500">No access logs recorded.</p>
              ) : (
                <ul className="mt-1.5 space-y-1">
                  {inspectAccessQuery.data?.map((log) => (
                    <li key={log.id} className="rounded-lg border border-slate-200 bg-slate-50 p-2">
                      <span className="font-mono font-semibold">{log.action}</span> · actor #
                      {log.actor_id} · {new Date(log.accessed_at).toLocaleString()}
                      {log.ip ? ` · ${log.ip}` : ""}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
