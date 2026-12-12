import { HelpCircle, Search } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { EmptyState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { FaqEntry, STATIC_FAQ_ENTRIES } from "./faqData";
import { NextStepsCard } from "./NextStepsCard";

const CATEGORIES: Array<"all" | FaqEntry["category"]> = [
  "all",
  "worker",
  "assessor",
  "reports",
  "notifications",
  "appeals",
  "offline",
];

export function HelpCentrePage() {
  const { t, i18n } = useTranslation();
  const [queryText, setQueryText] = useState("");
  const [category, setCategory] = useState<"all" | FaqEntry["category"]>("all");
  const isTamil = i18n.language.startsWith("ta");

  const norm = queryText.trim().toLowerCase();
  const filtered = STATIC_FAQ_ENTRIES.filter((item) => {
    if (category !== "all" && item.category !== category) return false;
    if (!norm) return true;
    const text = `${item.questionEn} ${item.answerEn} ${item.questionTa} ${item.answerTa}`.toLowerCase();
    return text.includes(norm);
  });

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <HelpCircle className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("help.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("help.subtitle")}</p>

        <div className="relative mt-4">
          <Search
            className="pointer-events-none absolute left-3.5 top-3.5 h-4 w-4 text-slate-400"
            aria-hidden="true"
          />
          <input
            type="search"
            value={queryText}
            onChange={(e) => setQueryText(e.target.value)}
            aria-label={t("help.searchAria")}
            placeholder={t("help.searchPlaceholder")}
            className="min-h-[44px] w-full rounded-xl border border-slate-300 pl-10 pr-4 text-sm"
          />
        </div>

        <div className="mt-3 flex flex-wrap gap-2">
          {CATEGORIES.map((cat) => (
            <button
              key={cat}
              type="button"
              onClick={() => setCategory(cat)}
              className={`min-h-[36px] rounded-full border px-3 py-1 text-xs font-semibold transition ${
                category === cat
                  ? "border-brand-600 bg-brand-600 text-white"
                  : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              {t(`help.categories.${cat}`)}
            </button>
          ))}
        </div>
      </section>

      <NextStepsCard />

      {filtered.length === 0 ? (
        <EmptyState description={t("help.noMatches")} />
      ) : (
        <div className="space-y-3">
          {filtered.map((item) => (
            <article
              key={item.id}
              className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
            >
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-base font-bold text-slate-900">
                  {isTamil ? item.questionTa : item.questionEn}
                </h2>
                <StatusChip label={t(`help.categories.${item.category}`)} tone="neutral" />
              </div>
              <p className="mt-2 text-sm leading-relaxed text-slate-700">
                {isTamil ? item.answerTa : item.answerEn}
              </p>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
