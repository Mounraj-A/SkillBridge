import {
  AlertTriangle,
  HardDrive,
  Lock,
  Pause,
  Play,
  RefreshCw,
  ShieldAlert,
  Trash2,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { useOfflineVaultStore } from "../offline/useOfflineVaultStore";
import { useAuthStore } from "../auth/store";
import { formatBytes } from "./constants";
import {
  clearAllItemsForUser,
  freeCompletedSpaceForUser,
  isConfirmedServerCompleted,
  isUnfinishedQueueItem,
} from "./db";
import { getStorageQuotaInfo, requestPersistentStorage, StorageQuotaInfo } from "./quota";
import { LocalEvidenceQueueItem, QueueStatus } from "./types";
import { evidenceUploadManager } from "./uploadQueue";
import { useEvidenceQueueItems } from "./useEvidenceRuntime";

function statusChipTone(
  status: QueueStatus,
): "neutral" | "info" | "success" | "warning" | "danger" {
  switch (status) {
    case "PENDING_VERIFICATION":
      return "success";
    case "UPLOAD_FAILED":
      return "danger";
    case "PROCESSING_FAILED":
    case "BLOCKED":
      return "warning";
    case "HASHING":
    case "UPLOADING":
    case "PROCESSING":
      return "info";
    default:
      return "neutral";
  }
}

function progressPercentForItem(item: LocalEvidenceQueueItem): number {
  if (item.status === "PENDING_VERIFICATION") return 100;
  if (item.status === "PROCESSING") return 100;
  if (item.status === "HASHING") return item.hashProgress ?? 0;
  if (item.totalParts && item.totalParts > 0) {
    return Math.min(100, Math.round(((item.partsDone?.length ?? 0) / item.totalParts) * 100));
  }
  return 0;
}

export function UploadQueuePage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const user = useAuthStore((s) => s.user);
  const ownerUserId = user?.id ?? 0;
  const vaultStatus = useOfflineVaultStore((s) => s.status);

  const { items, lowBandwidthMode, authPaused, refresh } = useEvidenceQueueItems(
    ownerUserId || null,
  );

  const [quotaInfo, setQuotaInfo] = useState<StorageQuotaInfo | null>(null);
  const [confirmSharedWipe, setConfirmSharedWipe] = useState(false);

  const refreshQuota = useCallback(async () => {
    const info = await getStorageQuotaInfo();
    setQuotaInfo(info);
  }, []);

  useEffect(() => {
    void refreshQuota();
  }, [items.length, refreshQuota]);

  const completedCount = useMemo(
    () => items.filter(isConfirmedServerCompleted).length,
    [items],
  );
  const unfinishedCount = useMemo(
    () => items.filter(isUnfinishedQueueItem).length,
    [items],
  );

  const handleRequestPersist = async () => {
    const granted = await requestPersistentStorage();
    await refreshQuota();
    if (granted) {
      pushToast({
        variant: "success",
        title: t("assessor.uploads.storageHeading"),
        message: t("assessor.uploads.persistGranted"),
      });
    } else {
      pushToast({
        variant: "info",
        title: t("assessor.uploads.storageHeading"),
        message: t("assessor.uploads.persistNotGranted"),
      });
    }
  };

  const handleFreeSpace = async () => {
    if (!ownerUserId) return;
    const removed = await freeCompletedSpaceForUser(ownerUserId);
    refresh();
    await refreshQuota();
    pushToast({
      variant: "success",
      title: t("assessor.uploads.storageHeading"),
      message: t("assessor.uploads.freedSpaceMsg", { count: removed }),
    });
  };

  const handleClearMyQueue = async () => {
    if (!ownerUserId) return;
    const removed = await clearAllItemsForUser(ownerUserId);
    setConfirmSharedWipe(false);
    refresh();
    await refreshQuota();
    pushToast({
      variant: "info",
      title: t("assessor.uploads.storageHeading"),
      message: t("assessor.uploads.clearedAllMsg", { count: removed }),
    });
  };

  const renderStatusLabel = (item: LocalEvidenceQueueItem): string => {
    if (item.status === "UPLOADING") {
      return t("assessor.uploads.uploadingPercent", {
        percent: progressPercentForItem(item),
      });
    }
    if (item.status === "HASHING") {
      return t("assessor.uploads.hashingPercent", {
        percent: item.hashProgress ?? 0,
      });
    }
    if (item.status === "UPLOAD_FAILED" && item.failureReason) {
      return `${t("assessor.uploads.statuses.UPLOAD_FAILED")} (${item.failureReason})`;
    }
    return t(`assessor.uploads.statuses.${item.status}`);
  };

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">{t("assessor.uploads.title")}</h1>
          <p className="mt-1 text-sm text-slate-600">{t("assessor.uploads.subtitle")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-800">
            <input
              type="checkbox"
              checked={lowBandwidthMode}
              onChange={(e) => evidenceUploadManager.setLowBandwidthMode(e.target.checked)}
              className="h-4 w-4 rounded border-slate-300"
            />
            <span>{t("assessor.evidence.lowBandwidthToggle")}</span>
          </label>
          <Button
            type="button"
            variant="secondary"
            onClick={() => void evidenceUploadManager.resumeEligibleForUser(ownerUserId)}
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
            <span>{t("assessor.uploads.syncNowBtn")}</span>
          </Button>
        </div>
      </header>

      {vaultStatus === "LOCKED" && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm font-semibold text-amber-950">
          <div className="flex items-center gap-2">
            <Lock className="h-5 w-5 shrink-0 text-amber-700" aria-hidden="true" />
            <span>{t("assessor.uploads.vaultLockedBanner", { defaultValue: "Vault locked — unlock to continue encrypted uploads." })}</span>
          </div>
          <Link
            to="/assessor/offline"
            className="inline-flex min-h-[44px] items-center rounded-xl bg-amber-700 px-4 text-xs font-bold text-white hover:bg-amber-800"
          >
            {t("offline.vault.unlockBtn")}
          </Link>
        </div>
      )}

      {authPaused && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-rose-300 bg-rose-50 p-4 text-sm font-semibold text-rose-900">
          <div className="flex items-center gap-2">
            <Lock className="h-5 w-5 shrink-0" aria-hidden="true" />
            <span>{t("assessor.uploads.authPausedBanner")}</span>
          </div>
          <Link
            to="/login"
            className="inline-flex min-h-[44px] items-center rounded-xl bg-rose-700 px-4 text-xs font-bold text-white hover:bg-rose-800"
          >
            {t("common.login", { defaultValue: "Sign In" })}
          </Link>
        </div>
      )}

      {/* Storage quota + cleanup controls */}
      <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <HardDrive className="h-5 w-5 text-slate-600" aria-hidden="true" />
            <h2 className="text-base font-bold text-slate-900">
              {t("assessor.uploads.storageHeading")}
            </h2>
          </div>
          <div role="status" aria-live="polite" className="flex flex-wrap items-center gap-2">
            {quotaInfo?.persisted === true && (
              <StatusChip label={t("assessor.uploads.persistentChip")} tone="success" />
            )}
            <StatusChip
              label={t("assessor.uploads.queueSummaryChip", {
                unfinished: unfinishedCount,
                completed: completedCount,
              })}
              tone="info"
            />
          </div>
        </div>

        {quotaInfo?.supported && quotaInfo.usageBytes !== null && quotaInfo.quotaBytes !== null ? (
          <div className="space-y-1.5">
            <p className="text-xs text-slate-700">
              {t("assessor.uploads.quotaText", {
                used: formatBytes(quotaInfo.usageBytes),
                total: formatBytes(quotaInfo.quotaBytes),
              })}
            </p>
            <div
              role="progressbar"
              aria-label={t("assessor.uploads.storageHeading")}
              aria-valuenow={Math.round((quotaInfo.usageRatio ?? 0) * 100)}
              aria-valuemin={0}
              aria-valuemax={100}
              className="h-2 w-full overflow-hidden rounded-full bg-slate-100"
            >
              <div
                className={`h-full transition-all ${
                  quotaInfo.isLow ? "bg-rose-600" : "bg-brand-600"
                }`}
                style={{ width: `${Math.round((quotaInfo.usageRatio ?? 0) * 100)}%` }}
              />
            </div>
          </div>
        ) : (
          <p className="text-xs text-slate-500">{t("assessor.uploads.quotaUnavailable")}</p>
        )}

        {quotaInfo?.isLow && (
          <div className="flex items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs font-semibold text-amber-950">
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{t("assessor.uploads.lowStorageWarning")}</span>
          </div>
        )}

        <div className="flex flex-wrap gap-2 pt-1">
          {quotaInfo?.supported && quotaInfo.persisted !== true && (
            <Button type="button" variant="secondary" onClick={() => void handleRequestPersist()}>
              {t("assessor.uploads.requestPersistBtn")}
            </Button>
          )}
          <Button
            type="button"
            variant="secondary"
            disabled={completedCount === 0}
            onClick={() => void handleFreeSpace()}
          >
            <Trash2 className="h-4 w-4" aria-hidden="true" />
            <span>{t("assessor.uploads.freeSpaceBtn", { count: completedCount })}</span>
          </Button>
          {items.length > 0 && !confirmSharedWipe && (
            <Button
              type="button"
              variant="secondary"
              onClick={() => setConfirmSharedWipe(true)}
            >
              <span>{t("assessor.uploads.clearSharedDeviceBtn")}</span>
            </Button>
          )}
        </div>

        {confirmSharedWipe && (
          <div className="space-y-2 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-950">
            <p className="font-semibold">{t("assessor.uploads.clearSharedConfirmText")}</p>
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="danger" onClick={() => void handleClearMyQueue()}>
                {t("assessor.uploads.confirmClearSharedBtn")}
              </Button>
              <Button
                type="button"
                variant="secondary"
                onClick={() => setConfirmSharedWipe(false)}
              >
                {t("common.cancel", { defaultValue: "Cancel" })}
              </Button>
            </div>
          </div>
        )}
      </section>

      {/* Queue list */}
      {items.length === 0 ? (
        <EmptyState
          title={t("assessor.uploads.emptyTitle")}
          description={t("assessor.uploads.emptyDesc")}
        />
      ) : (
        <section className="space-y-3" aria-label={t("assessor.uploads.queueListLabel")}>
          {items.map((item) => {
            const pct = progressPercentForItem(item);
            const canPause =
              !item.paused &&
              (item.status === "QUEUED" || item.status === "HASHING" || item.status === "UPLOADING");
            const canResume =
              item.paused &&
              item.status !== "CANCELLED" &&
              !isConfirmedServerCompleted(item);
            const canRetry =
              item.status === "PROCESSING_FAILED" ||
              item.status === "BLOCKED" ||
              (item.status === "UPLOAD_FAILED" && item.blob !== null);
            const canCancel =
              item.status !== "CANCELLED" && !isConfirmedServerCompleted(item);

            return (
              <article
                key={item.localId}
                data-testid={`queue-item-${item.localId}`}
                className="space-y-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-sm font-bold text-slate-900">
                        {item.filename}
                      </span>
                      <StatusChip
                        label={renderStatusLabel(item)}
                        tone={statusChipTone(item.status)}
                      />
                      {item.paused && item.status !== "CANCELLED" && (
                        <StatusChip label={t("assessor.uploads.pausedChip")} tone="neutral" />
                      )}
                    </div>
                    <p className="mt-0.5 text-xs text-slate-600">
                      {item.taskTitle} • {item.criterionCode} • {item.type} •{" "}
                      {formatBytes(item.sizeBytes)}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {canPause && (
                      <Button
                        type="button"
                        variant="secondary"
                        aria-label={`${t("assessor.uploads.pauseBtn")} ${item.filename}`}
                        onClick={() => void evidenceUploadManager.pauseItem(item.localId)}
                      >
                        <Pause className="h-4 w-4" aria-hidden="true" />
                        <span>{t("assessor.uploads.pauseBtn")}</span>
                      </Button>
                    )}
                    {canResume && (
                      <Button
                        type="button"
                        variant="primary"
                        aria-label={`${t("assessor.uploads.resumeBtn")} ${item.filename}`}
                        onClick={() => void evidenceUploadManager.resumeItem(item.localId)}
                      >
                        <Play className="h-4 w-4" aria-hidden="true" />
                        <span>{t("assessor.uploads.resumeBtn")}</span>
                      </Button>
                    )}
                    {canRetry && (
                      <Button
                        type="button"
                        variant="secondary"
                        aria-label={`${t("assessor.uploads.retryBtn")} ${item.filename}`}
                        onClick={() => void evidenceUploadManager.retryItem(item.localId)}
                      >
                        <RefreshCw className="h-4 w-4" aria-hidden="true" />
                        <span>{t("assessor.uploads.retryBtn")}</span>
                      </Button>
                    )}
                    {canCancel && (
                      <Button
                        type="button"
                        variant="secondary"
                        aria-label={`${t("assessor.uploads.cancelBtn")} ${item.filename}`}
                        onClick={() => void evidenceUploadManager.cancelItem(item.localId)}
                      >
                        <XCircle className="h-4 w-4" aria-hidden="true" />
                        <span>{t("assessor.uploads.cancelBtn")}</span>
                      </Button>
                    )}
                  </div>
                </div>

                {/* Progress bar */}
                <div className="space-y-1">
                  <div
                    role="progressbar"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={pct}
                    aria-label={item.filename}
                    className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100"
                  >
                    <div
                      className={`h-full transition-all ${
                        item.status === "UPLOAD_FAILED"
                          ? "bg-rose-600"
                          : item.status === "PENDING_VERIFICATION"
                            ? "bg-emerald-600"
                            : "bg-brand-600"
                      }`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <div className="flex flex-wrap items-center justify-between text-[11px] text-slate-500">
                    <span>
                      {item.totalParts
                        ? t("assessor.uploads.partsProgress", {
                            done: item.partsDone?.length ?? 0,
                            total: item.totalParts,
                          })
                        : t("assessor.uploads.awaitingSession")}
                    </span>
                    {item.attemptCount > 0 && (
                      <span>{t("assessor.uploads.attemptsCount", { count: item.attemptCount })}</span>
                    )}
                  </div>
                </div>

                {item.lastError && (
                  <div className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-950">
                    <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{item.lastError}</span>
                  </div>
                )}
              </article>
            );
          })}
        </section>
      )}
    </div>
  );
}
