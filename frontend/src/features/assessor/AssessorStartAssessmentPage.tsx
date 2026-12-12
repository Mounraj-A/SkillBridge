import { AlertTriangle, PlayCircle, ShieldCheck } from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { validateIdentityNote } from "../assessments/sharedValidation";
import {
  IdentityCheckMethod,
  useAssessorCandidateDetailQuery,
  useStartAssessmentMutation,
} from "./api";

export function AssessorStartAssessmentPage() {
  const { assignmentId } = useParams<{ assignmentId: string }>();
  const idNum = Number(assignmentId);
  const { t } = useTranslation();
  const navigate = useNavigate();
  const pushToast = useToastStore((s) => s.pushToast);

  const detailQuery = useAssessorCandidateDetailQuery(idNum);
  const startMutation = useStartAssessmentMutation();

  const [method, setMethod] = useState<IdentityCheckMethod>("VISUAL");
  const [note, setNote] = useState("");
  const [noteError, setNoteError] = useState<string | null>(null);

  if (detailQuery.isLoading) return <LoadingState />;
  if (detailQuery.error || !detailQuery.data) {
    const mapped = mapApiError(detailQuery.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void detailQuery.refetch()}
      />
    );
  }

  const d = detailQuery.data;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const noteCheck = validateIdentityNote(note);
    if (!noteCheck.valid) {
      setNoteError(noteCheck.error || t("assessor.start.noIdNumbersError"));
      return;
    }
    setNoteError(null);
    try {
      await startMutation.mutateAsync({
        assignmentId: d.assignment.id,
        method,
        note: noteCheck.cleaned || undefined,
      });
      pushToast({
        variant: "success",
        title: t("assessor.start.title"),
        message: t("assessor.start.startedMsg"),
      });
      navigate(`/assessor/candidates/${d.assignment.id}/checklist`);
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
        traceId: mapped.traceId,
        code: mapped.code,
        status: mapped.status,
      });
    }
  };

  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <Link
          to={`/assessor/candidates/${d.assignment.id}`}
          className="text-xs font-semibold text-brand-700 hover:underline"
        >
          ← {t("assessor.start.backToDetail")}
        </Link>
        <h1 className="mt-2 flex items-center gap-2 text-2xl font-bold text-slate-900">
          <PlayCircle className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("assessor.start.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          {d.profile.worker_name} • {d.assignment.qualification_code} (v
          {d.assignment.qualification_version})
        </p>

        <div className="mt-4 grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm sm:grid-cols-2">
          <div>
            <p className="text-xs font-semibold uppercase text-slate-500">
              {t("assessor.start.statusLabel")}
            </p>
            <div className="mt-1">
              <StatusChip label={d.assignment.status} tone="info" />
            </div>
          </div>
          <div>
            <p className="text-xs font-semibold uppercase text-slate-500">
              {t("assessor.start.mediaConsentLabel")}
            </p>
            <div className="mt-1">
              <StatusChip
                label={
                  d.media_consent_granted
                    ? t("assessor.detail.profile.mediaGranted")
                    : t("assessor.detail.profile.mediaMissing")
                }
                tone={d.media_consent_granted ? "success" : "danger"}
              />
            </div>
          </div>
          {d.assignment.scheduled_at && (
            <div className="sm:col-span-2">
              <p className="text-xs font-semibold uppercase text-slate-500">
                {t("assessor.start.scheduledAtLabel")}
              </p>
              <p className="mt-0.5 font-medium text-slate-900">
                {new Date(d.assignment.scheduled_at).toLocaleString()} ({d.assignment.duration_minutes}{" "}
                min)
              </p>
            </div>
          )}
        </div>

        {!d.media_consent_granted && (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2 rounded-xl border border-rose-300 bg-rose-50 p-3.5 text-sm font-medium text-rose-900"
          >
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
            <span>{t("assessor.start.mediaConsentBlocked")}</span>
          </div>
        )}
      </section>

      <form
        onSubmit={(e) => void handleSubmit(e)}
        noValidate
        className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <h2 className="flex items-center gap-2 text-lg font-bold text-slate-900">
          <ShieldCheck className="h-5 w-5 text-brand-600" aria-hidden="true" />
          <span>{t("assessor.start.identityTitle")}</span>
        </h2>

        <label className="block">
          <span className="mb-1 block text-xs font-semibold text-slate-700">
            {t("assessor.start.methodLabel")}
          </span>
          <select
            aria-label={t("assessor.start.methodLabel")}
            value={method}
            onChange={(e) => setMethod(e.target.value as IdentityCheckMethod)}
            className="min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            <option value="VISUAL">{t("assessor.start.methods.VISUAL")}</option>
            <option value="ID_DOCUMENT">{t("assessor.start.methods.ID_DOCUMENT")}</option>
            <option value="OTHER">{t("assessor.start.methods.OTHER")}</option>
          </select>
        </label>

        <label className="block">
          <span className="mb-1 block text-xs font-semibold text-slate-700">
            {t("assessor.start.noteLabel")}
          </span>
          <p className="mb-1.5 text-xs font-semibold text-amber-800">
            {t("assessor.start.doNotRecordIds")}
          </p>
          <textarea
            rows={3}
            maxLength={250}
            value={note}
            onChange={(e) => {
              setNote(e.target.value);
              if (noteError) setNoteError(null);
            }}
            placeholder={t("assessor.start.notePlaceholder")}
            className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
          />
          {noteError && (
            <p role="alert" className="mt-1 text-xs font-semibold text-rose-700">
              {noteError}
            </p>
          )}
        </label>

        <div className="flex flex-wrap gap-3">
          <Button
            type="submit"
            variant="primary"
            disabled={!d.media_consent_granted || startMutation.isPending}
          >
            {t("assessor.start.confirmBtn")}
          </Button>
          <Link
            to={`/assessor/schedule?assignmentId=${d.assignment.id}`}
            className="inline-flex min-h-[44px] items-center rounded-xl border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-100"
          >
            {t("assessor.start.requestRescheduleLink")}
          </Link>
        </div>
      </form>
    </div>
  );
}
