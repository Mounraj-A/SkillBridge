import {
  CheckCircle2,
  Download,
  Eye,
  FileText,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  fetchReportDownloadUrl,
  type ReportDecisionValue,
  useRecordDecisionMutation,
  useReportDetailQuery,
} from "./api";

export function ReviewerDecisionPage() {
  const { reportId } = useParams<{ reportId: string }>();
  const idNum = Number(reportId ?? "0");
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const query = useReportDetailQuery(idNum);
  const decideMut = useRecordDecisionMutation(idNum);

  const [decision, setDecision] = useState<ReportDecisionValue>("APPROVED");
  const [comment, setComment] = useState("");
  const [commentForWorker, setCommentForWorker] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [downloading, setDownloading] = useState(false);

  if (query.isLoading) return <LoadingState />;
  if (query.error || !query.data) {
    const mapped = mapApiError(query.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void query.refetch()}
      />
    );
  }

  const rep = query.data;
  const snap = rep.reviewer_snapshot;
  const needsComment =
    decision === "REJECTED" || decision === "REASSESSMENT_REQUIRED";

  const handleOpenConfirm = (e: FormEvent) => {
    e.preventDefault();
    setValidationError(null);
    if (needsComment && !comment.trim()) {
      setValidationError(t("reports.reviewer.commentRequiredErr"));
      return;
    }
    if (commentForWorker.length > 500) {
      setValidationError(t("reports.reviewer.workerCommentCapErr"));
      return;
    }
    setConfirmOpen(true);
  };

  const handleConfirmDecision = async () => {
    try {
      await decideMut.mutateAsync({
        decision,
        comment: comment.trim() || undefined,
        comment_for_worker: commentForWorker.trim() || undefined,
        expected_version: rep.version,
      });
      setConfirmOpen(false);
      pushToast({
        variant: "success",
        title: t("reports.reviewer.decisionRecordedTitle"),
        message: t("reports.reviewer.decisionRecordedMsg"),
      });
    } catch (err) {
      setConfirmOpen(false);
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

  const handleDownloadPdf = async () => {
    setDownloading(true);
    try {
      const res = await fetchReportDownloadUrl(rep.id, "REVIEWER");
      window.open(res.url, "_blank", "noopener,noreferrer");
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    } finally {
      setDownloading(false);
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <Link to="/reviewer" className="text-xs font-semibold text-brand-700 hover:underline">
              ← {t("reports.reviewer.backToQueue")}
            </Link>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
                <FileText className="h-6 w-6 text-brand-600" aria-hidden="true" />
                <span>
                  {snap.worker_display_name} — {snap.qualification.title}
                </span>
              </h1>
              <StatusChip label={rep.status} tone={rep.status === "FINAL" ? "success" : "info"} />
              <StatusChip label={`v${rep.version}`} tone="neutral" />
              {snap.qualification.is_illustrative && (
                <StatusChip label={t("worker.qualifications.illustrativeBadge")} tone="warning" />
              )}
            </div>
            <p className="mt-1 text-xs text-slate-600">
              {snap.qualification.code} (v{snap.qualification.version}) •{" "}
              {t("reports.reviewer.assessorNameLabel")}: {snap.assessment.assessor_display_name} •{" "}
              {t("reports.reviewer.modeLabel")}: {snap.assessment.mode}
            </p>
          </div>

          {rep.pdf_status === "READY" && (
            <Button
              type="button"
              variant="secondary"
              disabled={downloading}
              onClick={() => void handleDownloadPdf()}
            >
              <Download className="h-4 w-4" aria-hidden="true" />
              <span>{t("reports.assessor.downloadPdfBtn")}</span>
            </Button>
          )}
        </div>

        {/* Disclaimer + COI Notice */}
        <div className="mt-4 space-y-2 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-950">
          <div className="flex items-start gap-2 font-bold">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <span>{t("reports.disclaimer")}</span>
          </div>
          <p>{t("reports.aiNotice")}</p>
          <p className="border-t border-amber-200 pt-2 font-medium">
            {t("reports.reviewer.coiNotice")}
          </p>
        </div>

        <dl className="mt-4 grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs sm:grid-cols-3">
          <div>
            <dt className="font-semibold uppercase text-slate-500">
              {t("reports.common.contentHash")}
            </dt>
            <dd className="mt-1 break-all font-mono text-[11px]">{rep.content_hash}</dd>
          </div>
          <div>
            <dt className="font-semibold uppercase text-slate-500">
              {t("reports.common.pdfSha256")}
            </dt>
            <dd className="mt-1 break-all font-mono text-[11px]">
              {rep.pdf_sha256 ?? t("reports.common.pending")}
            </dd>
          </div>
          <div>
            <dt className="font-semibold uppercase text-slate-500">
              {t("reports.reviewer.gapAckLabel")}
            </dt>
            <dd className="mt-1 font-medium text-slate-900">
              {snap.gap_summary.acknowledge_pending
                ? t("reports.reviewer.gapAckYes")
                : t("reports.reviewer.gapAckNone")}{" "}
              {snap.gap_summary.approval_comment ? `— ${snap.gap_summary.approval_comment}` : ""}
            </dd>
          </div>
        </dl>
      </section>

      {/* Criterion Breakdown */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-lg font-bold text-slate-900">
          {t("reports.reviewer.criteriaSectionTitle")}
        </h2>
        <div className="mt-4 overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
            <thead className="bg-slate-50 font-bold uppercase text-slate-700">
              <tr>
                <th className="px-3 py-2">{t("reports.reviewer.colCriterion")}</th>
                <th className="px-3 py-2">{t("reports.reviewer.colRecordedValue")}</th>
                <th className="px-3 py-2">{t("reports.reviewer.colRuleStatus")}</th>
                <th className="px-3 py-2">{t("reports.reviewer.colEvidenceRefs")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {snap.criteria.map((c) => (
                <tr key={c.criterion_id}>
                  <td className="px-3 py-3 align-top">
                    <div className="font-mono font-bold text-slate-800">{c.criterion_code}</div>
                    <div className="mt-0.5 text-slate-700">{c.criterion_description}</div>
                    <div className="mt-1 flex flex-wrap gap-1">
                      {c.mandatory && (
                        <StatusChip label={t("reports.common.requiredItem")} tone="warning" />
                      )}
                      {c.safety_critical && (
                        <StatusChip label={t("reports.common.safetyCritical")} tone="danger" />
                      )}
                    </div>
                  </td>
                  <td className="px-3 py-3 align-top text-slate-800">
                    <div>
                      {c.recorded_score ?? c.recorded_outcome ?? "—"}
                    </div>
                    {c.rubric_level_label && (
                      <div className="text-[11px] text-slate-500">{c.rubric_level_label}</div>
                    )}
                  </td>
                  <td className="px-3 py-3 align-top">
                    <StatusChip label={c.competency_status} tone="info" />
                    {c.reason && (
                      <p className="mt-1 max-w-xs text-slate-600">{c.reason}</p>
                    )}
                    {c.data_quality_warning && (
                      <p className="mt-1 font-medium text-amber-800">{c.data_quality_warning}</p>
                    )}
                  </td>
                  <td className="px-3 py-3 align-top">
                    {c.verified_evidence_refs.length === 0 ? (
                      <span className="text-slate-400">—</span>
                    ) : (
                      <ul className="space-y-1">
                        {c.verified_evidence_refs.map((ev) => (
                          <li key={ev.evidence_id} className="font-mono text-[11px] text-slate-700">
                            #{ev.evidence_id} ({ev.evidence_type}, {ev.verification_status})
                          </li>
                        ))}
                      </ul>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Observations & Approved Training */}
      <div className="grid gap-6 lg:grid-cols-2">
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h2 className="text-lg font-bold text-slate-900">
            {t("reports.reviewer.observationsTitle")}
          </h2>
          {snap.observations.length === 0 ? (
            <p className="mt-2 text-sm text-slate-500">{t("reports.reviewer.noObservations")}</p>
          ) : (
            <ul className="mt-3 space-y-2 text-sm">
              {snap.observations.map((obs) => (
                <li
                  key={obs.observation_id}
                  className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-slate-800"
                >
                  <p>{obs.text}</p>
                  <p className="mt-1 text-[11px] text-slate-500">
                    {new Date(obs.created_at).toLocaleString()}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h2 className="text-lg font-bold text-slate-900">
            {t("reports.reviewer.trainingTitle")}
          </h2>
          {snap.training_recommendations.length === 0 ? (
            <p className="mt-2 text-sm text-slate-500">{t("reports.reviewer.noTraining")}</p>
          ) : (
            <ul className="mt-3 space-y-2 text-sm">
              {snap.training_recommendations.map((tr) => (
                <li
                  key={tr.module_code}
                  className="rounded-xl border border-slate-200 bg-slate-50 p-3"
                >
                  <p className="font-bold text-slate-900">
                    {tr.module_code}: {tr.module_title}
                  </p>
                  {tr.decision_reason && (
                    <p className="mt-1 text-xs text-slate-700">{tr.decision_reason}</p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {/* Decision Section */}
      {rep.decision ? (
        <section className="rounded-2xl border border-emerald-200 bg-emerald-50 p-6 shadow-sm">
          <h2 className="flex items-center gap-2 text-lg font-bold text-emerald-950">
            <CheckCircle2 className="h-5 w-5 text-emerald-700" aria-hidden="true" />
            <span>
              {t("reports.reviewer.decidedLabel")}: {rep.decision.decision}
            </span>
          </h2>
          <p className="mt-1 text-xs text-emerald-900">
            {new Date(rep.decision.decided_at).toLocaleString()} ({rep.decision.decider_role})
          </p>
          {rep.decision.comment && (
            <div className="mt-3 rounded-xl border border-emerald-200 bg-white p-4 text-sm text-slate-900">
              <p className="text-xs font-bold uppercase text-slate-500">
                {t("reports.reviewer.internalCommentLabel")}
              </p>
              <p className="mt-1 whitespace-pre-wrap">{rep.decision.comment}</p>
            </div>
          )}
          {rep.decision.comment_for_worker && (
            <div className="mt-3 rounded-xl border border-emerald-200 bg-white p-4 text-sm text-slate-900">
              <p className="text-xs font-bold uppercase text-slate-500">
                {t("reports.reviewer.workerCommentLabel")}
              </p>
              <p className="mt-1 whitespace-pre-wrap">{rep.decision.comment_for_worker}</p>
            </div>
          )}
        </section>
      ) : (
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h2 className="flex items-center gap-2 text-lg font-bold text-slate-900">
            <ShieldCheck className="h-5 w-5 text-brand-600" aria-hidden="true" />
            <span>{t("reports.reviewer.recordDecisionHeading")}</span>
          </h2>

          <form onSubmit={handleOpenConfirm} className="mt-4 space-y-4">
            <fieldset>
              <legend className="text-sm font-semibold text-slate-800">
                {t("reports.reviewer.decisionSelectLabel")}
              </legend>
              <div className="mt-2 grid gap-2 sm:grid-cols-3">
                {(["APPROVED", "REJECTED", "REASSESSMENT_REQUIRED"] as ReportDecisionValue[]).map(
                  (opt) => (
                    <label
                      key={opt}
                      className={`flex min-h-[44px] cursor-pointer items-center gap-2 rounded-xl border px-4 py-2 text-sm font-semibold ${
                        decision === opt
                          ? "border-brand-600 bg-brand-50 text-brand-900"
                          : "border-slate-300 bg-white text-slate-800"
                      }`}
                    >
                      <input
                        type="radio"
                        name="decision"
                        value={opt}
                        checked={decision === opt}
                        onChange={() => {
                          setDecision(opt);
                          setValidationError(null);
                        }}
                      />
                      <span>{t(`reports.reviewer.decisionOpt.${opt}`)}</span>
                    </label>
                  ),
                )}
              </div>
            </fieldset>

            <div>
              <label
                htmlFor="internal-comment"
                className="block text-sm font-semibold text-slate-800"
              >
                {t("reports.reviewer.internalCommentLabel")}{" "}
                {needsComment && <span className="text-rose-600">*</span>}
              </label>
              <p className="text-xs text-slate-500">
                {t("reports.reviewer.internalCommentHint")}
              </p>
              <textarea
                id="internal-comment"
                rows={3}
                maxLength={2000}
                value={comment}
                onChange={(e) => {
                  setComment(e.target.value);
                  setValidationError(null);
                }}
                placeholder={t("reports.reviewer.internalCommentPlaceholder")}
                className="mt-1.5 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />
            </div>

            <div>
              <div className="flex items-center justify-between">
                <label
                  htmlFor="worker-comment"
                  className="block text-sm font-semibold text-slate-800"
                >
                  {t("reports.reviewer.workerCommentLabel")}
                </label>
                <span className="text-xs text-slate-500">
                  {commentForWorker.length}/500
                </span>
              </div>
              <p className="text-xs text-slate-500">
                {t("reports.reviewer.workerCommentHint")}
              </p>
              <textarea
                id="worker-comment"
                rows={2}
                maxLength={500}
                value={commentForWorker}
                onChange={(e) => setCommentForWorker(e.target.value)}
                placeholder={t("reports.reviewer.workerCommentPlaceholder")}
                className="mt-1.5 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />

              {/* Live Exact Worker View Preview */}
              <div className="mt-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
                <p className="flex items-center gap-1.5 text-xs font-bold uppercase text-slate-600">
                  <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{t("reports.reviewer.workerPreviewTitle")}</span>
                </p>
                <p className="mt-1 whitespace-pre-wrap text-sm text-slate-800">
                  {commentForWorker.trim() || t("reports.reviewer.workerPreviewEmpty")}
                </p>
              </div>
            </div>

            {validationError && (
              <div
                role="alert"
                className="rounded-xl border border-rose-300 bg-rose-50 px-4 py-2 text-sm font-semibold text-rose-900"
              >
                {validationError}
              </div>
            )}

            <Button type="submit" variant="primary" disabled={decideMut.isPending}>
              {t("reports.reviewer.reviewSubmitBtn")}
            </Button>
          </form>

          {confirmOpen && (
            <div
              role="dialog"
              aria-modal="true"
              aria-labelledby="confirm-decision-title"
              className="mt-4 rounded-xl border border-brand-300 bg-brand-50 p-5"
            >
              <h3 id="confirm-decision-title" className="text-base font-bold text-slate-900">
                {t("reports.reviewer.confirmDialogTitle")}
              </h3>
              <p className="mt-1 text-sm text-slate-700">
                {t("reports.reviewer.confirmDialogBody", {
                  decision: t(`reports.reviewer.decisionOpt.${decision}`),
                })}
              </p>
              <div className="mt-4 flex flex-wrap gap-2">
                <Button
                  type="button"
                  variant="primary"
                  disabled={decideMut.isPending}
                  onClick={() => void handleConfirmDecision()}
                >
                  {t("reports.reviewer.confirmBtn")}
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setConfirmOpen(false)}
                >
                  {t("admin.qualifications.cancel")}
                </Button>
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
