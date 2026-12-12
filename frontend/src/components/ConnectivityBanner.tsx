import {
  AlertTriangle,
  CheckCircle2,
  CloudOff,
  GitMerge,
  Lock,
  RefreshCw,
  Unlock,
  Wifi,
  WifiOff,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { useAuthStore } from "../features/auth/store";
import {
  getOfflinePendingSummary,
  OFFLINE_STATUS_EVENT,
  OfflinePendingSummary,
} from "../features/offline/offlineScoringService";
import { runSyncAll } from "../features/offline/syncEngine";
import { useOfflineVaultStore } from "../features/offline/useOfflineVaultStore";
import { useSyncStore } from "../features/offline/useSyncStore";
import { API_BASE_URL } from "../services/apiClient";
import { useLowDataMode } from "./lowDataMode";

const HEALTH_PROBE_BACKOFF_MS = [5_000, 10_000, 20_000, 30_000] as const;

export interface ConnectivityBannerProps {
  /** Overrides default initial probe delay (0ms in runtime/tests). */
  initialProbeDelayMs?: number;
}

export function ConnectivityBanner({ initialProbeDelayMs = 25 }: ConnectivityBannerProps) {
  const { t } = useTranslation();
  const { profile, showSlowSuggestion, setLowDataMode, dismissSuggestion } = useLowDataMode();
  const authUser = useAuthStore((s) => s.user);
  const accessToken = useAuthStore((s) => s.accessToken);
  const { status: vaultStatus, activeUserId } = useOfflineVaultStore();
  const syncStore = useSyncStore();
  const resolvedUserId = authUser?.id ?? activeUserId ?? null;

  const [browserOnline, setBrowserOnline] = useState<boolean>(() =>
    typeof navigator !== "undefined" ? navigator.onLine : true,
  );
  const [serverReachable, setServerReachable] = useState<boolean | null>(null);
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

  const failureCountRef = useRef(0);
  const timerRef = useRef<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);
  const autoSyncDoneKeyRef = useRef<string | null>(null);
  const wasOfflineOrUnreachableRef = useRef(false);

  const refreshSummary = useCallback(async () => {
    try {
      const next = await getOfflinePendingSummary(resolvedUserId);
      if (mountedRef.current) {
        setSummary(next);
      }
    } catch {
      // Ignore IndexedDB absence in minimal test environments
    }
  }, [resolvedUserId]);

  useEffect(() => {
    mountedRef.current = true;
    void refreshSummary();
    const onOfflineStatusEvent = () => {
      void refreshSummary();
    };
    window.addEventListener(OFFLINE_STATUS_EVENT, onOfflineStatusEvent);
    return () => {
      mountedRef.current = false;
      window.removeEventListener(OFFLINE_STATUS_EVENT, onOfflineStatusEvent);
    };
  }, [refreshSummary, vaultStatus]);

  useEffect(() => {
    const clearScheduled = () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      if (abortRef.current) {
        abortRef.current.abort();
        abortRef.current = null;
      }
    };

    const scheduleNext = (delayMs: number) => {
      clearScheduled();
      if (
        !mountedRef.current ||
        (typeof navigator !== "undefined" && !navigator.onLine) ||
        (typeof document !== "undefined" && document.visibilityState === "hidden")
      ) {
        return;
      }
      timerRef.current = window.setTimeout(() => {
        void runHealthProbe();
      }, delayMs);
    };

    const runHealthProbe = async () => {
      if (
        !mountedRef.current ||
        (typeof navigator !== "undefined" && !navigator.onLine) ||
        (typeof document !== "undefined" && document.visibilityState === "hidden") ||
        typeof fetch !== "function"
      ) {
        return;
      }

      const controller = new AbortController();
      abortRef.current = controller;

      try {
        // Strictly unauthenticated lightweight public `/health` check — never sends Authorization or PII.
        const healthUrl = `${API_BASE_URL.replace(/\/$/, "")}/health`;
        const res = await fetch(healthUrl, {
          method: "GET",
          cache: "no-store",
          signal: controller.signal,
        });
        if (!mountedRef.current) return;
        if (res.ok) {
          failureCountRef.current = 0;
          setServerReachable(true);
          scheduleNext(profile.healthPollIntervalMs);
          return;
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
      }

      if (!mountedRef.current) return;
      const idx = Math.min(failureCountRef.current, HEALTH_PROBE_BACKOFF_MS.length - 1);
      const backoffMs = HEALTH_PROBE_BACKOFF_MS[idx];
      failureCountRef.current += 1;
      setServerReachable(false);
      scheduleNext(backoffMs);
    };

    const handleOnline = () => {
      setBrowserOnline(true);
      failureCountRef.current = 0;
      autoSyncDoneKeyRef.current = null;
      void runHealthProbe();
    };
    const handleOffline = () => {
      setBrowserOnline(false);
      setServerReachable(false);
      wasOfflineOrUnreachableRef.current = true;
      autoSyncDoneKeyRef.current = null;
      clearScheduled();
    };
    const handleVisibility = () => {
      if (document.visibilityState === "hidden") {
        clearScheduled();
      } else if (typeof navigator === "undefined" || navigator.onLine) {
        failureCountRef.current = 0;
        void runHealthProbe();
      }
    };

    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    document.addEventListener("visibilitychange", handleVisibility);

    if (
      (typeof navigator === "undefined" || navigator.onLine) &&
      (typeof document === "undefined" || document.visibilityState !== "hidden")
    ) {
      scheduleNext(initialProbeDelayMs);
    } else if (typeof navigator !== "undefined" && !navigator.onLine) {
      setServerReachable(false);
    }

    return () => {
      clearScheduled();
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [initialProbeDelayMs, profile.healthPollIntervalMs]);

  const effectiveOnline = browserOnline && serverReachable !== false;
  const openConflictsCount = Math.max(summary.conflictCount, syncStore.openConflictsCount);
  const lastSyncedAt = summary.lastSyncedAt ?? syncStore.lastSyncedAt;
  const allSavedClean =
    summary.allSyncedClean && openConflictsCount === 0 && syncStore.status === "IDLE";

  // Automatically run sync when server `/health` is verified reachable AND assessor is authenticated & vault unlocked.
  useEffect(() => {
    if (
      !effectiveOnline ||
      serverReachable !== true ||
      !accessToken ||
      !authUser ||
      authUser.role !== "ASSESSOR" ||
      vaultStatus !== "UNLOCKED" ||
      activeUserId !== authUser.id
    ) {
      if (!effectiveOnline) {
        wasOfflineOrUnreachableRef.current = true;
      }
      return;
    }
    if (summary.packagesCount === 0 && summary.totalPendingCount === 0) {
      return;
    }
    // Skip redundant immediate pull right after downloading a fresh package with zero pending edits
    // unless we are recovering from an offline/unreachable episode.
    if (summary.totalPendingCount === 0 && !wasOfflineOrUnreachableRef.current) {
      return;
    }
    const episodeKey = `${authUser.id}:${summary.totalPendingCount}:${summary.packagesCount}:${wasOfflineOrUnreachableRef.current ? "reconnect" : "pending"}`;
    if (autoSyncDoneKeyRef.current === episodeKey) {
      return;
    }
    autoSyncDoneKeyRef.current = episodeKey;
    wasOfflineOrUnreachableRef.current = false;
    void runSyncAll(authUser.id);
  }, [
    accessToken,
    activeUserId,
    authUser,
    effectiveOnline,
    serverReachable,
    summary.packagesCount,
    summary.totalPendingCount,
    vaultStatus,
  ]);

  const hasOfflineContext =
    summary.packagesCount > 0 ||
    summary.totalPendingCount > 0 ||
    summary.syncingCount > 0 ||
    openConflictsCount > 0 ||
    summary.rejectedCount > 0 ||
    allSavedClean;

  const canSyncNow =
    effectiveOnline &&
    Boolean(accessToken) &&
    typeof resolvedUserId === "number" &&
    vaultStatus === "UNLOCKED" &&
    syncStore.status !== "SYNCING";

  const handleManualSync = () => {
    if (!canSyncNow || typeof resolvedUserId !== "number") return;
    void runSyncAll(resolvedUserId);
  };

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="connectivity-banner"
      className={
        effectiveOnline
          ? "flex flex-wrap items-center justify-center gap-x-4 gap-y-1 bg-emerald-700 px-4 py-1.5 text-xs sm:text-sm font-medium text-white"
          : "flex flex-wrap items-center justify-center gap-x-4 gap-y-1 bg-amber-800 px-4 py-1.5 text-xs sm:text-sm font-medium text-white"
      }
    >
      <span className="inline-flex items-center gap-1.5">
        {effectiveOnline ? (
          <Wifi className="h-4 w-4 shrink-0" aria-hidden="true" />
        ) : (
          <WifiOff className="h-4 w-4 shrink-0" aria-hidden="true" />
        )}
        <span>
          {!browserOnline
            ? t("connectivity.offline")
            : serverReachable === false
              ? t("connectivity.serverUnreachable")
              : t("connectivity.online")}
        </span>
      </span>

      {hasOfflineContext && (
        <>
          <span
            data-testid="banner-pending-count"
            className="inline-flex items-center gap-1 rounded-full bg-black/20 px-2.5 py-0.5 text-xs font-semibold"
          >
            <CloudOff className="h-3.5 w-3.5" aria-hidden="true" />
            {t("connectivity.pendingCount", { count: summary.totalPendingCount })}
          </span>

          {(summary.syncingCount > 0 || syncStore.status === "SYNCING") && (
            <span
              data-testid="banner-syncing-count"
              className="inline-flex items-center gap-1 rounded-full bg-sky-900/70 px-2.5 py-0.5 text-xs font-semibold"
            >
              <RefreshCw className="h-3 w-3 animate-spin" aria-hidden="true" />
              {t("connectivity.syncingCount", { count: summary.syncingCount })}
            </span>
          )}

          {openConflictsCount > 0 && (
            <Link
              to="/assessor/sync"
              data-testid="banner-conflicts-link"
              className="inline-flex items-center gap-1 rounded-full bg-amber-950/75 px-2.5 py-0.5 text-xs font-semibold text-amber-100 hover:bg-amber-950"
            >
              <GitMerge className="h-3.5 w-3.5" aria-hidden="true" />
              {t("connectivity.conflictsCount", { count: openConflictsCount })}
            </Link>
          )}

          {summary.rejectedCount > 0 && (
            <Link
              to="/assessor/sync"
              data-testid="banner-rejected-link"
              className="inline-flex items-center gap-1 rounded-full bg-rose-950/80 px-2.5 py-0.5 text-xs font-semibold text-rose-100 hover:bg-rose-950"
            >
              <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
              {t("connectivity.rejectedCount", { count: summary.rejectedCount })}
            </Link>
          )}

          {allSavedClean && (
            <span
              data-testid="banner-all-saved"
              className="inline-flex items-center gap-1 rounded-full bg-emerald-950/50 px-2.5 py-0.5 text-xs font-semibold text-emerald-50"
            >
              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
              {t("connectivity.allSaved")}
            </span>
          )}

          {vaultStatus !== "UNCONFIGURED" && (
            <span className="inline-flex items-center gap-1 rounded-full bg-black/15 px-2 py-0.5 text-xs">
              {vaultStatus === "UNLOCKED" ? (
                <>
                  <Unlock className="h-3 w-3" aria-hidden="true" />
                  {t("connectivity.vaultUnlocked")}
                </>
              ) : (
                <>
                  <Lock className="h-3 w-3" aria-hidden="true" />
                  {t("connectivity.vaultLocked")}
                </>
              )}
            </span>
          )}

          {lastSyncedAt ? (
            <span className="text-[11px] opacity-90">
              {t("connectivity.lastSynced", {
                date: new Date(lastSyncedAt).toLocaleString(),
              })}
            </span>
          ) : (
            summary.lastDownloadedAt && (
              <span className="text-[11px] opacity-90">
                {t("connectivity.lastPackage", {
                  date: new Date(summary.lastDownloadedAt).toLocaleString(),
                })}
              </span>
            )
          )}

          {summary.hasExpiredOrExpiringSoon && (
            <span className="inline-flex items-center gap-1 rounded bg-rose-900/70 px-2 py-0.5 text-[11px] font-semibold text-white">
              <AlertTriangle className="h-3 w-3" aria-hidden="true" />
              {t("connectivity.expiryWarning")}
            </span>
          )}

          {effectiveOnline && accessToken && vaultStatus !== "UNLOCKED" ? (
            <Link
              to="/assessor/offline"
              data-testid="banner-unlock-to-sync"
              className="inline-flex items-center gap-1 rounded-lg bg-amber-950/60 px-2.5 py-0.5 text-[11px] font-semibold text-white hover:bg-amber-950"
            >
              <Lock className="h-3 w-3" aria-hidden="true" />
              {t("connectivity.unlockToSync")}
            </Link>
          ) : (
            <button
              type="button"
              data-testid="banner-sync-now-btn"
              disabled={!canSyncNow}
              onClick={handleManualSync}
              className="inline-flex items-center gap-1 rounded-lg bg-white/20 px-2.5 py-0.5 text-[11px] font-semibold text-white hover:bg-white/30 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <RefreshCw
                className={`h-3 w-3 ${syncStore.status === "SYNCING" ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              {syncStore.status === "SYNCING"
                ? t("connectivity.syncingBtn")
                : t("connectivity.syncNowBtn")}
            </button>
          )}
        </>
      )}

      {showSlowSuggestion && (
        <span
          data-testid="slow-connection-suggestion"
          className="inline-flex flex-wrap items-center gap-2 rounded-lg bg-slate-900/45 px-2.5 py-0.5 text-xs text-white"
        >
          <span>{t("lowData.slowDetectedPrompt")}</span>
          <button
            type="button"
            data-testid="enable-low-data-suggestion-btn"
            onClick={() => setLowDataMode(true)}
            className="rounded bg-white px-2 py-0.5 text-[11px] font-bold text-slate-900 hover:bg-slate-100"
          >
            {t("lowData.enableBtn")}
          </button>
          <button
            type="button"
            data-testid="dismiss-low-data-suggestion-btn"
            onClick={() => dismissSuggestion()}
            className="rounded border border-white/50 px-2 py-0.5 text-[11px] font-semibold text-white hover:bg-white/10"
          >
            {t("lowData.dismissBtn")}
          </button>
        </span>
      )}
    </div>
  );
}
