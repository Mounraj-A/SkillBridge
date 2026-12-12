import {
  AlertTriangle,
  CheckCircle2,
  Download,
  HardDrive,
  KeyRound,
  Lock,
  RefreshCw,
  ShieldAlert,
  Trash2,
  Unlock,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { fetchAssessorCandidates } from "../assessor/api";
import { useAuthStore } from "../auth/store";
import { getStorageQuotaInfo, StorageQuotaInfo } from "../evidence/quota";
import {
  checkOfflinePackageEtag,
  downloadOfflinePackage,
  OfflinePackagePayload,
} from "./api";
import { DEFAULT_INACTIVITY_LOCK_MS, MIN_PASSPHRASE_LENGTH } from "./crypto";
import { OfflinePackageScorer } from "./OfflinePackageScorer";
import { emitOfflineStatusChanged } from "./offlineScoringService";
import { useOfflineVaultStore } from "./useOfflineVaultStore";
import {
  attachVaultLifecycleListeners,
  changeVaultPassphrase,
  initVaultStatusForUser,
  listOfflinePackageSummaries,
  lockVault,
  OfflinePackageSummary,
  readOfflinePackage,
  saveOfflinePackage,
  setupVaultAndUnlock,
  unlockVault,
  wipeAllOfflineData,
} from "./vaultService";

function formatBytes(bytes: number | null): string {
  if (bytes === null) return "N/A";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function OfflineAssessmentsPage({ offlineUserId }: { offlineUserId?: number } = {}) {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const { user, accessToken } = useAuthStore();
  const effectiveUserId = user?.id ?? offlineUserId ?? null;
  const hasOnlineSession = Boolean(user && accessToken);
  const {
    status: vaultStatus,
    failedAttempts,
    iterations,
    setAssessmentOpen,
  } = useOfflineVaultStore();

  const [passphraseInput, setPassphraseInput] = useState("");
  const [confirmInput, setConfirmInput] = useState("");
  const [showChangePin, setShowChangePin] = useState(false);
  const [currentPinInput, setCurrentPinInput] = useState("");
  const [newPinInput, setNewPinInput] = useState("");
  const [busyVault, setBusyVault] = useState(false);

  const [quota, setQuota] = useState<StorageQuotaInfo | null>(null);
  const [packages, setPackages] = useState<OfflinePackageSummary[]>([]);
  const [loadingPackages, setLoadingPackages] = useState(false);
  const [downloadingId, setDownloadingId] = useState<number | null>(null);
  const [etagStatusByAssn, setEtagStatusByAssn] = useState<Record<number, string>>({});
  const [openedPkg, setOpenedPkg] = useState<OfflinePackagePayload | null>(null);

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

  const candidatesQuery = useQuery({
    queryKey: ["assessor", "candidates", "offline-prepare"],
    queryFn: () => fetchAssessorCandidates({}),
    enabled: hasOnlineSession && isOnline,
  });

  const refreshQuota = useCallback(async () => {
    setQuota(await getStorageQuotaInfo());
  }, []);

  const refreshPackages = useCallback(async () => {
    if (!effectiveUserId) return;
    if (useOfflineVaultStore.getState().status !== "UNLOCKED") {
      setPackages([]);
      return;
    }
    setLoadingPackages(true);
    try {
      const list = await listOfflinePackageSummaries(effectiveUserId);
      setPackages(list);
    } catch (err) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: err instanceof Error ? err.message : "Failed to decrypt offline packages.",
      });
    } finally {
      setLoadingPackages(false);
    }
  }, [effectiveUserId, pushToast, t]);

  useEffect(() => {
    if (!effectiveUserId) return;
    void initVaultStatusForUser(effectiveUserId);
    void refreshQuota();
    const detach = attachVaultLifecycleListeners({
      userId: effectiveUserId,
      inactivityTimeoutMs: DEFAULT_INACTIVITY_LOCK_MS,
    });
    return () => {
      detach();
      setAssessmentOpen(false);
    };
  }, [effectiveUserId, refreshQuota, setAssessmentOpen]);

  useEffect(() => {
    if (vaultStatus === "UNLOCKED") {
      void refreshPackages();
    } else {
      setPackages([]);
      setOpenedPkg(null);
      setAssessmentOpen(false);
    }
  }, [refreshPackages, setAssessmentOpen, vaultStatus]);

  useEffect(() => {
    setAssessmentOpen(openedPkg !== null);
  }, [openedPkg, setAssessmentOpen]);

  const eligibleOnlineAssignments = useMemo(() => {
    const items = candidatesQuery.data?.items ?? [];
    return items.filter((a) => a.status === "SCHEDULED" || a.status === "IN_PROGRESS");
  }, [candidatesQuery.data]);

  const handleSetupVault = async (e: FormEvent) => {
    e.preventDefault();
    if (!effectiveUserId) return;
    if (passphraseInput.length < MIN_PASSPHRASE_LENGTH) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: t("offline.vault.minLengthErr", { min: MIN_PASSPHRASE_LENGTH }),
      });
      return;
    }
    if (passphraseInput !== confirmInput) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: t("offline.vault.mismatchErr"),
      });
      return;
    }
    setBusyVault(true);
    try {
      const res = await setupVaultAndUnlock(effectiveUserId, passphraseInput);
      emitOfflineStatusChanged();
      setPassphraseInput("");
      setConfirmInput("");
      pushToast({
        variant: "success",
        title: t("offline.vault.setupSuccessTitle"),
        message: t("offline.vault.setupSuccessBody", { iterations: res.iterations }),
      });
    } catch (err) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: err instanceof Error ? err.message : "Vault setup failed.",
      });
    } finally {
      setBusyVault(false);
    }
  };

  const handleUnlockVault = async (e: FormEvent) => {
    e.preventDefault();
    if (!effectiveUserId) return;
    setBusyVault(true);
    try {
      await unlockVault(effectiveUserId, passphraseInput);
      emitOfflineStatusChanged();
      setPassphraseInput("");
      pushToast({
        variant: "success",
        title: t("offline.vault.unlockedToast"),
        message: t("offline.vault.unlockedToast"),
      });
    } catch (err) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: err instanceof Error ? err.message : "Unlock failed.",
      });
    } finally {
      setBusyVault(false);
    }
  };

  const handleChangePassphrase = async (e: FormEvent) => {
    e.preventDefault();
    if (!effectiveUserId) return;
    setBusyVault(true);
    try {
      const res = await changeVaultPassphrase(effectiveUserId, currentPinInput, newPinInput);
      setCurrentPinInput("");
      setNewPinInput("");
      setShowChangePin(false);
      pushToast({
        variant: "success",
        title: t("offline.vault.changedToast"),
        message: t("offline.vault.setupSuccessBody", { iterations: res.iterations }),
      });
    } catch (err) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: err instanceof Error ? err.message : "Passphrase update failed.",
      });
    } finally {
      setBusyVault(false);
    }
  };

  const handleWipeNow = async () => {
    if (!effectiveUserId) return;
    await wipeAllOfflineData(effectiveUserId);
    emitOfflineStatusChanged();
    setPackages([]);
    setOpenedPkg(null);
    await refreshQuota();
    pushToast({
      variant: "info",
      title: t("offline.vault.wipedToast"),
      message: t("offline.vault.wipedToast"),
    });
  };

  const handlePrepareDownload = async (assignmentId: number) => {
    if (!effectiveUserId) return;
    setDownloadingId(assignmentId);
    try {
      const existing = packages.find((p) => p.assignmentId === assignmentId);
      const res = await downloadOfflinePackage(assignmentId, existing?.etag);
      if (res.notModified) {
        pushToast({
          variant: "info",
          title: t("offline.prepare.upToDateToast"),
          message: t("offline.prepare.upToDateToast"),
        });
        return;
      }
      const saved = await saveOfflinePackage(effectiveUserId, res.data);
      emitOfflineStatusChanged();
      await refreshPackages();
      await refreshQuota();
      pushToast({
        variant: saved.quotaWarning ? "warning" : "success",
        title: t("offline.prepare.downloadedToast"),
        message: saved.quotaWarning
          ? t("offline.quota.lowWarning")
          : t("offline.prepare.expiresInfo", {
              date: new Date(res.data.expires_at).toLocaleDateString(),
            }),
      });
    } catch (err) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapApiError(err).message || (err instanceof Error ? err.message : "Download failed."),
      });
    } finally {
      setDownloadingId(null);
    }
  };

  const handleCheckStale = async (pkg: OfflinePackageSummary) => {
    try {
      const meta = await checkOfflinePackageEtag(pkg.assignmentId);
      const msg =
        meta.etag && meta.etag !== pkg.etag
          ? t("offline.packages.staleDetected")
          : t("offline.packages.freshDetected");
      setEtagStatusByAssn((prev) => ({ ...prev, [pkg.assignmentId]: msg }));
    } catch (err) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapApiError(err).message,
      });
    }
  };

  const handleOpenOfflinePackage = async (assignmentId: number) => {
    if (!effectiveUserId) return;
    try {
      const pkg = await readOfflinePackage(effectiveUserId, assignmentId);
      setOpenedPkg(pkg);
    } catch (err) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: err instanceof Error ? err.message : "Unable to open package.",
      });
    }
  };

  if (!effectiveUserId) return null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">{t("offline.page.title")}</h1>
          <p className="mt-1 text-sm text-slate-600">{t("offline.page.subtitle")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <StatusChip
            label={
              vaultStatus === "UNLOCKED"
                ? t("offline.vault.statusUnlocked")
                : vaultStatus === "LOCKED"
                  ? t("offline.vault.statusLocked")
                  : t("offline.vault.statusUnconfigured")
            }
            tone={
              vaultStatus === "UNLOCKED"
                ? "success"
                : vaultStatus === "LOCKED"
                  ? "warning"
                  : "neutral"
            }
          />
          {vaultStatus === "UNLOCKED" && (
            <>
              <Button
                variant="secondary"
                onClick={() => {
                  if (effectiveUserId) void lockVault(effectiveUserId);
                  emitOfflineStatusChanged();
                }}
              >
                <Lock className="h-4 w-4" aria-hidden="true" />
                {t("offline.vault.lockNowBtn")}
              </Button>
              <Button variant="secondary" onClick={() => setShowChangePin((v) => !v)}>
                <KeyRound className="h-4 w-4" aria-hidden="true" />
                {t("offline.vault.changeBtn")}
              </Button>
            </>
          )}
          <Button variant="danger" onClick={() => void handleWipeNow()}>
            <Trash2 className="h-4 w-4" aria-hidden="true" />
            {t("offline.vault.wipeNowBtn")}
          </Button>
          {hasOnlineSession && (
            <Link
              to="/assessor/sync"
              className="inline-flex items-center gap-1.5 rounded-xl border border-sky-300 bg-sky-50 px-3 py-2 text-xs font-semibold text-sky-900 hover:bg-sky-100"
            >
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
              {t("offline.sync.openSyncCenterBtn")}
            </Link>
          )}
        </div>
      </div>

      {/* Known limitation & Storage quota banner */}
      <div className="grid gap-3 md:grid-cols-2">
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-950">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
            <div>
              <p className="font-semibold">{t("offline.limitation.title")}</p>
              <p className="mt-0.5 text-amber-900">{t("offline.limitation.noStartBody")}</p>
            </div>
          </div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-3.5 text-xs text-slate-700">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 font-semibold text-slate-900">
              <HardDrive className="h-4 w-4 text-sky-600" />
              {t("offline.quota.title")}
            </span>
            {quota?.persisted !== null && (
              <StatusChip
                label={
                  quota?.persisted
                    ? t("offline.quota.persistedYes")
                    : t("offline.quota.persistedNo")
                }
                tone={quota?.persisted ? "success" : "neutral"}
              />
            )}
          </div>
          <p className="mt-1">
            {t("offline.quota.summary", {
              used: formatBytes(quota?.usageBytes ?? null),
              remaining: formatBytes(quota?.remainingBytes ?? null),
            })}
          </p>
          {quota?.isLow && (
            <p className="mt-1 font-medium text-rose-700">{t("offline.quota.lowWarning")}</p>
          )}
        </div>
      </div>

      {/* Vault Setup / Unlock / Change Passphrase */}
      {vaultStatus === "UNCONFIGURED" && (
        <form
          onSubmit={(e) => void handleSetupVault(e)}
          className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
        >
          <div className="flex items-start gap-2 rounded-xl border border-sky-200 bg-sky-50 p-3 text-xs text-sky-950">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-sky-700" />
            <div className="space-y-1">
              <p className="font-semibold">{t("offline.vault.honestNoticeTitle")}</p>
              <p>{t("offline.vault.honestNoticeBody")}</p>
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label
                htmlFor="vault-setup-pass"
                className="block text-xs font-semibold text-slate-700"
              >
                {t("offline.vault.setupLabel")}
              </label>
              <input
                id="vault-setup-pass"
                type="password"
                autoComplete="new-password"
                required
                minLength={MIN_PASSPHRASE_LENGTH}
                value={passphraseInput}
                onChange={(e) => setPassphraseInput(e.target.value)}
                placeholder={t("offline.vault.passphrasePlaceholder")}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label
                htmlFor="vault-setup-confirm"
                className="block text-xs font-semibold text-slate-700"
              >
                {t("offline.vault.confirmLabel")}
              </label>
              <input
                id="vault-setup-confirm"
                type="password"
                autoComplete="new-password"
                required
                minLength={MIN_PASSPHRASE_LENGTH}
                value={confirmInput}
                onChange={(e) => setConfirmInput(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
          </div>
          <Button type="submit" disabled={busyVault || !isOnline}>
            <KeyRound className="h-4 w-4" aria-hidden="true" />
            {t("offline.vault.setupBtn")}
          </Button>
          {!isOnline && (
            <p className="text-xs text-amber-700">{t("offline.vault.setupNeedsOnline")}</p>
          )}
        </form>
      )}

      {vaultStatus === "LOCKED" && (
        <form
          onSubmit={(e) => void handleUnlockVault(e)}
          className="space-y-3 rounded-2xl border border-amber-200 bg-white p-5 shadow-sm"
        >
          <div className="flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-base font-semibold text-slate-900">
              <Lock className="h-4 w-4 text-amber-600" />
              {t("offline.vault.unlockTitle")}
            </h2>
            {failedAttempts > 0 && (
              <span className="text-xs font-semibold text-rose-700">
                {t("offline.vault.attemptsLabel", { count: failedAttempts, max: 5 })}
              </span>
            )}
          </div>
          <p className="text-xs text-slate-600">{t("offline.vault.honestNoticeBody")}</p>
          <div className="flex flex-wrap gap-2">
            <input
              aria-label={t("offline.vault.unlockLabel")}
              type="password"
              autoComplete="current-password"
              required
              value={passphraseInput}
              onChange={(e) => setPassphraseInput(e.target.value)}
              placeholder={t("offline.vault.passphrasePlaceholder")}
              className="min-w-[220px] flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
            <Button type="submit" disabled={busyVault}>
              <Unlock className="h-4 w-4" aria-hidden="true" />
              {t("offline.vault.unlockBtn")}
            </Button>
          </div>
          {iterations && (
            <p className="text-[11px] text-slate-500">
              PBKDF2-SHA256 iterations: {iterations.toLocaleString()}
            </p>
          )}
        </form>
      )}

      {vaultStatus === "UNLOCKED" && showChangePin && (
        <form
          onSubmit={(e) => void handleChangePassphrase(e)}
          className="space-y-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
        >
          <h3 className="text-sm font-semibold text-slate-900">
            {t("offline.vault.changeBtn")}
          </h3>
          <p className="text-xs text-slate-600">{t("offline.vault.rewrapNotice")}</p>
          <div className="grid gap-3 sm:grid-cols-2">
            <input
              type="password"
              required
              value={currentPinInput}
              onChange={(e) => setCurrentPinInput(e.target.value)}
              placeholder={t("offline.vault.currentPlaceholder")}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
            <input
              type="password"
              required
              minLength={MIN_PASSPHRASE_LENGTH}
              value={newPinInput}
              onChange={(e) => setNewPinInput(e.target.value)}
              placeholder={t("offline.vault.newPlaceholder")}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
          <Button type="submit" disabled={busyVault}>
            {t("offline.vault.confirmChangeBtn")}
          </Button>
        </form>
      )}

      {/* Downloaded Offline Assessments (works with ZERO network once unlocked) */}
      {vaultStatus === "UNLOCKED" && (
        <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-semibold text-slate-900">
                {t("offline.packages.title")}
              </h2>
              <p className="text-xs text-slate-600">{t("offline.packages.expiryAuthorityNote")}</p>
            </div>
            {iterations && (
              <span className="font-mono text-[11px] text-slate-500">
                PBKDF2: {iterations.toLocaleString()} iter
              </span>
            )}
          </div>

          {loadingPackages ? (
            <LoadingState label={t("common.loading")} />
          ) : packages.length === 0 ? (
            <EmptyState
              title={t("offline.packages.emptyTitle")}
              description={t("offline.packages.emptyDesc")}
            />
          ) : (
            <div className="grid gap-3 md:grid-cols-2">
              {packages.map((pkg) => (
                <div
                  key={pkg.assignmentId}
                  data-testid={`offline-pkg-card-${pkg.assignmentId}`}
                  className="flex flex-col justify-between rounded-xl border border-slate-200 p-4 text-xs"
                >
                  <div className="space-y-1">
                    <div className="flex items-center justify-between">
                      <span className="text-sm font-bold text-slate-900">
                        {pkg.assignment.worker_display_name}
                      </span>
                      <StatusChip label={pkg.assignment.status} tone="info" />
                    </div>
                    <p className="text-slate-700">
                      {pkg.assignment.qualification_code} · {pkg.assignment.qualification_title} (
                      {pkg.assignment.qualification_version})
                    </p>
                    {pkg.assignment.worker_trade && (
                      <p className="text-slate-500">Trade: {pkg.assignment.worker_trade}</p>
                    )}
                    <p className="text-slate-500">
                      {pkg.tasksCount} NOS · {pkg.criteriaCount} criteria · {pkg.resultsCount}{" "}
                      saved · {formatBytes(pkg.byteSize)}
                    </p>
                    <p className="text-slate-500">
                      {t("offline.packages.expiresAtLabel", {
                        date: new Date(pkg.expiresAt).toLocaleString(),
                      })}
                    </p>
                    {etagStatusByAssn[pkg.assignmentId] && (
                      <p className="font-medium text-sky-700">
                        {etagStatusByAssn[pkg.assignmentId]}
                      </p>
                    )}
                  </div>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Button
                      variant="primary"
                      onClick={() => void handleOpenOfflinePackage(pkg.assignmentId)}
                    >
                      {t("offline.packages.openBtn")}
                    </Button>
                    {isOnline && (
                      <Button
                        variant="secondary"
                        onClick={() => void handleCheckStale(pkg)}
                      >
                        <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                        {t("offline.packages.checkUpdatesBtn")}
                      </Button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}

          {openedPkg && (
            <OfflinePackageScorer
              ownerUserId={effectiveUserId}
              pkg={openedPkg}
              onClose={() => setOpenedPkg(null)}
              onLocalChange={() => {
                void refreshPackages();
                emitOfflineStatusChanged();
              }}
            />
          )}
        </section>
      )}

      {/* Prepare for Offline (when online & signed in) */}
      {isOnline && hasOnlineSession && (
        <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              {t("offline.prepare.title")}
            </h2>
            <p className="mt-0.5 text-xs text-slate-600">{t("offline.prepare.scopeSummary")}</p>
          </div>

          {candidatesQuery.isLoading ? (
            <LoadingState label={t("common.loading")} />
          ) : eligibleOnlineAssignments.length === 0 ? (
            <EmptyState
              title={t("offline.prepare.noneTitle")}
              description={t("offline.prepare.noneDesc")}
            />
          ) : (
            <div className="divide-y divide-slate-100 rounded-xl border border-slate-200">
              {eligibleOnlineAssignments.map((assn) => {
                const alreadyDownloaded = packages.some(
                  (p) => p.assignmentId === assn.assignment_id,
                );
                return (
                  <div
                    key={assn.assignment_id}
                    data-testid={`prepare-row-${assn.assignment_id}`}
                    className="flex flex-wrap items-center justify-between gap-3 p-3.5 text-xs"
                  >
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-semibold text-slate-900">
                          {assn.worker_name}
                        </span>
                        <StatusChip label={assn.status} tone="info" />
                        {alreadyDownloaded && (
                          <span className="inline-flex items-center gap-1 font-medium text-emerald-700">
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            {t("offline.prepare.savedBadge")}
                          </span>
                        )}
                      </div>
                      <p className="mt-0.5 text-slate-600">
                        {assn.qualification_code} · {assn.qualification_title}
                        {assn.worker_trade ? ` · ${assn.worker_trade}` : ""}
                      </p>
                    </div>
                    <Button
                      variant="primary"
                      disabled={
                        vaultStatus !== "UNLOCKED" || downloadingId === assn.assignment_id
                      }
                      onClick={() => void handlePrepareDownload(assn.assignment_id)}
                    >
                      <Download className="h-4 w-4" aria-hidden="true" />
                      {alreadyDownloaded
                        ? t("offline.prepare.refreshBtn")
                        : t("offline.prepare.downloadBtn")}
                    </Button>
                  </div>
                );
              })}
            </div>
          )}
          {vaultStatus !== "UNLOCKED" && eligibleOnlineAssignments.length > 0 && (
            <p className="text-xs font-medium text-amber-700">
              {t("offline.prepare.unlockFirstHint")}
            </p>
          )}
        </section>
      )}
    </div>
  );
}
