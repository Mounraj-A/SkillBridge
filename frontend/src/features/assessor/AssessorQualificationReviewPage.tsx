import { AlertTriangle, CheckCircle2, HelpCircle } from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  useAssessorCandidateDetailQuery,
  useAssessorQualificationDetailQuery,
  useConfirmQualificationMutation,
  useFlagMismatchMutation,
  useRequestMoreInfoMutation,
} from "./api";

export function AssessorQualificationReviewPage() {
  const { assignmentId } = useParams<{ assignmentId: string }>();
  const idNum = Number(assignmentId);
  const { t } = useTranslation();
  const navigate = useNavigate();
  const pushToast = useToastStore((s) => s.pushToast);

  const detailQuery = useAssessorCandidateDetailQuery(idNum);
  const qualId = detailQuery.data?.assignment.qualification_id ?? null;
  const qualQuery = useAssessorQualificationDetailQuery(qualId);

  const confirmMut = useConfirmQualificationMutation();
  const mismatchMut = useFlagMismatchMutation();
  const infoMut = useRequestMoreInfoMutation();

  const [confirmNote, setConfirmNote] = useState("");
  const [mismatchReason, setMismatchReason] = useState("");
  const [mismatchError, setMismatchError] = useState<string | null>(null);
  const [infoMessage, setInfoMessage] = useState("");
  const [infoError, setInfoError] = useState<string | null>(null);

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
  const pinnedVersion = qualQuery.data?.versions.find(
    (v) => v.id === d.assignment.qualification_version_id,
  );

  const handleError = (err: unknown) => {
    const mapped = mapApiError(err);
    pushToast({
      variant: "error",
      title: t("common.errorTitle"),
      message: mapped.backendMessage || mapped.message,
      traceId: mapped.traceId,
      code: mapped.code,
      status: mapped.status,
    });
  };

  const handleConfirm = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await confirmMut.mutateAsync({
        assignmentId: d.assignment.id,
        note: confirmNote.trim() || undefined,
        version: d.assignment.version,
      });
      pushToast({
        variant: "success",
        title: t("assessor.qualReview.title"),
        message: t("assessor.qualReview.confirmedMsg"),
      });
    } catch (err) {
      handleError(err);
    }
  };

  const handleFlagMismatch = async (e: FormEvent) => {
    e.preventDefault();
    const cleaned = mismatchReason.trim();
    if (cleaned.length < 3) {
      setMismatchError(t("assessor.qualReview.reasonRequiredError"));
      return;
    }
    setMismatchError(null);
    try {
      await mismatchMut.mutateAsync({
        assignmentId: d.assignment.id,
        reason: cleaned,
        version: d.assignment.version,
      });
      pushToast({
        variant: "success",
        title: t("assessor.qualReview.title"),
        message: t("assessor.qualReview.mismatchMsg"),
      });
      navigate("/assessor/candidates");
    } catch (err) {
      handleError(err);
    }
  };

  const handleRequestMoreInfo = async (e: FormEvent) => {
    e.preventDefault();
    const cleaned = infoMessage.trim();
    if (cleaned.length < 3) {
      setInfoError(t("assessor.qualReview.infoMessageRequiredError"));
      return;
    }
    setInfoError(null);
    try {
      await infoMut.mutateAsync({
        assignmentId: d.assignment.id,
        message: cleaned,
        version: d.assignment.version,
      });
      pushToast({
        variant: "success",
        title: t("assessor.qualReview.title"),
        message: t("assessor.qualReview.infoSentMsg"),
      });
      setInfoMessage("");
    } catch (err) {
      handleError(err);
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <Link
              to={`/assessor/candidates/${d.assignment.id}`}
              className="text-xs font-semibold text-brand-700 hover:underline"
            >
              ← {t("assessor.qualReview.backToDetail")}
            </Link>
            <h1 className="mt-2 text-2xl font-bold text-slate-900">
              {t("assessor.qualReview.title")} — {d.profile.worker_name}
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {d.assignment.qualification_code} (v{d.assignment.qualification_version}) —{" "}
              {d.assignment.qualification_title}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <StatusChip label={d.assignment.status} tone="info" />
            {d.qualification_choice && (
              <StatusChip label={d.qualification_choice.status} tone="warning" />
            )}
          </div>
        </div>
      </section>

      {/* Pinned Qualification Version, QP, NOS & Criteria (Assessor-level read) */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-lg font-bold text-slate-900">
          {t("assessor.qualReview.pinnedVersionTitle", {
            version: d.assignment.qualification_version,
          })}
        </h2>
        {qualQuery.isLoading ? (
          <p className="mt-3 text-sm text-slate-600">{t("common.loading")}</p>
        ) : !pinnedVersion ? (
          <p className="mt-3 text-sm text-slate-600">
            {t("assessor.qualReview.versionDetailsUnavailable")}
          </p>
        ) : (
          <div className="mt-4 space-y-4">
            {pinnedVersion.packs.length > 0 && (
              <div>
                <p className="text-xs font-bold uppercase text-slate-500">
                  {t("worker.qualifications.qpTitle")}
                </p>
                <ul className="mt-1 space-y-1 text-sm text-slate-800">
                  {pinnedVersion.packs.map((pack) => (
                    <li key={pack.id}>
                      <span className="font-mono font-bold">{pack.qp_code}</span> — {pack.title}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div className="space-y-3">
              {pinnedVersion.nos_items.map((nos) => (
                <div
                  key={nos.id}
                  className="rounded-xl border border-slate-200 bg-slate-50 p-4"
                >
                  <p className="text-sm font-bold text-slate-900">
                    {nos.nos_code}: {nos.title}
                  </p>
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-700">
                    {nos.criteria.map((c) => (
                      <li key={c.id}>
                        <span className="font-mono font-semibold">{c.criterion_code}:</span>{" "}
                        {c.description} ({c.scoring_type}, max {c.max_score})
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </div>
        )}
      </section>

      {/* Review Decision Actions */}
      <div className="grid gap-6 lg:grid-cols-3">
        {/* 1. Confirm */}
        <form
          onSubmit={(e) => void handleConfirm(e)}
          className="flex flex-col justify-between rounded-2xl border border-emerald-200 bg-white p-5 shadow-sm"
        >
          <div>
            <h3 className="flex items-center gap-2 text-base font-bold text-emerald-950">
              <CheckCircle2 className="h-5 w-5 text-emerald-600" aria-hidden="true" />
              <span>{t("assessor.qualReview.confirmTitle")}</span>
            </h3>
            <p className="mt-1 text-xs text-slate-600">{t("assessor.qualReview.confirmDesc")}</p>
            <label className="mt-3 block">
              <span className="mb-1 block text-xs font-semibold text-slate-700">
                {t("assessor.qualReview.optionalNoteLabel")}
              </span>
              <textarea
                rows={3}
                value={confirmNote}
                onChange={(e) => setConfirmNote(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />
            </label>
          </div>
          <Button
            type="submit"
            variant="primary"
            disabled={confirmMut.isPending}
            className="mt-4 w-full"
          >
            {t("assessor.qualReview.confirmBtn")}
          </Button>
        </form>

        {/* 2. Flag Mismatch */}
        <form
          onSubmit={(e) => void handleFlagMismatch(e)}
          noValidate
          className="flex flex-col justify-between rounded-2xl border border-rose-200 bg-white p-5 shadow-sm"
        >
          <div>
            <h3 className="flex items-center gap-2 text-base font-bold text-rose-950">
              <AlertTriangle className="h-5 w-5 text-rose-600" aria-hidden="true" />
              <span>{t("assessor.qualReview.mismatchTitle")}</span>
            </h3>
            <p className="mt-1 text-xs text-slate-600">{t("assessor.qualReview.mismatchDesc")}</p>
            <label htmlFor="mismatch-reason" className="mt-3 block">
              <span className="mb-1 block text-xs font-semibold text-slate-700">
                {t("assessor.qualReview.reasonLabel")}
              </span>
              <textarea
                id="mismatch-reason"
                rows={3}
                value={mismatchReason}
                onChange={(e) => {
                  setMismatchReason(e.target.value);
                  if (mismatchError) setMismatchError(null);
                }}
                placeholder={t("assessor.qualReview.reasonPlaceholder")}
                className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />
            </label>
            {mismatchError && (
              <p role="alert" className="mt-1.5 text-xs font-semibold text-rose-700">
                {mismatchError}
              </p>
            )}
          </div>
          <Button
            type="submit"
            variant="secondary"
            disabled={mismatchMut.isPending}
            className="mt-4 w-full border-rose-300 text-rose-800 hover:bg-rose-50"
          >
            {t("assessor.qualReview.mismatchBtn")}
          </Button>
        </form>

        {/* 3. Request More Info */}
        <form
          onSubmit={(e) => void handleRequestMoreInfo(e)}
          noValidate
          className="flex flex-col justify-between rounded-2xl border border-blue-200 bg-white p-5 shadow-sm"
        >
          <div>
            <h3 className="flex items-center gap-2 text-base font-bold text-blue-950">
              <HelpCircle className="h-5 w-5 text-blue-600" aria-hidden="true" />
              <span>{t("assessor.qualReview.infoTitle")}</span>
            </h3>
            <p className="mt-1 text-xs text-slate-600">{t("assessor.qualReview.infoDesc")}</p>
            <label htmlFor="more-info-message" className="mt-3 block">
              <span className="mb-1 block text-xs font-semibold text-slate-700">
                {t("assessor.qualReview.infoMessageLabel")}
              </span>
              <textarea
                id="more-info-message"
                rows={3}
                value={infoMessage}
                onChange={(e) => {
                  setInfoMessage(e.target.value);
                  if (infoError) setInfoError(null);
                }}
                placeholder={t("assessor.qualReview.infoMessagePlaceholder")}
                className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />
            </label>
            {infoError && (
              <p role="alert" className="mt-1.5 text-xs font-semibold text-rose-700">
                {infoError}
              </p>
            )}
          </div>
          <Button
            type="submit"
            variant="secondary"
            disabled={infoMut.isPending}
            className="mt-4 w-full"
          >
            {t("assessor.qualReview.infoBtn")}
          </Button>
        </form>
      </div>
    </div>
  );
}
