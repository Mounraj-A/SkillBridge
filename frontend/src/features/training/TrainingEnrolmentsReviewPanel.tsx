import {
  AlertTriangle,
  Bell,
  Check,
  CheckCircle2,
  ExternalLink,
  FileText,
  ShieldAlert,
  X,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  type EnrolmentStatus,
  useConfirmCompletionMutation,
  useConfirmEnrolmentMutation,
  useDeclineEnrolmentMutation,
  useGetProofSignedUrlMutation,
  useReassessmentHintsQuery,
  useRejectClaimMutation,
  useReviewerEnrolmentsQuery,
  useReviewProofMutation,
} from "./api";
import { ENROLMENT_STATUS_META, proofReviewTone, proofScanTone } from "./enrolmentStatus";

const STATUS_OPTIONS: Array<{ value: string; labelKey: string }> = [
  { value: "", labelKey: "trainingEnrolment.reviewer.allStatuses" },
  { value: "REQUESTED", labelKey: "trainingEnrolment.statuses.REQUESTED" },
  { value: "ENROLLED", labelKey: "trainingEnrolment.statuses.ENROLLED" },
  { value: "IN_PROGRESS", labelKey: "trainingEnrolment.statuses.IN_PROGRESS" },
  { value: "COMPLETION_CLAIMED", labelKey: "trainingEnrolment.statuses.COMPLETION_CLAIMED" },
  { value: "COMPLETED", labelKey: "trainingEnrolment.statuses.COMPLETED" },
  { value: "WITHDRAWN", labelKey: "trainingEnrolment.statuses.WITHDRAWN" },
  { value: "DECLINED", labelKey: "trainingEnrolment.statuses.DECLINED" },
];

