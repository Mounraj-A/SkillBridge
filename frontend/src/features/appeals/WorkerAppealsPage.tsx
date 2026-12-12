import { MessageSquareWarning, PlusCircle, ShieldAlert } from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { useWorkerAssessmentsQuery } from "../worker/api";
import {
  AppealSubjectType,
  OtherAppealCategory,
  useCreateWorkerAppealMutation,
  useWithdrawWorkerAppealMutation,
  useWorkerAppealsQuery,
} from "./api";

export function WorkerAppealsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const [searchParams] = useSearchParams();

  const initialAssignmentId = searchParams.get("assignmentId") ?? "";
  const initialSubject =
    (searchParams.get("subjectType") as AppealSubjectType | null) ?? "REPORT_DECISION";

  const [assignmentId, setAssignmentId] = useState(initialAssignmentId);
  const [subjectType, setSubjectType] = useState<AppealSubjectType>(initialSubject);
  const [category, setCategory] = useState<OtherAppealCategory>("other");
  const [reason, setReason] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const appealsQuery = useWorkerAppealsQuery();
  const assessmentsQuery = useWorkerAssessmentsQuery();
  const createAppeal = useCreateWorkerAppealMutation();
  const withdrawAppeal = useWithdrawWorkerAppealMutation();

  if (appealsQuery.isLoading || assessmentsQuery.isLoading) return <LoadingState />;
  if (appealsQuery.error) {
    const mapped = mapApiError(appealsQuery.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void appealsQuery.refetch()}
      />
    );
  }

  const appeals = appealsQuery.data ?? [];
  const assessments = assessmentsQuery.data ?? [];
  const selectedAssnId = assignmentId || (assessments[0] ? String(assessments[0].id) : "");

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    if (!selectedAssnId) {
      setFormError(t("appeals.worker.noAssignmentErr"));
      return;
    }
    if (reason.includes("<") || reason.includes(">")) {
      setFormError(t("appeals.common.plainTextOnlyErr"));
      return;
    }
    if (reason.trim().length < 10) {
      setFormError(t("appeals.worker.reasonTooShortErr"));
      return;
    }
    try {
      await createAppeal.mutateAsync({
        assignment_id: Number(selectedAssnId),
        subject_type: subjectType,
        category: subjectType === "OTHER" ? category : null,
        reason: reason.trim(),
      });
      setReason("");
      pushToast({
        variant: "success",
        title: t("appeals.worker.createdTitle"),
        message: t("appeals.worker.createdMsg"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      setFormError(mapped.backendMessage || mapped.message);
    }
  };

  const handleWithdraw = async (appealId: number, version: number) => {
    try {
      await withdrawAppeal.mutateAsync({ appealId, expected_version: version });
      pushToast({
        variant: "info",
        title: t("appeals.worker.withdrawnTitle"),
        message: t("appeals.worker.withdrawnMsg"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <MessageSquareWarning className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("appeals.worker.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("appeals.worker.subtitle")}</p>

        <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-950">
          <div className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <p>{t("appeals.common.disclaimer")}</p>
          </div>
        </div>
      </section>

      {/* Submit plain-text appeal */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="flex items-center gap-2 text-lg font-bold text-slate-900">
          <PlusCircle className="h-5 w-5 text-brand-600" aria-hidden="true" />
          <span>{t("appeals.worker.newHeading")}</span>
        </h2>

        <form onSubmit={(e) => void handleCreate(e)} className="mt-4 space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="appeal-assignment"
                className="mb-1 block text-xs font-semibold text-slate-700"
              >
                {t("appeals.worker.assignmentLabel")}
              </label>
              <select
                id="appeal-assignment"
                value={selectedAssnId}
                onChange={(e) => setAssignmentId(e.target.value)}
                className="min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm"
              >
                {assessments.length === 0 ? (
                  <option value="">{t("appeals.worker.noAssessmentsOpt")}</option>
                ) : (
                  assessments.map((a) => (
                    <option key={a.id} value={String(a.id)}>
                      {a.qualification_title || `#${a.id}`} ({a.status})
                    </option>
                  ))
                )}
              </select>
            </div>

            <div>
              <label
                htmlFor="appeal-subject"
                className="mb-1 block text-xs font-semibold text-slate-700"
              >
                {t("appeals.worker.subjectLabel")}
              </label>
              <select
                id="appeal-subject"
                value={subjectType}
                onChange={(e) => setSubjectType(e.target.value as AppealSubjectType)}
                className="min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm"
              >
                <option value="REPORT_DECISION">{t("appeals.subjects.REPORT_DECISION")}</option>
                <option value="GAP_RESULT">{t("appeals.subjects.GAP_RESULT")}</option>
                <option value="TRAINING_PLAN">{t("appeals.subjects.TRAINING_PLAN")}</option>
                <option value="OTHER">{t("appeals.subjects.OTHER")}</option>
              </select>
            </div>
          </div>

          {subjectType === "OTHER" && (
            <div>
              <label
                htmlFor="appeal-category"
                className="mb-1 block text-xs font-semibold text-slate-700"
              >
                {t("appeals.worker.categoryLabel")}
              </label>
              <select
                id="appeal-category"
                value={category}
                onChange={(e) => setCategory(e.target.value as OtherAppealCategory)}
                className="min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm sm:max-w-xs"
              >
                <option value="access">{t("appeals.categories.access")}</option>
                <option value="scheduling">{t("appeals.categories.scheduling")}</option>
                <option value="data">{t("appeals.categories.data")}</option>
                <option value="other">{t("appeals.categories.other")}</option>
              </select>
            </div>
          )}

          <div>
            <label
              htmlFor="appeal-reason"
              className="mb-1 block text-xs font-semibold text-slate-700"
            >
              {t("appeals.worker.reasonLabel")}
            </label>
            <textarea
              id="appeal-reason"
              rows={4}
              required
              maxLength={1500}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={t("appeals.worker.reasonPlaceholder")}
              className="w-full rounded-xl border border-slate-300 p-3 text-sm"
            />
          </div>

          {formError && (
            <p role="alert" className="text-xs font-semibold text-rose-700">
              {formError}
            </p>
          )}

          <Button
            type="submit"
            variant="primary"
            disabled={createAppeal.isPending || assessments.length === 0}
          >
            <span>{t("appeals.worker.submitBtn")}</span>
          </Button>
        </form>
      </section>

      {/* Worker appeal history */}
      <section className="space-y-3">
        <h2 className="text-lg font-bold text-slate-900">{t("appeals.worker.historyHeading")}</h2>
        {appeals.length === 0 ? (
          <EmptyState description={t("appeals.worker.empty")} />
        ) : (
          appeals.map((ap) => (
            <article
              key={ap.id}
              className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-bold text-slate-700">
                      {ap.qualification_code} · {t(`appeals.subjects.${ap.subject_type}`)}
                    </span>
                    {ap.category && (
                      <StatusChip label={t(`appeals.categories.${ap.category}`)} tone="neutral" />
                    )}
                    <StatusChip
                      label={ap.status}
                      tone={
                        ap.status === "RESPONDED" || ap.status === "CLOSED"
                          ? "success"
                          : ap.status === "WITHDRAWN"
                            ? "neutral"
                            : "info"
                      }
                    />
                  </div>
                  <h3 className="mt-1 text-base font-bold text-slate-900">
                    {ap.qualification_title}
                  </h3>
                </div>

                {(ap.status === "OPEN" || ap.status === "UNDER_REVIEW") && (
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={withdrawAppeal.isPending}
                    onClick={() => void handleWithdraw(ap.id, ap.version)}
                  >
                    {t("appeals.worker.withdrawBtn")}
                  </Button>
                )}
              </div>

              <p className="mt-3 whitespace-pre-wrap rounded-xl bg-slate-50 p-3 text-sm text-slate-800">
                {ap.reason}
              </p>

              {ap.response_text && (
                <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50/60 p-4">
                  <p className="text-xs font-bold uppercase text-emerald-900">
                    {t("appeals.worker.officialResponseHeading")}
                  </p>
                  <p className="mt-1 whitespace-pre-wrap text-sm text-slate-900">
                    {ap.response_text}
                  </p>
                </div>
              )}

              <p className="mt-3 text-xs text-slate-500">
                {ap.disclaimer} · {new Date(ap.created_at).toLocaleString()}
              </p>
            </article>
          ))
        )}
      </section>
    </div>
  );
}
