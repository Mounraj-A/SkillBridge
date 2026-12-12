import { Download, RefreshCw } from "lucide-react";
import { useTranslation } from "react-i18next";

import { usePwaController } from "./usePwaController";

export function PwaStatusBar() {
  const { t } = useTranslation();
  const {
    needRefresh,
    isAssessmentOpen,
    canInstall,
    applyUpdate,
    triggerInstall,
  } = usePwaController();

  if (!needRefresh && !canInstall) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      className="border-b border-sky-200 bg-sky-50 px-4 py-2 text-xs text-sky-950"
    >
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-2">
        {needRefresh && (
          <div className="flex flex-wrap items-center gap-2">
            <RefreshCw className="h-3.5 w-3.5 text-sky-700" aria-hidden="true" />
            <span>
              {isAssessmentOpen
                ? t("offline.pwa.updateDeferred")
                : t("offline.pwa.updateAvailable")}
            </span>
            <button
              type="button"
              disabled={isAssessmentOpen}
              onClick={() => applyUpdate()}
              className="min-h-[44px] rounded-lg bg-sky-700 px-3 py-2 font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
            >
              {t("offline.pwa.reloadNow")}
            </button>
          </div>
        )}
        {canInstall && (
          <button
            type="button"
            onClick={() => void triggerInstall()}
            className="inline-flex min-h-[44px] items-center gap-1 rounded-lg border border-sky-300 bg-white px-3 py-2 font-semibold text-sky-800 hover:bg-sky-100"
          >
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t("offline.pwa.installApp")}</span>
          </button>
        )}
      </div>
    </div>
  );
}
