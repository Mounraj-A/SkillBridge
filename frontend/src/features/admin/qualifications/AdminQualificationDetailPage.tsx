import {
  AlertTriangle,
  Archive,
  ArrowLeft,
  CheckCircle2,
  Layers,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";

import { Button } from "../../../components/Button";
import { ErrorState, LoadingState } from "../../../components/StateViews";
import { ChipTone, StatusChip } from "../../../components/StatusChip";
import { useToastStore } from "../../../components/toastStore";
import { mapApiError } from "../../../services/errorMapper";
import {
  EmbeddingStatus,
  useActivateVersionMutation,
  useAdminQualificationDetailQuery,
  useRetireVersionMutation,
  useRetryEmbeddingsMutation,
  VersionStatus,
} from "./api";

function versionTone(status: VersionStatus): ChipTone {
  if (status === "ACTIVE") return "success";
  if (status === "DRAFT") return "warning";
  return "neutral";
}

function embeddingTone(status: EmbeddingStatus): ChipTone {
  if (status === "DONE") return "success";
  if (status === "FAILED") return "danger";
  return "info";
}

export function AdminQualificationDetailPage() {
  const { qualificationId } = useParams<{ qualificationId: string }>();
  const numericId = Number(qualificationId);
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const detailQuery = useAdminQualificationDetailQuery(numericId);
  const activateMutation = useActivateVersionMutation(numericId);
  const retireMutation = useRetireVersionMutation(numericId);
  const retryMutation = useRetryEmbeddingsMutation(numericId);

  const [selectedVersionId, setSelectedVersionId] = useState<number | null>(null);
  const [confirmAction, setConfirmAction] = useState<"ACTIVATE" | "RETIRE" | null>(null);

  const qualification = detailQuery.data;
  useEffect(() => {
    if (!qualification?.versions.length) return;
    setSelectedVersionId((prev) => {
      if (prev && qualification.versions.some((v) => v.id === prev)) return prev;
      const active = qualification.versions.find((v) => v.is_active);
      return active ? active.id : qualification.versions[0].id;
    });
  }, [qualification]);

  if (detailQuery.isLoading) return <LoadingState />;
  if (detailQuery.error || !qualification) {
    const mapped = detailQuery.error ? mapApiError(detailQuery.error) : null;
    return (
      <ErrorState
        message={mapped?.message ?? t("common.errorTitle")}
        onRetry={() => void detailQuery.refetch()}
      />
    );
  }

  const activeVersion =
    qualification.versions.find((v) => v.id === selectedVersionId) ?? qualification.versions[0];

  const handleConfirmAction = async () => {
    if (!activeVersion || !confirmAction) return;
    try {
      if (confirmAction === "ACTIVATE") {
        await activateMutation.mutateAsync(activeVersion.id);
        pushToast({
          variant: "success",
          title: qualification.code,
          message: t("admin.qualifications.activatedSuccess", { version: activeVersion.version }),
        });
      } else {
        await retireMutation.mutateAsync(activeVersion.id);
        pushToast({
          variant: "success",
          title: qualification.code,
          message: t("admin.qualifications.retiredSuccess", { version: activeVersion.version }),
        });
      }
      setConfirmAction(null);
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
      setConfirmAction(null);
    }
  };

  const handleRetryEmbeddings = async () => {
    if (!activeVersion) return;
    try {
      await retryMutation.mutateAsync(activeVersion.id);
      pushToast({
        variant: "success",
        title: qualification.code,
        message: t("admin.qualifications.retryRequested"),
      });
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
    <div className="space-y-6">
      <div>
        <Link
          to="/admin/qualifications"
          className="inline-flex min-h-[40px] items-center gap-1.5 text-sm font-semibold text-brand-700 hover:underline"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          <span>{t("admin.qualifications.backToList")}</span>
        </Link>
      </div>

      {/* Header card */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-lg bg-slate-100 px-2.5 py-0.5 text-xs font-bold text-slate-700">
                {qualification.code}
              </span>
              {qualification.is_illustrative && (
                <StatusChip label={t("admin.qualifications.illustrativeBadge")} tone="warning" />
              )}
              <StatusChip
                label={qualification.status}
                tone={qualification.status === "ACTIVE" ? "success" : "neutral"}
              />
            </div>
            <h1 className="mt-2 text-2xl font-bold text-slate-900">{qualification.title}</h1>
            <p className="mt-1 text-sm text-slate-600">
              {qualification.sector} • {t("admin.qualifications.nsqfLabel")}:{" "}
              <span className="font-semibold text-slate-900">
                {qualification.nsqf_level !== null
                  ? qualification.nsqf_level
                  : t("admin.qualifications.nsqfNotSet")}
              </span>
            </p>
          </div>
        </div>

        {/* Version tabs */}
        <div className="mt-5 flex flex-wrap gap-2 border-t border-slate-100 pt-4">
          {qualification.versions.map((ver) => {
            const selected = activeVersion?.id === ver.id;
            return (
              <button
                key={ver.id}
                type="button"
                onClick={() => {
                  setSelectedVersionId(ver.id);
                  setConfirmAction(null);
                }}
                className={`inline-flex min-h-[44px] items-center gap-2 rounded-xl border px-4 py-2 text-sm font-semibold transition-colors ${
                  selected
                    ? "border-brand-600 bg-brand-50 text-brand-900"
                    : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                }`}
              >
                <span>v{ver.version}</span>
                <StatusChip label={ver.status} tone={versionTone(ver.status)} />
              </button>
            );
          })}
        </div>
      </section>

      {activeVersion && (
        <>
          {/* Lifecycle & Embedding Panel */}
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-base font-bold text-slate-900">
                    {t("admin.qualifications.versionLabel")} v{activeVersion.version}
                  </span>
                  <StatusChip label={activeVersion.status} tone={versionTone(activeVersion.status)} />
                  <StatusChip
                    label={`${t("admin.qualifications.embeddingsShort")}: ${activeVersion.embedding_status}`}
                    tone={embeddingTone(activeVersion.embedding_status)}
                  />
                </div>
                <p className="text-xs text-slate-600">
                  {t("admin.qualifications.embeddingModelLabel")}:{" "}
                  <span className="font-mono">{activeVersion.embedding_model ?? "—"}</span>
                  {activeVersion.effective_from && (
                    <>
                      {" • "}
                      {t("admin.qualifications.effectiveFrom")}:{" "}
                      {new Date(activeVersion.effective_from).toLocaleString()}
                    </>
                  )}
                  {activeVersion.effective_to && (
                    <>
                      {" • "}
                      {t("admin.qualifications.effectiveTo")}:{" "}
                      {new Date(activeVersion.effective_to).toLocaleString()}
                    </>
                  )}
                </p>
                {activeVersion.embedding_error && (
                  <p className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-800">
                    {activeVersion.embedding_error}
                  </p>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  disabled={retryMutation.isPending}
                  onClick={() => void handleRetryEmbeddings()}
                >
                  <RefreshCw className="h-4 w-4" aria-hidden="true" />
                  <span>{t("admin.qualifications.retryEmbeddings")}</span>
                </Button>

                {activeVersion.status === "DRAFT" && (
                  <Button
                    type="button"
                    variant="primary"
                    disabled={activeVersion.embedding_status !== "DONE"}
                    onClick={() => setConfirmAction("ACTIVATE")}
                  >
                    <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                    <span>{t("admin.qualifications.activateBtn")}</span>
                  </Button>
                )}

                {activeVersion.status !== "RETIRED" && (
                  <Button
                    type="button"
                    variant="danger"
                    onClick={() => setConfirmAction("RETIRE")}
                  >
                    <Archive className="h-4 w-4" aria-hidden="true" />
                    <span>{t("admin.qualifications.retireBtn")}</span>
                  </Button>
                )}
              </div>
            </div>

            {activeVersion.status === "DRAFT" && activeVersion.embedding_status !== "DONE" && (
              <p className="mt-3 flex items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-medium text-amber-900">
                <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{t("admin.qualifications.activationBlockedByEmbeddings")}</span>
              </p>
            )}

            {confirmAction && (
              <div
                role="dialog"
                aria-modal="true"
                aria-labelledby="qual-confirm-title"
                className="mt-4 rounded-xl border border-slate-300 bg-slate-50 p-4"
              >
                <h2 id="qual-confirm-title" className="text-base font-bold text-slate-900">
                  {confirmAction === "ACTIVATE"
                    ? t("admin.qualifications.confirmActivateTitle")
                    : t("admin.qualifications.confirmRetireTitle")}
                </h2>
                <p className="mt-1 text-sm text-slate-700">
                  {confirmAction === "ACTIVATE"
                    ? t("admin.qualifications.confirmActivateBody", {
                        version: activeVersion.version,
                      })
                    : t("admin.qualifications.confirmRetireBody", {
                        version: activeVersion.version,
                      })}
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  <Button
                    type="button"
                    variant={confirmAction === "ACTIVATE" ? "primary" : "danger"}
                    disabled={activateMutation.isPending || retireMutation.isPending}
                    onClick={() => void handleConfirmAction()}
                  >
                    {t("admin.qualifications.confirmProceed")}
                  </Button>
                  <Button type="button" variant="secondary" onClick={() => setConfirmAction(null)}>
                    {t("admin.qualifications.cancel")}
                  </Button>
                </div>
              </div>
            )}
          </section>

          {/* Packs (QP) */}
          {activeVersion.packs.length > 0 && (
            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
              <h2 className="mb-3 flex items-center gap-2 text-lg font-bold text-slate-900">
                <Layers className="h-5 w-5 text-brand-600" aria-hidden="true" />
                <span>{t("admin.qualifications.packsTitle")}</span>
              </h2>
              <div className="grid gap-3 md:grid-cols-2">
                {activeVersion.packs.map((pack) => (
                  <div
                    key={pack.id}
                    className="rounded-xl border border-slate-200 bg-slate-50 p-3.5"
                  >
                    <span className="text-xs font-bold text-slate-700">{pack.qp_code}</span>
                    <h3 className="mt-0.5 text-sm font-bold text-slate-900">{pack.title}</h3>
                    {pack.description && (
                      <p className="mt-1 text-xs text-slate-600">{pack.description}</p>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* NOS -> Performance Criteria -> Rubrics */}
          <section className="space-y-4">
            <h2 className="text-lg font-bold text-slate-900">
              {t("admin.qualifications.nosSectionTitle")} ({activeVersion.nos_items.length})
            </h2>

            {activeVersion.nos_items.map((nos) => (
              <article
                key={nos.id}
                className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded-lg bg-brand-50 px-2.5 py-0.5 text-xs font-bold text-brand-800">
                    {nos.nos_code}
                  </span>
                  <h3 className="text-lg font-bold text-slate-900">{nos.title}</h3>
                </div>
                {nos.description && (
                  <p className="mt-1 text-sm text-slate-600">{nos.description}</p>
                )}

                <div className="mt-4 space-y-3">
                  {nos.criteria.map((crit) => (
                    <div
                      key={crit.id}
                      className="rounded-xl border border-slate-200 bg-slate-50 p-4"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs font-bold text-slate-700">
                            {crit.criterion_code}
                          </span>
                          <StatusChip label={crit.scoring_type} tone="info" />
                          {crit.mandatory && (
                            <StatusChip label={t("admin.qualifications.mandatory")} tone="neutral" />
                          )}
                          {crit.safety_critical && (
                            <span className="inline-flex items-center gap-1 rounded-full bg-red-100 px-2.5 py-0.5 text-xs font-bold text-red-800">
                              <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
                              {t("admin.qualifications.safetyCritical")}
                            </span>
                          )}
                        </div>
                        <StatusChip
                          label={
                            crit.has_embedding
                              ? t("admin.qualifications.vectorReady")
                              : t("admin.qualifications.vectorPending")
                          }
                          tone={crit.has_embedding ? "success" : "warning"}
                        />
                      </div>

                      <p className="mt-2 text-sm font-medium text-slate-900">{crit.description}</p>

                      <div className="mt-2 flex flex-wrap gap-4 text-xs text-slate-600">
                        {crit.max_score !== null && (
                          <span>
                            {t("admin.qualifications.maxScore")}: <strong>{crit.max_score}</strong>
                          </span>
                        )}
                        {crit.required_level !== null && (
                          <span>
                            {t("admin.qualifications.requiredLevel")}:{" "}
                            <strong>{crit.required_level}</strong>
                          </span>
                        )}
                        {crit.allowed_outcomes && crit.allowed_outcomes.length > 0 && (
                          <span>
                            {t("admin.qualifications.allowedOutcomes")}:{" "}
                            <strong>{crit.allowed_outcomes.join(", ")}</strong>
                          </span>
                        )}
                      </div>

                      {crit.rubric && (
                        <div className="mt-3 rounded-lg border border-slate-200 bg-white p-3">
                          <p className="text-xs font-bold text-slate-800">{crit.rubric.title}</p>
                          <div className="mt-2 grid gap-2 sm:grid-cols-3">
                            {crit.rubric.levels.map((lvl) => (
                              <div
                                key={lvl.id}
                                className="rounded-lg border border-slate-100 bg-slate-50 p-2 text-xs"
                              >
                                <div className="flex items-center justify-between gap-1 font-semibold text-slate-900">
                                  <span>{lvl.label}</span>
                                  <span>
                                    {lvl.score_value !== null
                                      ? lvl.score_value
                                      : (lvl.outcome_value ?? "")}
                                  </span>
                                </div>
                                <p className="mt-1 text-slate-600">{lvl.description}</p>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </article>
            ))}
          </section>
        </>
      )}
    </div>
  );
}
