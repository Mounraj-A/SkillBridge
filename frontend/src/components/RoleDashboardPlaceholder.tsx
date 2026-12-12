import { useTranslation } from "react-i18next";

import { StatusChip } from "./StatusChip";
import { useAuthStore } from "../features/auth/store";

export function RoleDashboardPlaceholder() {
  const { t } = useTranslation();
  const user = useAuthStore((s) => s.user);

  const roleLabel = user ? t(`roles.${user.role}`) : "";

  return (
    <div className="space-y-4">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-bold text-slate-900">
              {t("dashboard.welcome", { name: user?.name ?? "" })}
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {t("dashboard.signedInAs")}:{" "}
              <span className="font-semibold text-slate-900">{roleLabel}</span>
            </p>
          </div>
          {user && <StatusChip label={user.role} tone="info" />}
        </div>
      </section>

      <section className="rounded-2xl border border-dashed border-slate-300 bg-white p-6">
        <h2 className="text-lg font-semibold text-slate-900">
          {t("dashboard.placeholderCardTitle", { role: roleLabel })}
        </h2>
        <p className="mt-2 text-sm text-slate-600">{t("dashboard.placeholderCardDesc")}</p>
      </section>
    </div>
  );
}

export function SectionPlaceholder({ titleKey }: { titleKey: string }) {
  const { t } = useTranslation();
  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-bold text-slate-900">{t(titleKey)}</h1>
        <StatusChip label="PLACEHOLDER" tone="neutral" />
      </div>
      <p className="mt-2 text-sm text-slate-600">{t("common.placeholderNotice")}</p>
    </section>
  );
}
