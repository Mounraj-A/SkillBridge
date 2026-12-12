import { Gauge } from "lucide-react";
import { useTranslation } from "react-i18next";

import { useLowDataMode } from "./lowDataMode";

export function LowDataToggle() {
  const { t } = useTranslation();
  const { lowDataMode, setLowDataMode } = useLowDataMode();

  return (
    <button
      type="button"
      aria-pressed={lowDataMode}
      data-testid="low-data-toggle"
      onClick={() => setLowDataMode(!lowDataMode)}
      title={t("lowData.toggleTitle")}
      className={[
        "inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-semibold transition-colors",
        lowDataMode
          ? "border-amber-700 bg-amber-100 text-amber-950"
          : "border-slate-300 bg-white text-slate-800 hover:bg-slate-100",
      ].join(" ")}
    >
      <Gauge className="h-4 w-4 shrink-0" aria-hidden="true" />
      <span>{lowDataMode ? t("lowData.onBadge") : t("lowData.offLabel")}</span>
    </button>
  );
}
