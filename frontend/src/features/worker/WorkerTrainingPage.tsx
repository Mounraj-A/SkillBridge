import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileText,
  History,
  Info,
  MapPin,
  Play,
  Send,
  Upload,
  XCircle,
} from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  type EnrolmentStatus,
  useClaimCompletionMutation,
  useStartWorkerEnrolmentMutation,
  useUpdateWorkerProgressMutation,
  useUploadWorkerProofMutation,
  useWithdrawWorkerEnrolmentMutation,
  useWorkerEnrolMutation,
  useWorkerEnrolmentsQuery,
  useWorkerTrainingPlanQuery,
} from "../training/api";
import {
  ENROLMENT_STATUS_META,
  proofReviewTone,
  proofScanTone,
} from "../training/enrolmentStatus";

const ACCEPTED_PROOF_EXTENSIONS = [".pdf", ".jpg", ".jpeg", ".png", ".docx"];
const MAX_PROOF_BYTES = 20 * 1024 * 1024;
const ACTIVE_ENROLMENT_STATUSES = new Set<EnrolmentStatus>([
  "REQUESTED",
  "ENROLLED",
  "IN_PROGRESS",
  "COMPLETION_CLAIMED",
]);

export function WorkerTrainingPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const planQuery = useWorkerTrainingPlanQuery();
  const enrolmentsQuery = useWorkerEnrolmentsQuery(Boolean(planQuery.data));

  const enrolMut = useWorkerEnrolMutation();
  const startMut = useStartWorkerEnrolmentMutation();
  const progressMut = useUpdateWorkerProgressMutation();
  const withdrawMut = useWithdrawWorkerEnrolmentMutation();
  const uploadProofMut = useUploadWorkerProofMutation();
  const claimMut = useClaimCompletionMutation();

  const [progressDraft, setProgressDraft] = useState<Record<number, number>>({});
  const [noteDraft, setNoteDraft] = useState<Record<number, string>>({});
  const [refDraft, setRefDraft] = useState<Record<number, string>>({});
  const [confirmClaimId, setConfirmClaimId] = useState<number | null>(null);
  const [confirmWithdrawId, setConfirmWithdrawId] = useState<number | null>(null);
  const [withdrawReason, setWithdrawReason] = useState<Record<number, string>>({});
  const [proofErrById, setProofErrById] = useState<Record<number, string>>({});

  const activeEnrolByRecId = useMemo(() => {
    const map = new Map<number, EnrolmentStatus>();
    for (const enr of enrolmentsQuery.data ?? []) {
      if (ACTIVE_ENROLMENT_STATUSES.has(enr.status)) {
        map.set(enr.plan_recommendation_id, enr.status);
      }
    }
    return map;
  }, [enrolmentsQuery.data]);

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

  if (planQuery.isLoading) return <LoadingState />;
  if (planQuery.error) {
    const mapped = mapApiError(planQuery.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void planQuery.refetch()}
      />
    );
  }

  const plan = planQuery.data;
  const enrolments = enrolmentsQuery.data ?? [];

  const handleProofFileChange = async (enrolmentId: number, file: File | null) => {
    if (!file) return;
    setProofErrById((prev) => ({ ...prev, [enrolmentId]: "" }));

    if (file.size === 0) {
      setProofErrById((prev) => ({
        ...prev,
        [enrolmentId]: t("trainingEnrolment.worker.proofEmptyErr"),
      }));
      return;
    }
    if (file.size > MAX_PROOF_BYTES) {
      setProofErrById((prev) => ({
        ...prev,
        [enrolmentId]: t("trainingEnrolment.worker.proofSizeErr"),
      }));
      return;
    }
    const lowerName = file.name.toLowerCase();
    if (!ACCEPTED_PROOF_EXTENSIONS.some((ext) => lowerName.endsWith(ext))) {
      setProofErrById((prev) => ({
        ...prev,
        [enrolmentId]: t("trainingEnrolment.worker.proofTypeErr"),
      }));
      return;
    }

    try {
      await uploadProofMut.mutateAsync({ enrolmentId, file });
      pushToast({
        variant: "success",
        title: t("worker.training.title"),
        message: t("trainingEnrolment.worker.proofUploadedMsg"),
      });
    } catch (err) {
      showErr(err);
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <BookOpen className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("worker.training.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("worker.training.subtitle")}</p>

        <div className="mt-4 flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-semibold text-amber-950">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
          <span>{t("trainingEnrolment.worker.noCompetencyChangeNotice")}</span>
        </div>
      </section>

      {!plan ? (
        <EmptyState description={t("worker.training.waitingMessage")} />
      ) : (
        <>
          <section className="space-y-5 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div>
                <h2 className="text-xl font-bold text-slate-900">{plan.qualification_title}</h2>
                <p className="mt-1 text-xs text-slate-500">
                  {t("worker.training.approvedOn", {
                    date: new Date(plan.approved_at).toLocaleDateString(),
                  })}
                </p>
                <p className="mt-2 text-sm font-medium text-slate-800">{plan.message}</p>
              </div>
              <div className="flex flex-wrap gap-2">
                {plan.modules.length > 0 && (
                  <StatusChip
                    label={t("worker.training.totalHoursChip", {
                      hours: plan.total_recommended_hours,
                    })}
                    tone="info"
                  />
                )}
                {plan.training_saved_hours !== null && (
                  <StatusChip
                    label={t("worker.training.savedHoursEstimateChip", {
                      hours: plan.training_saved_hours,
                    })}
                    tone="success"
                  />
                )}
              </div>
            </div>

            <div className="flex items-center gap-2 rounded-xl border border-blue-200 bg-blue-50 px-4 py-2.5 text-xs font-medium text-blue-900">
              <Info className="h-4 w-4 shrink-0 text-blue-700" aria-hidden="true" />
              <span>{t("worker.training.disclaimer", { defaultValue: plan.disclaimer })}</span>
            </div>

            {plan.modules.length === 0 ? (
              <EmptyState description={t("worker.training.noneSuggested")} />
            ) : (
              <div className="space-y-4">
                {plan.modules.map((mod, idx) => {
                  const activeStatus =
                    mod.recommendation_id !== undefined
                      ? activeEnrolByRecId.get(mod.recommendation_id)
                      : undefined;
                  const canEnrol = mod.can_enrol ?? true;
                  const blockedReason = mod.enrol_blocked_reason;
                  const prereqWarnings = mod.prerequisite_warnings ?? [];

                  return (
                    <article
                      key={`${mod.title}-${idx}`}
                      className="rounded-xl border border-slate-200 bg-slate-50/70 p-5"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <p className="text-xs font-semibold text-brand-700">{mod.headline}</p>
                          <h3 className="mt-0.5 text-lg font-bold text-slate-900">{mod.title}</h3>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          <StatusChip label={mod.mode} tone="neutral" />
                          <StatusChip
                            label={t("worker.training.durationChip", { hours: mod.duration_hours })}
                            tone="info"
                          />
                          {activeStatus && (
                            <StatusChip
                              label={t(ENROLMENT_STATUS_META[activeStatus].labelKey)}
                              tone={ENROLMENT_STATUS_META[activeStatus].tone}
                            />
                          )}
                        </div>
                      </div>

                      <p className="mt-2 text-sm text-slate-700">{mod.description}</p>
                      <p className="mt-2 text-xs font-medium text-slate-700">{mod.reason}</p>

                      {mod.addressed_skills.length > 0 && (
                        <div className="mt-3">
                          <p className="text-xs font-semibold uppercase text-slate-500">
                            {t("worker.training.skillsSupportedLabel")}
                          </p>
                          <ul className="mt-1 list-disc space-y-1 pl-5 text-xs text-slate-800">
                            {mod.addressed_skills.map((skill, sIdx) => (
                              <li key={sIdx}>{skill}</li>
                            ))}
                          </ul>
                        </div>
                      )}

                      <div className="mt-4 grid gap-2 rounded-xl border border-slate-200 bg-white p-3 text-xs text-slate-700 sm:grid-cols-2">
                        <div className="flex items-center gap-1.5">
                          <MapPin className="h-3.5 w-3.5 text-brand-600" aria-hidden="true" />
                          <span>
                            {mod.provider_name} — {mod.provider_city}
                          </span>
                        </div>
                        <div className="flex items-center gap-1.5">
                          <Clock className="h-3.5 w-3.5 text-brand-600" aria-hidden="true" />
                          <span>
                            {t("worker.training.languagesLabel")}: {mod.languages.join(", ")}
                          </span>
                        </div>
                        {(mod.prerequisites_text || mod.prerequisite_titles.length > 0) && (
                          <div className="sm:col-span-2">
                            <strong>{t("worker.training.prerequisitesLabel")}:</strong>{" "}
                            {[...mod.prerequisite_titles, mod.prerequisites_text]
                              .filter(Boolean)
                              .join(" • ")}
                          </div>
                        )}
                        {mod.availability_note && (
                          <div className="sm:col-span-2">
                            <strong>{t("worker.training.availabilityLabel")}:</strong>{" "}
                            {mod.availability_note}
                          </div>
                        )}
                        {mod.resource_url && (
                          <div className="sm:col-span-2">
                            <a
                              href={mod.resource_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 font-semibold text-brand-700 hover:underline"
                            >
                              <span>{t("worker.training.resourceLink")}</span>
                              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                            </a>
                          </div>
                        )}
                      </div>

                      {prereqWarnings.length > 0 && (
                        <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-950">
                          <strong>{t("trainingEnrolment.worker.prereqAdvisoryLabel")}:</strong>{" "}
                          {prereqWarnings.join(" • ")}
                        </div>
                      )}

                      {blockedReason && !activeStatus && (
                        <div className="mt-3 flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-900">
                          <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
                          <span>{blockedReason}</span>
                        </div>
                      )}

                      {!activeStatus && mod.recommendation_id !== undefined && (
                        <div className="mt-4">
                          <Button
                            disabled={!canEnrol || enrolMut.isPending}
                            onClick={async () => {
                              try {
                                await enrolMut.mutateAsync({
                                  recommendation_id: mod.recommendation_id,
                                });
                                pushToast({
                                  variant: "success",
                                  title: t("worker.training.title"),
                                  message: t("trainingEnrolment.worker.enrolRequestedMsg"),
                                });
                              } catch (err) {
                                showErr(err);
                              }
                            }}
                          >
                            {t("trainingEnrolment.worker.enrolBtn")}
                          </Button>
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>
            )}

            {plan.uncovered_skills.length > 0 && (
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                <h3 className="text-sm font-bold text-slate-900">
                  {t("worker.training.uncoveredHeading")}
                </h3>
                <ul className="mt-2 space-y-1.5 text-xs text-slate-700">
                  {plan.uncovered_skills.map((item, idx) => (
                    <li key={idx}>
                      <span className="font-semibold">{item.criterion_description}</span> —{" "}
                      {item.note}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </section>

          {enrolments.length > 0 && (
            <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
              <h2 className="text-xl font-bold text-slate-900">
                {t("trainingEnrolment.worker.enrolmentsHeading")}
              </h2>

              <div className="space-y-5">
                {enrolments.map((enr) => {
                  const statusMeta = ENROLMENT_STATUS_META[enr.status];
                  const sliderVal =
                    progressDraft[enr.id] ?? enr.reported_progress_percent ?? 0;
                  const noteVal = noteDraft[enr.id] ?? enr.note ?? "";
                  const refVal = refDraft[enr.id] ?? enr.provider_reference_text ?? "";
                  const proofErr = proofErrById[enr.id];

                  return (
                    <article
                      key={enr.id}
                      className="space-y-4 rounded-xl border border-slate-200 bg-slate-50/70 p-5"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div>
                          <h3 className="text-lg font-bold text-slate-900">{enr.module_title}</h3>
                          <p className="text-xs text-slate-600">
                            {enr.provider_name} — {enr.provider_city} · {enr.duration_hours} h
                          </p>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          <StatusChip label={t(statusMeta.labelKey)} tone={statusMeta.tone} />
                          {enr.status === "COMPLETED" && (
                            <StatusChip
                              label={t("trainingEnrolment.worker.confirmedBadge")}
                              tone="success"
                            />
                          )}
                        </div>
                      </div>

                      {(enr.status === "REQUESTED" || enr.status === "COMPLETION_CLAIMED") && (
                        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs font-medium text-amber-950">
                          {t("trainingEnrolment.worker.waitingReviewNotice")}
                        </div>
                      )}

                      {enr.decision_reason && (
                        <div className="rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-xs text-slate-800">
                          <strong>{t("trainingEnrolment.worker.confirmedSectionLabel")}:</strong>{" "}
                          {enr.decision_reason}
                        </div>
                      )}

                      {(enr.status === "ENROLLED" || enr.status === "IN_PROGRESS") && (
                        <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-xs font-bold uppercase text-brand-700">
                              {t("trainingEnrolment.worker.reportedByYouBadge")}
                            </span>
                            {enr.status === "ENROLLED" && (
                              <Button
                                className="min-h-[44px] px-4 py-2 text-sm"
                                disabled={startMut.isPending}
                                onClick={async () => {
                                  try {
                                    await startMut.mutateAsync({
                                      enrolmentId: enr.id,
                                      version: enr.version,
                                    });
                                    pushToast({
                                      variant: "success",
                                      title: t("worker.training.title"),
                                      message: t("trainingEnrolment.worker.startedMsg"),
                                    });
                                  } catch (err) {
                                    showErr(err);
                                  }
                                }}
                              >
                                <Play className="mr-1 h-4 w-4" aria-hidden="true" />
                                <span>{t("trainingEnrolment.worker.startTrainingBtn")}</span>
                              </Button>
                            )}
                          </div>

                          <label className="block text-sm font-semibold text-slate-800">
                            {t("trainingEnrolment.worker.progressSliderLabel", {
                              percent: sliderVal,
                            })}
                            <input
                              type="range"
                              min={0}
                              max={100}
                              value={sliderVal}
                              onChange={(e) =>
                                setProgressDraft((prev) => ({
                                  ...prev,
                                  [enr.id]: Number(e.target.value),
                                }))
                              }
                              className="mt-2 h-3 w-full cursor-pointer accent-brand-600"
                            />
                          </label>

                          <div className="grid gap-3 sm:grid-cols-2">
                            <label className="block text-xs font-semibold text-slate-700">
                              {t("trainingEnrolment.worker.noteLabel")}
                              <input
                                type="text"
                                value={noteVal}
                                onChange={(e) =>
                                  setNoteDraft((prev) => ({ ...prev, [enr.id]: e.target.value }))
                                }
                                placeholder={t("trainingEnrolment.worker.notePlaceholder")}
                                className="mt-1 min-h-[44px] w-full rounded-xl border border-slate-300 px-3 text-sm"
                              />
                            </label>
                            <label className="block text-xs font-semibold text-slate-700">
                              {t("trainingEnrolment.worker.providerRefLabel")}
                              <input
                                type="text"
                                value={refVal}
                                onChange={(e) =>
                                  setRefDraft((prev) => ({ ...prev, [enr.id]: e.target.value }))
                                }
                                placeholder={t("trainingEnrolment.worker.providerRefPlaceholder")}
                                className="mt-1 min-h-[44px] w-full rounded-xl border border-slate-300 px-3 text-sm"
                              />
                            </label>
                          </div>

                          <p className="text-xs text-slate-500">
                            {t("trainingEnrolment.worker.selfReportedDisclaimer")}
                          </p>

                          <Button
                            className="min-h-[44px] px-4 py-2 text-sm"
                            variant="secondary"
                            disabled={progressMut.isPending}
                            onClick={async () => {
                              try {
                                await progressMut.mutateAsync({
                                  enrolmentId: enr.id,
                                  version: enr.version,
                                  reported_progress_percent: sliderVal,
                                  note: noteVal.trim() || null,
                                  provider_reference_text: refVal.trim() || null,
                                });
                                pushToast({
                                  variant: "success",
                                  title: t("worker.training.title"),
                                  message: t("trainingEnrolment.worker.progressSavedMsg"),
                                });
                              } catch (err) {
                                showErr(err);
                              }
                            }}
                          >
                            {t("trainingEnrolment.worker.saveProgressBtn")}
                          </Button>
                        </div>
                      )}

                      {(enr.status === "IN_PROGRESS" || enr.status === "COMPLETION_CLAIMED") && (
                        <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <h4 className="flex items-center gap-1.5 text-sm font-bold text-slate-900">
                              <Upload className="h-4 w-4 text-brand-600" aria-hidden="true" />
                              <span>
                                {t("trainingEnrolment.worker.proofsHeading")} ({enr.proofs.length}/5)
                              </span>
                            </h4>
                          </div>
                          <p className="text-xs text-slate-600">
                            {t("trainingEnrolment.worker.proofLimitsText")}
                          </p>

                          <label className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-xl border border-slate-300 bg-slate-50 px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-100">
                            <Upload className="h-4 w-4" aria-hidden="true" />
                            <span>{t("trainingEnrolment.worker.uploadProofBtn")}</span>
                            <input
                              type="file"
                              accept=".pdf,.jpg,.jpeg,.png,.docx"
                              disabled={enr.proofs.length >= 5 || uploadProofMut.isPending}
                              onChange={(e) => {
                                const file = e.target.files?.[0] ?? null;
                                e.target.value = "";
                                void handleProofFileChange(enr.id, file);
                              }}
                              className="sr-only"
                            />
                          </label>

                          {proofErr && (
                            <p className="text-xs font-semibold text-rose-700" role="alert">
                              {proofErr}
                            </p>
                          )}

                          {enr.proofs.length > 0 && (
                            <ul className="space-y-2">
                              {enr.proofs.map((proof) => (
                                <li
                                  key={proof.id}
                                  className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs"
                                >
                                  <div className="flex flex-wrap items-center justify-between gap-2">
                                    <span className="flex items-center gap-1.5 font-semibold text-slate-900">
                                      <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                                      <span>{proof.original_filename}</span>
                                    </span>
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
                                  {proof.review_status === "REJECTED" && (
                                    <p className="mt-1.5 font-medium text-rose-700">
                                      {t("trainingEnrolment.worker.proofRejectedPrefix")}{" "}
                                      {proof.review_comment}
                                    </p>
                                  )}
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      )}

                      {ACTIVE_ENROLMENT_STATUSES.has(enr.status) && (
                        <div className="flex flex-wrap gap-3">
                          {enr.status === "IN_PROGRESS" && (
                            <Button
                              onClick={() => {
                                setConfirmClaimId(enr.id);
                                setConfirmWithdrawId(null);
                              }}
                            >
                              <CheckCircle2 className="mr-1.5 h-4 w-4" aria-hidden="true" />
                              <span>{t("trainingEnrolment.worker.claimCompletionBtn")}</span>
                            </Button>
                          )}

                          <Button
                            variant="secondary"
                            onClick={() => {
                              setConfirmWithdrawId(enr.id);
                              setConfirmClaimId(null);
                            }}
                          >
                            <XCircle className="mr-1.5 h-4 w-4" aria-hidden="true" />
                            <span>{t("trainingEnrolment.worker.withdrawBtn")}</span>
                          </Button>
                        </div>
                      )}

                      {confirmClaimId === enr.id && (
                        <div className="space-y-3 rounded-xl border border-brand-200 bg-brand-50/50 p-4 text-xs">
                          <p className="font-semibold text-slate-900">
                            {t("trainingEnrolment.worker.confirmClaimPrompt")}
                          </p>
                          <div className="flex flex-wrap gap-2">
                            <Button
                              className="min-h-[44px] px-4 py-2 text-sm"
                              disabled={claimMut.isPending}
                              onClick={async () => {
                                try {
                                  await claimMut.mutateAsync({
                                    enrolmentId: enr.id,
                                    version: enr.version,
                                    provider_reference_text: refVal.trim() || undefined,
                                    note: noteVal.trim() || undefined,
                                  });
                                  setConfirmClaimId(null);
                                  pushToast({
                                    variant: "success",
                                    title: t("worker.training.title"),
                                    message: t("trainingEnrolment.worker.claimSubmittedMsg"),
                                  });
                                } catch (err) {
                                  showErr(err);
                                }
                              }}
                            >
                              <Send className="mr-1 h-4 w-4" aria-hidden="true" />
                              <span>{t("trainingEnrolment.worker.confirmClaimSubmitBtn")}</span>
                            </Button>
                            <Button
                              className="min-h-[44px] px-4 py-2 text-sm"
                              variant="secondary"
                              onClick={() => setConfirmClaimId(null)}
                            >
                              {t("common.cancel", { defaultValue: "Cancel" })}
                            </Button>
                          </div>
                        </div>
                      )}

                      {confirmWithdrawId === enr.id && (
                        <div className="space-y-3 rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs">
                          <p className="font-semibold text-rose-950">
                            {t("trainingEnrolment.worker.confirmWithdrawPrompt")}
                          </p>
                          <input
                            type="text"
                            value={withdrawReason[enr.id] ?? ""}
                            onChange={(e) =>
                              setWithdrawReason((prev) => ({ ...prev, [enr.id]: e.target.value }))
                            }
                            placeholder={t("trainingEnrolment.worker.withdrawReasonPlaceholder")}
                            className="min-h-[42px] w-full rounded-xl border border-rose-300 bg-white px-3 text-sm"
                          />
                          <div className="flex flex-wrap gap-2">
                            <Button
                              className="min-h-[44px] px-4 py-2 text-sm"
                              variant="danger"
                              disabled={withdrawMut.isPending}
                              onClick={async () => {
                                try {
                                  await withdrawMut.mutateAsync({
                                    enrolmentId: enr.id,
                                    version: enr.version,
                                    note: (withdrawReason[enr.id] ?? "").trim() || undefined,
                                  });
                                  setConfirmWithdrawId(null);
                                  pushToast({
                                    variant: "success",
                                    title: t("worker.training.title"),
                                    message: t("trainingEnrolment.worker.withdrawnMsg"),
                                  });
                                } catch (err) {
                                  showErr(err);
                                }
                              }}
                            >
                              {t("trainingEnrolment.worker.confirmWithdrawSubmitBtn")}
                            </Button>
                            <Button
                              className="min-h-[44px] px-4 py-2 text-sm"
                              variant="secondary"
                              onClick={() => setConfirmWithdrawId(null)}
                            >
                              {t("common.cancel", { defaultValue: "Cancel" })}
                            </Button>
                          </div>
                        </div>
                      )}

                      {enr.events.length > 0 && (
                        <div className="border-t border-slate-200 pt-3">
                          <p className="flex items-center gap-1.5 text-xs font-semibold text-slate-600">
                            <History className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>{t("trainingEnrolment.worker.historyHeading")}</span>
                          </p>
                          <ul className="mt-1.5 space-y-1 text-xs text-slate-600">
                            {enr.events.map((ev) => (
                              <li key={ev.id}>
                                <span className="font-semibold text-slate-800">
                                  {t(
                                    ENROLMENT_STATUS_META[ev.to_status as EnrolmentStatus]
                                      ?.labelKey ?? ev.to_status,
                                  )}
                                </span>{" "}
                                · {new Date(ev.at).toLocaleString()}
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
            </section>
          )}
        </>
      )}
    </div>
  );
}