export function TrainingEnrolmentsReviewPanel() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const [statusFilter, setStatusFilter] = useState("");
  const [reasonById, setReasonById] = useState<Record<number, string>>({});
  const [overrideById, setOverrideById] = useState<Record<number, string>>({});
  const [proofCommentById, setProofCommentById] = useState<Record<number, string>>({});
  const [signedUrls, setSignedUrls] = useState<Record<number, string>>({});

  const enrolmentsQuery = useReviewerEnrolmentsQuery({
    status: statusFilter || undefined,
  });
  const hintsQuery = useReassessmentHintsQuery();

  const confirmEnrolMut = useConfirmEnrolmentMutation();
  const declineEnrolMut = useDeclineEnrolmentMutation();
  const reviewProofMut = useReviewProofMutation();
  const signedUrlMut = useGetProofSignedUrlMutation();
  const confirmCompletionMut = useConfirmCompletionMutation();
  const rejectClaimMut = useRejectClaimMutation();

  const showErr = (err: unknown) => {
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

  if (enrolmentsQuery.isLoading) return <LoadingState />;
  if (enrolmentsQuery.error) {
    const mapped = mapApiError(enrolmentsQuery.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void enrolmentsQuery.refetch()}
      />
    );
  }

  const enrolments = enrolmentsQuery.data?.items ?? [];
  const hints = hintsQuery.data ?? [];

  return (
    <div className="space-y-6">
      {hints.length > 0 && (
        <section
          aria-label={t("trainingEnrolment.reviewer.hintsHeading")}
          className="rounded-2xl border border-amber-200 bg-amber-50 p-5 shadow-sm"
        >
          <h2 className="flex items-center gap-2 text-base font-bold text-amber-950">
            <Bell className="h-5 w-5 text-amber-700" aria-hidden="true" />
            <span>
              {t("trainingEnrolment.reviewer.hintsHeading")} ({hints.length})
            </span>
          </h2>
          <p className="mt-1 text-xs text-amber-900">
            {t("trainingEnrolment.reviewer.hintsSubtext")}
          </p>
          <ul className="mt-3 space-y-2">
            {hints.map((h) => (
              <li
                key={h.id}
                className="rounded-xl border border-amber-200 bg-white px-4 py-2.5 text-sm text-slate-900"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold">{h.title}</span>
                  <span className="text-xs text-slate-500">
                    {new Date(h.created_at).toLocaleString()}
                  </span>
                </div>
                <p className="mt-1 text-xs text-slate-600">{h.body}</p>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold text-slate-900">
              {t("trainingEnrolment.reviewer.listHeading")}
            </h2>
            <p className="mt-0.5 text-xs text-slate-600">
              {t("trainingEnrolment.worker.noCompetencyChangeNotice")}
            </p>
          </div>
          <label className="text-xs font-semibold text-slate-700">
            {t("trainingEnrolment.reviewer.filterStatusLabel")}
            <select
              aria-label={t("trainingEnrolment.reviewer.filterStatusLabel")}
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="mt-1 block min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            >
              {STATUS_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {t(opt.labelKey)}
                </option>
              ))}
            </select>
          </label>
        </div>

        {enrolments.length === 0 ? (
          <EmptyState description={t("trainingEnrolment.reviewer.empty")} />
        ) : (
          <div className="space-y-4">
            {enrolments.map((enr) => {
              const meta = ENROLMENT_STATUS_META[enr.status as EnrolmentStatus];
              const reasonVal = reasonById[enr.id] ?? "";
              const overrideVal = overrideById[enr.id] ?? "";

              return (
                <article
                  key={enr.id}
                  className="space-y-3 rounded-xl border border-slate-200 bg-slate-50/70 p-5"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <p className="text-xs font-semibold uppercase text-brand-700">
                        {enr.module_code} · Rev {enr.module_revision} · {enr.provider_name}
                      </p>
                      <h3 className="text-base font-bold text-slate-900">
                        {enr.module_title}
                      </h3>
                      <p className="text-xs text-slate-600">
                        {enr.worker_name} (#{enr.worker_id}) · Assignment #{enr.assignment_id}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusChip label={t(meta.labelKey)} tone={meta.tone} />
                      {enr.confirmed_without_proof && (
                        <StatusChip
                          label={t("trainingEnrolment.reviewer.confirmedWithoutProofChip")}
                          tone="warning"
                        />
                      )}
                      {enr.prerequisite_overridden && (
                        <StatusChip
                          label={t("trainingEnrolment.reviewer.prereqOverriddenChip")}
                          tone="info"
                        />
                      )}
                    </div>
                  </div>

                  {enr.reported_progress_percent !== null && (
                    <p className="text-xs text-slate-700">
                      <strong>{t("trainingEnrolment.reviewer.selfReportedProgress")}:</strong>{" "}
                      {enr.reported_progress_percent}%
                    </p>
                  )}
                  {enr.provider_reference_text && (
                    <p className="text-xs text-slate-700">
                      <strong>{t("trainingEnrolment.worker.providerRefLabel")}:</strong>{" "}
                      {enr.provider_reference_text}
                    </p>
                  )}
                  {enr.note && (
                    <p className="text-xs text-slate-700">
                      <strong>{t("trainingEnrolment.worker.noteLabel")}:</strong> {enr.note}
                    </p>
                  )}

                  {enr.status === "REQUESTED" && enr.unmet_prerequisite_codes.length > 0 && (
                    <div className="space-y-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
                      <div className="flex items-center gap-1.5 font-semibold">
                        <AlertTriangle className="h-4 w-4 text-amber-700" aria-hidden="true" />
                        <span>
                          {t("trainingEnrolment.reviewer.unmetPrereqWarning", {
                            items: enr.unmet_prerequisite_titles.join(", "),
                          })}
                        </span>
                      </div>
                      <input
                        type="text"
                        value={overrideVal}
                        onChange={(e) =>
                          setOverrideById((prev) => ({ ...prev, [enr.id]: e.target.value }))
                        }
                        placeholder={t("trainingEnrolment.reviewer.overrideReasonPlaceholder")}
                        className="w-full rounded-lg border border-amber-300 bg-white px-3 py-2 text-xs text-slate-900"
                      />
                    </div>
                  )}

                  {enr.status === "REQUESTED" && (
                    <div className="space-y-2 rounded-xl border border-slate-200 bg-white p-3">
                      <input
                        type="text"
                        value={reasonVal}
                        onChange={(e) =>
                          setReasonById((prev) => ({ ...prev, [enr.id]: e.target.value }))
                        }
                        placeholder={t("trainingEnrolment.reviewer.declineReasonPlaceholder")}
                        className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
                      />
                      <div className="flex flex-wrap gap-2">
                        <Button
                          className="min-h-[40px] px-3 py-1.5 text-xs"
                          disabled={confirmEnrolMut.isPending}
                          onClick={async () => {
                            try {
                              await confirmEnrolMut.mutateAsync({
                                enrolmentId: enr.id,
                                version: enr.version,
                                override_prerequisite_reason: overrideVal.trim() || undefined,
                              });
                              pushToast({
                                variant: "success",
                                title: t("trainingEnrolment.reviewer.title"),
                                message: t("trainingEnrolment.reviewer.confirmedEnrolMsg"),
                              });
                            } catch (err) {
                              showErr(err);
                            }
                          }}
                        >
                          <Check className="mr-1 h-4 w-4" aria-hidden="true" />
                          <span>{t("trainingEnrolment.reviewer.confirmEnrolBtn")}</span>
                        </Button>
                        <Button
                          className="min-h-[40px] px-3 py-1.5 text-xs"
                          variant="danger"
                          disabled={declineEnrolMut.isPending}
                          onClick={async () => {
                            if (reasonVal.trim().length < 3) {
                              pushToast({
                                variant: "error",
                                title: t("common.errorTitle"),
                                message: t("trainingEnrolment.reviewer.reasonRequiredErr"),
                              });
                              return;
                            }
                            try {
                              await declineEnrolMut.mutateAsync({
                                enrolmentId: enr.id,
                                version: enr.version,
                                reason: reasonVal.trim(),
                              });
                              pushToast({
                                variant: "success",
                                title: t("trainingEnrolment.reviewer.title"),
                                message: t("trainingEnrolment.reviewer.declinedEnrolMsg"),
                              });
                            } catch (err) {
                              showErr(err);
                            }
                          }}
                        >
                          <X className="mr-1 h-4 w-4" aria-hidden="true" />
                          <span>{t("trainingEnrolment.reviewer.declineEnrolBtn")}</span>
                        </Button>
                      </div>
                    </div>
                  )}

                  {enr.proofs.length > 0 && (
                    <div className="space-y-2 rounded-xl border border-slate-200 bg-white p-4">
                      <h4 className="flex items-center gap-1.5 text-xs font-bold uppercase text-slate-600">
                        <FileText className="h-4 w-4" aria-hidden="true" />
                        <span>
                          {t("trainingEnrolment.worker.proofsHeading")} ({enr.proofs.length}/5)
                        </span>
                      </h4>
                      <div className="space-y-3">
                        {enr.proofs.map((proof) => {
                          const pComment = proofCommentById[proof.id] ?? "";
                          const signedUrl = signedUrls[proof.id];
                          return (
                            <div
                              key={proof.id}
                              className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div>
                                  <p className="font-semibold text-slate-900">
                                    {proof.original_filename}
                                  </p>
                                  <p className="text-slate-500">
                                    {proof.mime} · {Math.max(1, Math.round(proof.size_bytes / 1024))}{" "}
                                    KB
                                  </p>
                                </div>
                                <div className="flex flex-wrap gap-1.5">
                                  <StatusChip
                                    label={proof.scan_status}
                                    tone={proofScanTone(proof.scan_status)}
                                  />
                                  <StatusChip
                                    label={proof.review_status}
                                    tone={proofReviewTone(proof.review_status)}
                                  />
                                </div>
                              </div>

                              <div className="flex flex-wrap items-center gap-2">
                                <Button
                                  className="min-h-[38px] px-3 py-1.5 text-xs"
                                  variant="secondary"
                                  onClick={async () => {
                                    try {
                                      const res = await signedUrlMut.mutateAsync({
                                        enrolmentId: enr.id,
                                        proofId: proof.id,
                                      });
                                      setSignedUrls((prev) => ({
                                        ...prev,
                                        [proof.id]: res.url,
                                      }));
                                    } catch (err) {
                                      showErr(err);
                                    }
                                  }}
                                >
                                  <ExternalLink className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                                  <span>{t("trainingEnrolment.reviewer.viewProofBtn")}</span>
                                </Button>
                                {signedUrl && (
                                  <a
                                    href={signedUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="font-semibold text-brand-700 hover:underline"
                                  >
                                    {t("trainingEnrolment.reviewer.openSignedLink")}
                                  </a>
                                )}
                              </div>

                              {proof.review_status === "PENDING" && (
                                <div className="space-y-2 border-t border-slate-200 pt-2">
                                  <input
                                    type="text"
                                    value={pComment}
                                    onChange={(e) =>
                                      setProofCommentById((prev) => ({
                                        ...prev,
                                        [proof.id]: e.target.value,
                                      }))
                                    }
                                    placeholder={t(
                                      "trainingEnrolment.reviewer.proofCommentPlaceholder",
                                    )}
                                    className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
                                  />
                                  <div className="flex flex-wrap gap-2">
                                    <Button
                                      className="min-h-[38px] px-3 py-1.5 text-xs"
                                      onClick={async () => {
                                        try {
                                          await reviewProofMut.mutateAsync({
                                            enrolmentId: enr.id,
                                            proofId: proof.id,
                                            decision: "ACCEPTED",
                                            comment: pComment.trim() || undefined,
                                          });
                                          pushToast({
                                            variant: "success",
                                            title: t("trainingEnrolment.reviewer.title"),
                                            message: t(
                                              "trainingEnrolment.reviewer.proofAcceptedMsg",
                                            ),
                                          });
                                        } catch (err) {
                                          showErr(err);
                                        }
                                      }}
                                    >
                                      {t("trainingEnrolment.reviewer.acceptProofBtn")}
                                    </Button>
                                    <Button
                                      className="min-h-[38px] px-3 py-1.5 text-xs"
                                      variant="danger"
                                      onClick={async () => {
                                        if (pComment.trim().length < 3) {
                                          pushToast({
                                            variant: "error",
                                            title: t("common.errorTitle"),
                                            message: t(
                                              "trainingEnrolment.reviewer.proofRejectCommentErr",
                                            ),
                                          });
                                          return;
                                        }
                                        try {
                                          await reviewProofMut.mutateAsync({
                                            enrolmentId: enr.id,
                                            proofId: proof.id,
                                            decision: "REJECTED",
                                            comment: pComment.trim(),
                                          });
                                          pushToast({
                                            variant: "success",
                                            title: t("trainingEnrolment.reviewer.title"),
                                            message: t(
                                              "trainingEnrolment.reviewer.proofRejectedMsg",
                                            ),
                                          });
                                        } catch (err) {
                                          showErr(err);
                                        }
                                      }}
                                    >
                                      {t("trainingEnrolment.reviewer.rejectProofBtn")}
                                    </Button>
                                  </div>
                                </div>
                              )}
                              {proof.review_comment && (
                                <p className="text-slate-700">{proof.review_comment}</p>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}

                  {enr.status === "COMPLETION_CLAIMED" && (
                    <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
                      {!enr.can_confirm_with_proof && (
                        <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-950">
                          <ShieldAlert
                            className="mt-0.5 h-4 w-4 shrink-0 text-amber-700"
                            aria-hidden="true"
                          />
                          <span>{t("trainingEnrolment.reviewer.noAcceptedProofNotice")}</span>
                        </div>
                      )}
                      <input
                        type="text"
                        value={reasonVal}
                        onChange={(e) =>
                          setReasonById((prev) => ({ ...prev, [enr.id]: e.target.value }))
                        }
                        placeholder={t("trainingEnrolment.reviewer.completionDecisionPlaceholder")}
                        className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
                      />
                      <div className="flex flex-wrap gap-2">
                        <Button
                          className="min-h-[40px] px-3 py-1.5 text-xs"
                          disabled={confirmCompletionMut.isPending}
                          onClick={async () => {
                            if (!enr.can_confirm_with_proof && reasonVal.trim().length < 3) {
                              pushToast({
                                variant: "error",
                                title: t("common.errorTitle"),
                                message: t("trainingEnrolment.reviewer.confirmReasonRequiredErr"),
                              });
                              return;
                            }
                            try {
                              await confirmCompletionMut.mutateAsync({
                                enrolmentId: enr.id,
                                version: enr.version,
                                reason: reasonVal.trim() || undefined,
                              });
                              pushToast({
                                variant: "success",
                                title: t("trainingEnrolment.reviewer.title"),
                                message: t("trainingEnrolment.reviewer.confirmedCompletionMsg"),
                              });
                            } catch (err) {
                              showErr(err);
                            }
                          }}
                        >
                          <CheckCircle2 className="mr-1 h-4 w-4" aria-hidden="true" />
                          <span>{t("trainingEnrolment.reviewer.confirmCompletionBtn")}</span>
                        </Button>
                        <Button
                          className="min-h-[40px] px-3 py-1.5 text-xs"
                          variant="danger"
                          disabled={rejectClaimMut.isPending}
                          onClick={async () => {
                            if (reasonVal.trim().length < 3) {
                              pushToast({
                                variant: "error",
                                title: t("common.errorTitle"),
                                message: t("trainingEnrolment.reviewer.reasonRequiredErr"),
                              });
                              return;
                            }
                            try {
                              await rejectClaimMut.mutateAsync({
                                enrolmentId: enr.id,
                                version: enr.version,
                                reason: reasonVal.trim(),
                              });
                              pushToast({
                                variant: "success",
                                title: t("trainingEnrolment.reviewer.title"),
                                message: t("trainingEnrolment.reviewer.rejectedClaimMsg"),
                              });
                            } catch (err) {
                              showErr(err);
                            }
                          }}
                        >
                          <X className="mr-1 h-4 w-4" aria-hidden="true" />
                          <span>{t("trainingEnrolment.reviewer.rejectClaimBtn")}</span>
                        </Button>
                      </div>
                    </div>
                  )}

                  {enr.events.length > 0 && (
                    <div className="border-t border-slate-200 pt-2">
                      <p className="text-xs font-semibold text-slate-600">
                        {t("trainingEnrolment.worker.historyHeading")}
                      </p>
                      <ul className="mt-1 space-y-1 text-xs text-slate-600">
                        {enr.events.map((ev) => (
                          <li key={ev.id}>
                            <span className="font-semibold text-slate-800">{ev.to_status}</span> ·{" "}
                            {ev.role} · {new Date(ev.at).toLocaleString()}
                            {ev.reason ? ` — ${ev.reason}` : ""}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
