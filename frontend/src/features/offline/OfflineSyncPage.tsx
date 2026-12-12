import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardCopy,
  CloudOff,
  GitMerge,
  Lock,
  RefreshCw,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { useAuthStore } from "../auth/store";
import {
  getOfflinePendingSummary,
  OFFLINE_STATUS_EVENT,
  OfflinePendingSummary,
  StoredOfflineObservationEntry,
  StoredOfflineResultEntry,
} from "./offlineScoringService";
import {
  listSyncConflicts,
  SyncConflictAssessorRead,
  SyncConflictResolution,
} from "./syncApi";
import {
  discardRejectedLocalItem,
  listRejectedLocalItems,
  resolveConflictAndSyncLocal,
  runSyncAll,
} from "./syncEngine";
import { useOfflineVaultStore } from "./useOfflineVaultStore";
import { useSyncStore } from "./useSyncStore";
import { initVaultStatusForUser } from "./vaultService";

function formatConflictReason(reasonCode: string): string {
  switch (reasonCode) {
    case "VERSION_MISMATCH":
      return "Another update changed this criterion on the server while you were offline.";
    case "ASSIGNMENT_SUBMITTED":
      return "This assessment was already submitted. Submitted assessments cannot be edited directly offline.";
    case "ASSIGNMENT_NOT_IN_PROGRESS":
      return "This assessment is no longer IN_PROGRESS on the server (for example, it was cancelled or moved out of scoring).";
    default:
      return reasonCode;
  }
}

function renderSnapshotSummary(snapshot: Record<string, unknown>, isObservation: boolean): string {
  if (!snapshot || Object.keys(snapshot).length === 0) {
    return "No value recorded";
  }
  if (isObservation) {
    const text = snapshot.text ?? snapshot.observation ?? snapshot.status;
    return typeof text === "string" && text.length > 0 ? text : JSON.stringify(snapshot);
  }
  const parts: string[] = [];
  if (snapshot.version !== undefined && snapshot.version !== null) {
    parts.push(`v${String(snapshot.version)}`);
  } else if (snapshot.base_version !== undefined && snapshot.base_version !== null) {
    parts.push(`base v${String(snapshot.base_version)}`);
  }
  if (snapshot.score !== undefined && snapshot.score !== null) {
    parts.push(`Score: ${String(snapshot.score)}`);
  }
  if (snapshot.outcome !== undefined && snapshot.outcome !== null) {
    parts.push(`Outcome: ${String(snapshot.outcome)}`);
  }
  if (snapshot.is_borderline) parts.push("Borderline");
  if (snapshot.needs_more_evidence) parts.push("Needs more evidence");
  if (typeof snapshot.observation === "string" && snapshot.observation.trim().length > 0) {
    parts.push(`Note: ${snapshot.observation}`);
  }
  if (parts.length === 0 && typeof snapshot.status === "string") {
    return `Status: ${snapshot.status}`;
  }
  return parts.length > 0 ? parts.join(" · ") : JSON.stringify(snapshot);
}

