import { ShieldCheck, WifiOff } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { ConnectivityBanner } from "../../components/ConnectivityBanner";
import { OfflineAssessmentsPage } from "./OfflineAssessmentsPage";
import { listConfiguredVaultUserIds } from "./offlineScoringService";

/**
 * Offline entry route (`/offline`):
 * - Static zero-data fallback when no local offline vault is configured.
 * - When a configured local vault exists (`vaultMeta`), hosts the pure-offline
 *   PIN-locked workspace without storing or requiring any JWT tokens in storage.
 */
export function OfflineFallbackPage() {
  const { t } = useTranslation();
  const [vaultUserIds, setVaultUserIds] = useState<number[] | null>(null);
  const [selectedUserId, setSelectedUserId] = useState<number | null>(null);

  useEffect(() => {
    let active = true;
    void listConfiguredVaultUserIds()
      .then((ids) => {
        if (!active) return;
        setVaultUserIds(ids);
        if (ids.length > 0) {
          setSelectedUserId((prev) => (prev && ids.includes(prev) ? prev : ids[0]));
        }
      })
      .catch(() => {
        if (active) setVaultUserIds([]);
      });
    return () => {
      active = false;
    };
  }, []);

  if (vaultUserIds === null) {
    return (
      <div className="min-h-screen bg-slate-50">
        <ConnectivityBanner />
        <div className="flex min-h-[50vh] items-center justify-center p-4 text-sm text-slate-600">
          {t("common.loading")}
        </div>
      </div>
    );
  }

  if (vaultUserIds.length === 0 || selectedUserId === null) {
    return (
      <div className="min-h-screen bg-slate-50">
        <ConnectivityBanner />
        <div className="flex min-h-[60vh] items-center justify-center p-4">
          <div className="max-w-md space-y-3 rounded-2xl border border-slate-200 bg-white p-6 text-center shadow-sm">
            <WifiOff className="mx-auto h-10 w-10 text-slate-400" aria-hidden="true" />
            <h1 className="text-lg font-bold text-slate-900">{t("offline.fallback.title")}</h1>
            <p className="text-sm text-slate-600">{t("offline.fallback.description")}</p>
            <div className="flex justify-center gap-2 pt-2">
              <Link
                to="/assessor/offline"
                className="rounded-xl bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
              >
                {t("offline.fallback.openOfflineAssessments")}
              </Link>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <ConnectivityBanner />
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-brand-600 text-white">
              <ShieldCheck className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <p className="text-base font-bold text-slate-900">{t("app.name")}</p>
              <p className="text-xs text-amber-800">{t("offline.fallback.vaultShellSubtitle")}</p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs">
            {vaultUserIds.length > 1 && (
              <label className="inline-flex items-center gap-1.5 font-medium text-slate-700">
                <span>Vault User:</span>
                <select
                  aria-label="Select local offline vault user"
                  value={selectedUserId}
                  onChange={(e) => setSelectedUserId(Number(e.target.value))}
                  className="rounded-lg border border-slate-300 px-2 py-1 text-xs"
                >
                  {vaultUserIds.map((id) => (
                    <option key={id} value={id}>
                      Assessor #{id}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <Link
              to="/login"
              className="rounded-lg border border-slate-300 px-3 py-1.5 font-semibold text-slate-700 hover:bg-slate-50"
            >
              {t("offline.fallback.signInLink")}
            </Link>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-4 py-6">
        <OfflineAssessmentsPage offlineUserId={selectedUserId} />
      </main>
    </div>
  );
}
