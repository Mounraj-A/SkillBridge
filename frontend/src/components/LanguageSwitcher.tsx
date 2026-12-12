import { Languages } from "lucide-react";
import { useTranslation } from "react-i18next";

import { setAppLanguage, SupportedLanguage } from "../i18n";

export function LanguageSwitcher() {
  const { i18n, t } = useTranslation();
  const current: SupportedLanguage = i18n.language === "ta" ? "ta" : "en";

  const toggleLanguage = (lang: SupportedLanguage) => {
    setAppLanguage(lang);
  };

  return (
    <div
      className="inline-flex items-center gap-1 rounded-xl border border-slate-300 bg-white p-1"
      role="group"
      aria-label={t("language.label")}
    >
      <Languages className="ml-1.5 h-4 w-4 text-slate-700" aria-hidden="true" />
      <button
        type="button"
        onClick={() => toggleLanguage("en")}
        aria-pressed={current === "en"}
        className={`min-h-[44px] min-w-[44px] rounded-lg px-2.5 text-sm font-semibold transition-colors ${
          current === "en"
            ? "bg-brand-600 text-white"
            : "text-slate-800 hover:bg-slate-100"
        }`}
      >
        EN
      </button>
      <button
        type="button"
        onClick={() => toggleLanguage("ta")}
        aria-pressed={current === "ta"}
        className={`min-h-[44px] min-w-[44px] rounded-lg px-2.5 text-sm font-semibold transition-colors ${
          current === "ta"
            ? "bg-brand-600 text-white"
            : "text-slate-800 hover:bg-slate-100"
        }`}
      >
        தமிழ்
      </button>
    </div>
  );
}