export function OfflineSyncPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const queryClient = useQueryClient();
  const { user, accessToken } = useAuthStore();
  const effectiveUserId = user?.id ?? null;

  const { status: vaultStatus } = useOfflineVaultStore();
  const syncStore = useSyncStore();

  const [summary, setSummary] = useState<OfflinePendingSummary>({
    packagesCount: 0,
    pendingResultsCount: 0,
    pendingObservationsCount: 0,
    pendingEvidenceCount: 0,
    totalPendingCount: 0,
    syncingCount: 0,
    conflictCount: 0,
    rejectedCount: 0,
    lastDownloadedAt: null,
    lastSyncedAt: null,
    earliestExpiresAt: null,
    hasExpiredOrExpiringSoon: false,
    allSyncedClean: false,
  });
  const [rejectedItems, setRejectedItems] = useState<{
    results: Array<StoredOfflineResultEntry & { assignment_id: number }>;
    observations: StoredOfflineObservationEntry[];
  }>({ results: [], observations: [] });

  const [notesByConflictId, setNotesByConflictId] = useState<Record<number, string>>({});
  const [resolvingId, setResolvingId] = useState<number | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [showResolvedHistory, setShowResolvedHistory] = useState(false);

  const [isOnline, setIsOnline] = useState<boolean>(() =>
    typeof navigator !== "undefined" ? navigator.onLine : true,
  );
  useEffect(() => {
    const onOnline = () => setIsOnline(true);
    const onOffline = () => setIsOnline(false);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, []);

  const refreshLocalState = useCallback(async () => {
    if (!effectiveUserId) return;
    try {
      const nextSummary = await getOfflinePendingSummary(effectiveUserId);
      setSummary(nextSummary);
    } catch {
      // Ignore if IndexedDB unavailable
    }
    if (vaultStatus === "UNLOCKED") {
      try {
        const rej = await listRejectedLocalItems(effectiveUserId);
        setRejectedItems(rej);
      } catch {
        setRejectedItems({ results: [], observations: [] });
      }
    } else {
      setRejectedItems({ results: [], observations: [] });
    }
  }, [effectiveUserId, vaultStatus]);

  useEffect(() => {
    if (!effectiveUserId) return;
    void initVaultStatusForUser(effectiveUserId).catch(() => undefined);
    void refreshLocalState();
    const handler = () => void refreshLocalState();
    window.addEventListener(OFFLINE_STATUS_EVENT, handler);
    return () => window.removeEventListener(OFFLINE_STATUS_EVENT, handler);
  }, [effectiveUserId, refreshLocalState]);

  const openConflictsQuery = useQuery({
    queryKey: ["sync-conflicts", "OPEN", effectiveUserId],
    queryFn: () => listSyncConflicts({ status: "OPEN" }),
    enabled: Boolean(accessToken && effectiveUserId && isOnline),
  });

  // Re-fetch conflicts whenever background/banner sync finishes or conflict counts update.
  useEffect(() => {
    if (!accessToken || !isOnline || !effectiveUserId) return;
    if (syncStore.status === "IDLE") {
      void queryClient.invalidateQueries({ queryKey: ["sync-conflicts"] });
    }
  }, [
    accessToken,
    effectiveUserId,
    isOnline,
    queryClient,
    summary.conflictCount,
    syncStore.lastSyncedAt,
    syncStore.openConflictsCount,
    syncStore.status,
  ]);

  const resolvedConflictsQuery = useQuery({
    queryKey: ["sync-conflicts", "RESOLVED", effectiveUserId],
    queryFn: () => listSyncConflicts({ status: "RESOLVED" }),
    enabled: Boolean(accessToken && effectiveUserId && isOnline && showResolvedHistory),
  });

  const handleSyncNow = async () => {
    if (!effectiveUserId) return;
    const res = await runSyncAll(effectiveUserId);
    await refreshLocalState();
    await queryClient.invalidateQueries({ queryKey: ["sync-conflicts"] });
    if (res.reason === "PAUSED_LOCKED") {
      pushToast({
        variant: "warning",
        title: t("offline.sync.unlockToSyncTitle"),
        message: t("offline.sync.unlockToSyncBody"),
      });
    } else if (res.reason === "COMPLETED") {
      pushToast({
        variant: res.conflictCount > 0 || res.rejectedCount > 0 ? "warning" : "success",
        title: t("offline.sync.syncCompletedTitle"),
        message: `${res.appliedCount} applied, ${res.conflictCount} conflicts, ${res.rejectedCount} rejected.`,
      });
    }
  };

  const handleCopyText = async (key: string, text: string) => {
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(text);
      }
      setCopiedKey(key);
      window.setTimeout(() => {
        setCopiedKey((prev) => (prev === key ? null : prev));
      }, 2000);
      pushToast({
        variant: "info",
        title: t("offline.sync.copiedTitle"),
        message: t("offline.sync.copiedBody"),
      });
    } catch {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: "Clipboard copy blocked by browser.",
      });
    }
  };

  const handleResolve = async (
    conflict: SyncConflictAssessorRead,
    resolution: SyncConflictResolution,
  ) => {
    if (!effectiveUserId) return;
    const note = (notesByConflictId[conflict.id] ?? "").trim();
    if (
      (resolution === "APPLY_LOCAL_AS_NEW" || resolution === "CORRECTION_REQUESTED") &&
      note.length < 3
    ) {
      pushToast({
        variant: "warning",
        title: t("common.errorTitle"),
        message: t("offline.sync.noteRequiredErr"),
      });
      return;
    }

    setResolvingId(conflict.id);
    try {
      const outcome = await resolveConflictAndSyncLocal({
        userId: effectiveUserId,
        conflict,
        resolution,
        note: note || null,
      });
      if (!outcome.ok) {
        pushToast({
          variant: "warning",
          title: t("common.errorTitle"),
          message: outcome.message,
        });
      } else {
        pushToast({
          variant: "success",
          title: t("offline.sync.resolvedToast"),
          message: `Resolution ${resolution} recorded.`,
        });
      }
      await refreshLocalState();
      await queryClient.invalidateQueries({ queryKey: ["sync-conflicts"] });
    } finally {
      setResolvingId(null);
    }
  };

  const handleDiscardRejected = async (
    kind: "RESULT" | "OBSERVATION",
    assignmentId: number,
    id: string,
  ) => {
    if (!effectiveUserId) return;
    await discardRejectedLocalItem({
      userId: effectiveUserId,
      kind,
      assignmentId,
      id,
    });
    await refreshLocalState();
    pushToast({
      variant: "info",
      title: t("offline.sync.discardedToast"),
      message: "Rejected local item removed.",
    });
  };

  const openConflicts = openConflictsQuery.data ?? [];
  const resolvedConflicts = resolvedConflictsQuery.data ?? [];
  const totalConflictsCount = Math.max(openConflicts.length, summary.conflictCount);
  const allSavedClean =
    summary.allSyncedClean && openConflicts.length === 0;

  if (!effectiveUserId) return null;

  return (
    <div className="space-y-6">
      {/* Header & Manual Sync Action */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">{t("offline.sync.pageTitle")}</h1>
          <p className="mt-1 text-sm text-slate-600">{t("offline.sync.pageSubtitle")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {vaultStatus !== "UNLOCKED" && (
            <Link
              to="/assessor/offline"
              data-testid="unlock-to-sync-link"
              className="inline-flex items-center gap-1.5 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-900 hover:bg-amber-100"
            >
              <Lock className="h-4 w-4" aria-hidden="true" />
              {t("offline.sync.unlockToSyncBtn")}
            </Link>
          )}
          <Button
            type="button"
            variant="primary"
            data-testid="sync-now-btn"
            disabled={!isOnline || !accessToken || syncStore.status === "SYNCING"}
            onClick={() => void handleSyncNow()}
          >
            <RefreshCw
              className={`h-4 w-4 ${syncStore.status === "SYNCING" ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
            {syncStore.status === "SYNCING"
              ? t("offline.sync.syncingBtn")
              : t("offline.sync.syncNowBtn")}
          </Button>
        </div>
      </div>

      {/* Vault Locked / Offline / Rate Limit / Auth Notices */}
      {vaultStatus !== "UNLOCKED" && (
        <div
          role="status"
          data-testid="sync-vault-locked-banner"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950"
        >
          <div className="flex items-start gap-2">
            <Lock className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <div>
              <p className="font-semibold">{t("offline.sync.unlockToSyncTitle")}</p>
              <p className="mt-0.5">{t("offline.sync.unlockToSyncBody")}</p>
            </div>
          </div>
          <Link
            to="/assessor/offline"
            className="rounded-lg bg-amber-700 px-3 py-1.5 font-semibold text-white hover:bg-amber-800"
          >
            {t("offline.sync.unlockToSyncBtn")}
          </Link>
        </div>
      )}

      {!isOnline && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900"
        >
          <CloudOff className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{t("offline.sync.offlinePausedNotice")}</span>
        </div>
      )}

      {(syncStore.status === "PAUSED_AUTH" ||
        syncStore.status === "RATE_LIMITED" ||
        syncStore.status === "ERROR") &&
        syncStore.lastError && (
          <div
            role="alert"
            className="flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs font-medium text-rose-900"
          >
            <AlertTriangle className="h-4 w-4 shrink-0 text-rose-700" aria-hidden="true" />
            <span>{syncStore.lastError}</span>
          </div>
        )}

      {/* Status Summary Cards */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-sm">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            {t("offline.sync.statPending")}
          </p>
          <p data-testid="sync-stat-pending" className="mt-1 text-2xl font-bold text-slate-900">
            {summary.totalPendingCount}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-sm">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            {t("offline.sync.statSyncing")}
          </p>
          <p data-testid="sync-stat-syncing" className="mt-1 text-2xl font-bold text-sky-700">
            {summary.syncingCount}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-sm">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            {t("offline.sync.statConflicts")}
          </p>
          <p
            data-testid="sync-stat-conflicts"
            className={`mt-1 text-2xl font-bold ${
              totalConflictsCount > 0 ? "text-amber-700" : "text-slate-900"
            }`}
          >
            {totalConflictsCount}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-sm">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            {t("offline.sync.statRejected")}
          </p>
          <p
            data-testid="sync-stat-rejected"
            className={`mt-1 text-2xl font-bold ${
              summary.rejectedCount > 0 ? "text-rose-700" : "text-slate-900"
            }`}
          >
            {summary.rejectedCount}
          </p>
        </div>
      </div>

      {/* Explicit "All changes saved to the server" Confirmation */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 px-4 py-2.5 text-xs text-slate-700">
        <div className="flex items-center gap-2">
          {allSavedClean ? (
            <span
              data-testid="all-changes-saved-badge"
              className="inline-flex items-center gap-1.5 font-semibold text-emerald-700"
            >
              <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
              {t("offline.sync.allSavedBanner")}
            </span>
          ) : (
            <span>
              {totalConflictsCount > 0
                ? t("offline.sync.conflictsPendingBanner", { count: totalConflictsCount })
                : t("offline.sync.changesWaitingBanner")}
            </span>
          )}
        </div>
        <span className="text-slate-500">
          {summary.lastSyncedAt
            ? t("offline.sync.lastSyncedAt", {
                date: new Date(summary.lastSyncedAt).toLocaleString(),
              })
            : t("offline.sync.neverSynced")}
        </span>
      </div>

      {/* Open Conflicts Resolution Section */}
      <section className="space-y-3" data-testid="sync-conflicts-section">
        <div className="flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-lg font-bold text-slate-900">
            <GitMerge className="h-5 w-5 text-amber-600" aria-hidden="true" />
            {t("offline.sync.conflictsHeading")} ({openConflicts.length})
          </h2>
          <Button
            type="button"
            variant="secondary"
            onClick={() => setShowResolvedHistory((v) => !v)}
          >
            {showResolvedHistory
              ? t("offline.sync.hideHistoryBtn")
              : t("offline.sync.showHistoryBtn")}
          </Button>
        </div>

        {openConflictsQuery.isLoading ? (
          <LoadingState label={t("common.loading")} />
        ) : openConflicts.length === 0 ? (
          <EmptyState
            title={t("offline.sync.noConflictsTitle")}
            description={t("offline.sync.noConflictsBody")}
          />
        ) : (
          <div className="space-y-4">
            {openConflicts.map((c) => {
              const isObs = c.op_type === "OBSERVATION_APPEND";
              const clientObsText =
                typeof c.client_snapshot?.text === "string"
                  ? c.client_snapshot.text
                  : typeof c.client_snapshot?.observation === "string"
                    ? c.client_snapshot.observation
                    : "";
              const busy = resolvingId === c.id;
              const noteValue = notesByConflictId[c.id] ?? "";
              const canApplyLocalAsNew =
                !isObs && c.assignment_status === "IN_PROGRESS";

              return (
                <article
                  key={c.id}
                  data-testid={`conflict-card-${c.id}`}
                  className="space-y-3 rounded-2xl border border-amber-300 bg-white p-4 shadow-sm"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-bold text-slate-900">
                          Assignment #{c.assignment_id}
                        </span>
                        {c.criterion_code && (
                          <StatusChip label={c.criterion_code} tone="info" />
                        )}
                        <StatusChip label={c.assignment_status} tone="warning" />
                        <StatusChip label={c.reason_code} tone="danger" />
                      </div>
                      <p className="text-sm font-semibold text-slate-900">
                        {isObs
                          ? "Offline Observation Note"
                          : c.criterion_description || `Criterion #${c.criterion_id}`}
                      </p>
                      <p className="text-xs text-slate-700">
                        {formatConflictReason(c.reason_code)}
                      </p>
                    </div>
                    <span className="font-mono text-[11px] text-slate-500">
                      Conflict #{c.id}
                    </span>
                  </div>

                  {/* Side-by-Side Plain-Text Comparison */}
                  <div className="grid gap-3 md:grid-cols-2">
                    <div
                      data-testid={`conflict-server-${c.id}`}
                      className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs"
                    >
                      <p className="font-semibold text-slate-700">
                        {t("offline.sync.serverValueLabel")}
                      </p>
                      <p className="mt-1 whitespace-pre-wrap break-words text-slate-900">
                        {renderSnapshotSummary(c.server_snapshot, isObs)}
                      </p>
                    </div>
                    <div
                      data-testid={`conflict-local-${c.id}`}
                      className="rounded-xl border border-sky-200 bg-sky-50/60 p-3 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <p className="font-semibold text-sky-900">
                          {t("offline.sync.localValueLabel")}
                        </p>
                        {clientObsText && (
                          <button
                            type="button"
                            data-testid={`copy-note-${c.id}`}
                            onClick={() =>
                              void handleCopyText(`conflict-${c.id}`, clientObsText)
                            }
                            className="inline-flex items-center gap-1 rounded border border-sky-300 bg-white px-2 py-0.5 text-[11px] font-semibold text-sky-900 hover:bg-sky-100"
                          >
                            <ClipboardCopy className="h-3 w-3" aria-hidden="true" />
                            {copiedKey === `conflict-${c.id}`
                              ? t("offline.sync.copiedBtn")
                              : t("offline.sync.copyNoteBtn")}
                          </button>
                        )}
                      </div>
                      <p className="mt-1 whitespace-pre-wrap break-words text-slate-900">
                        {renderSnapshotSummary(c.client_snapshot, isObs)}
                      </p>
                    </div>
                  </div>

                  {/* Cancelled local data preservation notice */}
                  {c.assignment_status === "CANCELLED" && (
                    <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                      {t("offline.sync.cancelledPreservedNotice")}
                    </p>
                  )}

                  {/* Correction blocked notice */}
                  {!c.correction_allowed && c.correction_blocked_reason && (
                    <p
                      data-testid={`correction-blocked-${c.id}`}
                      className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700"
                    >
                      <ShieldAlert className="mr-1.5 inline h-3.5 w-3.5 text-slate-600" />
                      {c.correction_blocked_reason}
                    </p>
                  )}

                  {/* Resolution Note */}
                  {(canApplyLocalAsNew || c.correction_allowed) && (
                    <div>
                      <label
                        htmlFor={`resolution-note-${c.id}`}
                        className="block text-xs font-semibold text-slate-700"
                      >
                        {t("offline.sync.resolutionNoteLabel")}
                      </label>
                      <input
                        id={`resolution-note-${c.id}`}
                        data-testid={`conflict-note-input-${c.id}`}
                        type="text"
                        value={noteValue}
                        disabled={busy}
                        onChange={(e) =>
                          setNotesByConflictId((prev) => ({
                            ...prev,
                            [c.id]: e.target.value,
                          }))
                        }
                        placeholder={t("offline.sync.resolutionNotePlaceholder")}
                        className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                      />
                    </div>
                  )}

                  {/* Explicit Resolution Buttons + One-Sentence Consequences */}
                  <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                    <div className="flex flex-col justify-between rounded-xl border border-slate-200 p-2.5">
                      <p className="mb-2 text-[11px] text-slate-600">
                        {t("offline.sync.keepServerConsequence")}
                      </p>
                      <Button
                        type="button"
                        variant="secondary"
                        data-testid={`resolve-keep-server-${c.id}`}
                        disabled={busy}
                        onClick={() => void handleResolve(c, "KEEP_SERVER")}
                      >
                        {t("offline.sync.keepServerBtn")}
                      </Button>
                    </div>

                    <div className="flex flex-col justify-between rounded-xl border border-slate-200 p-2.5">
                      <p className="mb-2 text-[11px] text-slate-600">
                        {isObs
                          ? t("offline.sync.discardObsConsequence")
                          : t("offline.sync.discardConsequence")}
                      </p>
                      <Button
                        type="button"
                        variant="danger"
                        data-testid={`resolve-discard-${c.id}`}
                        disabled={busy}
                        onClick={() => void handleResolve(c, "DISCARDED")}
                      >
                        {t("offline.sync.discardBtn")}
                      </Button>
                    </div>

                    {canApplyLocalAsNew && (
                      <div className="flex flex-col justify-between rounded-xl border border-sky-200 bg-sky-50/40 p-2.5">
                        <p className="mb-2 text-[11px] text-sky-900">
                          {t("offline.sync.applyNewConsequence")}
                        </p>
                        <Button
                          type="button"
                          variant="primary"
                          data-testid={`resolve-apply-new-${c.id}`}
                          disabled={busy}
                          onClick={() => void handleResolve(c, "APPLY_LOCAL_AS_NEW")}
                        >
                          {t("offline.sync.applyNewBtn")}
                        </Button>
                      </div>
                    )}

                    {c.correction_allowed && (
                      <div className="flex flex-col justify-between rounded-xl border border-amber-200 bg-amber-50/40 p-2.5">
                        <p className="mb-2 text-[11px] text-amber-950">
                          {t("offline.sync.correctionConsequence")}
                        </p>
                        <Button
                          type="button"
                          variant="secondary"
                          data-testid={`resolve-correction-${c.id}`}
                          disabled={busy}
                          onClick={() => void handleResolve(c, "CORRECTION_REQUESTED")}
                        >
                          {t("offline.sync.correctionBtn")}
                        </Button>
                      </div>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {/* Rejected Items Section */}
      {(rejectedItems.results.length > 0 || rejectedItems.observations.length > 0) && (
        <section
          className="space-y-3 rounded-2xl border border-rose-200 bg-rose-50/40 p-4"
          data-testid="rejected-items-section"
        >
          <h2 className="text-base font-bold text-rose-950">
            {t("offline.sync.rejectedHeading")} (
            {rejectedItems.results.length + rejectedItems.observations.length})
          </h2>
          <div className="space-y-2">
            {rejectedItems.results.map((r) => (
              <div
                key={`rej-res-${r.assignment_id}-${r.criterion_id}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-rose-200 bg-white p-3 text-xs"
              >
                <div>
                  <p className="font-semibold text-slate-900">
                    Assignment #{r.assignment_id} · Criterion #{r.criterion_id}
                  </p>
                  <p className="text-rose-700">{r.last_error || "Rejected by server"}</p>
                </div>
                <Button
                  type="button"
                  variant="danger"
                  onClick={() =>
                    void handleDiscardRejected(
                      "RESULT",
                      r.assignment_id,
                      String(r.criterion_id),
                    )
                  }
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  {t("offline.sync.discardLocalBtn")}
                </Button>
              </div>
            ))}
            {rejectedItems.observations.map((obs) => (
              <div
                key={obs.local_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-rose-200 bg-white p-3 text-xs"
              >
                <div className="max-w-xl">
                  <p className="font-semibold text-slate-900">
                    Assignment #{obs.assignment_id} · Offline Observation
                  </p>
                  <p className="whitespace-pre-wrap text-slate-800">{obs.text}</p>
                  <p className="text-rose-700">{obs.last_error || "Rejected by server"}</p>
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => void handleCopyText(`rej-${obs.local_id}`, obs.text)}
                  >
                    <ClipboardCopy className="h-3.5 w-3.5" aria-hidden="true" />
                    {t("offline.sync.copyNoteBtn")}
                  </Button>
                  <Button
                    type="button"
                    variant="danger"
                    onClick={() =>
                      void handleDiscardRejected(
                        "OBSERVATION",
                        obs.assignment_id,
                        obs.local_id,
                      )
                    }
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    {t("offline.sync.discardLocalBtn")}
                  </Button>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Resolved Conflict Audit History */}
      {showResolvedHistory && (
        <section className="space-y-2 rounded-2xl border border-slate-200 bg-white p-4">
          <h3 className="text-sm font-bold text-slate-900">
            {t("offline.sync.historyHeading")} ({resolvedConflicts.length})
          </h3>
          {resolvedConflicts.length === 0 ? (
            <p className="text-xs text-slate-500">{t("offline.sync.historyEmpty")}</p>
          ) : (
            <ul className="divide-y divide-slate-100 text-xs">
              {resolvedConflicts.map((rc) => (
                <li key={rc.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                  <div>
                    <span className="font-mono font-semibold">
                      #{rc.id} Assignment #{rc.assignment_id}
                    </span>{" "}
                    · {rc.criterion_code || rc.op_type} ·{" "}
                    <span className="font-semibold text-emerald-700">{rc.resolution}</span>
                    {rc.resolution_note && (
                      <span className="ml-2 text-slate-600">— {rc.resolution_note}</span>
                    )}
                  </div>
                  <span className="text-slate-500">
                    {rc.resolved_at ? new Date(rc.resolved_at).toLocaleString() : ""}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}
