import { ReactNode } from "react";
import { ShieldCheck } from "lucide-react";
import { useTranslation } from "react-i18next";

import { ConnectivityBanner } from "../../components/ConnectivityBanner";
import { LanguageSwitcher } from "../../components/LanguageSwitcher";

export function AuthLayout({ children }: { children: ReactNode }) {
  const { t } = useTranslation();

  return (
    <div className="min-h-screen bg-slate-50">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-xl focus:bg-brand-600 focus:px-4 focus:py-2 focus:text-sm focus:font-bold focus:text-white"
      >
        {t("a11y.skipToMain", { defaultValue: "Skip to main content" })}
      </a>
      <ConnectivityBanner />

      <div className="mx-auto flex max-w-lg flex-col px-4 py-6 sm:py-10">
        <header className="mb-6 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-brand-600 text-white">
              <ShieldCheck className="h-6 w-6" aria-hidden="true" />
            </div>
            <div>
              <h1 className="text-xl font-bold text-slate-900">{t("app.name")}</h1>
              <p className="text-xs text-slate-700">{t("app.tagline")}</p>
            </div>
          </div>
          <LanguageSwitcher />
        </header>

        <main
          id="main-content"
          tabIndex={-1}
          className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8"
        >
          {children}
        </main>

        <footer className="mt-4 text-center text-xs text-slate-700">
          {t("auth.sessionNotice")}
        </footer>
      </div>
    </div>
  );
}
