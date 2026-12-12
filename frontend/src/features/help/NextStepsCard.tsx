import { Compass } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { StatusChip } from "../../components/StatusChip";
import { useNextStepsQuery } from "./api";

export function NextStepsCard() {
  const { t } = useTranslation();
  const query = useNextStepsQuery();

  if (query.isLoading || query.error || !query.data) {
    return null;
  }

  const steps = query.data;

  return (
    <section
      data-testid="next-steps-card"
      className="rounded-2xl border border-brand-200 bg-white p-5 shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
          <Compass className="h-5 w-5 text-brand-600" aria-hidden="true" />
          <span>{t("help.nextStepsTitle")}</span>
        </h2>
        <Link
          to="/help"
          className="text-xs font-semibold text-brand-700 hover:underline"
        >
          {t("help.openHelpLink")}
        </Link>
      </div>

      {steps.length === 0 ? (
        <p className="mt-2 text-sm text-slate-600">{t("help.allCaughtUp")}</p>
      ) : (
        <ul className="mt-3 space-y-2.5">
          {steps.slice(0, 4).map((step) => (
            <li
              key={step.step_key}
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3"
            >
              <div className="space-y-0.5">
                <div className="flex items-center gap-2">
                  <p className="text-sm font-semibold text-slate-900">{t(step.title_key)}</p>
                  {step.count !== null && <StatusChip label={String(step.count)} tone="info" />}
                </div>
                <p className="text-xs text-slate-600">{t(step.description_key)}</p>
              </div>
              <Link
                to={step.link}
                className="inline-flex min-h-[40px] items-center rounded-xl bg-brand-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-brand-700"
              >
                {t(step.action_label_key)}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
