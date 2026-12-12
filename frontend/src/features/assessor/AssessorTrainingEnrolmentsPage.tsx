import { ClipboardCheck } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { TrainingEnrolmentsReviewPanel } from "../training/TrainingEnrolmentsReviewPanel";

export function AssessorTrainingEnrolmentsPage() {
  const { t } = useTranslation();

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <ClipboardCheck className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("trainingEnrolment.reviewer.title")}</span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {t("trainingEnrolment.reviewer.subtitle")}
            </p>
          </div>
          <Link
            to="/assessor/training"
            className="inline-flex min-h-[44px] items-center rounded-xl border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-100"
          >
            {t("assessor.training.openReviewBtn")}
          </Link>
        </div>
      </section>

      <TrainingEnrolmentsReviewPanel />
    </div>
  );
}
