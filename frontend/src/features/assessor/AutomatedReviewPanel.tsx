import { AlertTriangle, Check, ChevronRight, Lock, SearchCheck, ShieldAlert, X } from "lucide-react";
import { FormEvent, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { Button } from "../../components/Button";
import { StatusChip, type ChipTone } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  ScoringFlagRead,
  useAcknowledgeScoringFlagMutation,
  useAnalyzeScoringMutation,
  useDismissScoringFlagMutation,
  useScoringFlagsQuery,
} from "./api";

interface AutomatedReviewPanelProps {
  assignmentId: number;
  assignmentStatus: string;
  onJumpToCriterion: (criterionId: number) => void;
}

function severityTone(severity: string): ChipTone {
  if (severity === "HIGH") return "danger";
  if (severity === "MEDIUM") return "warning";
  return "neutral";
}

function statusTone(status: string): ChipTone {
  if (status === "RESOLVED") return "success";
  if (status === "ACKNOWLEDGED") return "info";
  if (status === "DISMISSED") return "neutral";
  return "warning";
}

function flagTypeLabel(
  flagType: string,
  t: (key: string, opts?: Record<string, unknown>) => string,
): string {
  switch (flagType) {
    case "UNSCORED_CRITERION":
      return t("assessor.scoringReview.types.UNSCORED_CRITERION", {
        defaultValue: "Unscored Criterion",
      });
    case "MISSING_EVIDENCE":
      return t("assessor.scoringReview.types.MISSING_EVIDENCE", {
        defaultValue: "Missing Usable Evidence",
      });
    case "UNVERIFIED_EVIDENCE":
      return t("assessor.scoringReview.types.UNVERIFIED_EVIDENCE", {
        defaultValue: "Evidence Awaiting Verification",
      });
    case "LOW_SCORE":
      return t("assessor.scoringReview.types.LOW_SCORE", {
        defaultValue: "Below Stated Required Level",
      });
    case "BORDERLINE":
      return t("assessor.scoringReview.types.BORDERLINE", {
        defaultValue: "Borderline Score",
      });
    case "NOTE_SCORE_MISMATCH":
      return t("assessor.scoringReview.types.NOTE_SCORE_MISMATCH", {
        defaultValue: "Possible Note–Score Mismatch",
      });
    case "UNUSUAL_PATTERN":
      return t("assessor.scoringReview.types.UNUSUAL_PATTERN", {
        defaultValue: "Entry Pattern Notice",
      });
    default:
      return flagType;
  }
}

export function AutomatedReviewPanel({
  assignmentId,
  assignmentStatus,
  onJumpToCriterion,
}: AutomatedReviewPanelProps) {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const flagsQuery = useScoringFlagsQuery(assignmentId);
  const analyzeMut = useAnalyzeScoringMutation(assignmentId);
  const ackMut = useAcknowledgeScoringFlagMutation(assignmentId);
  const dismissMut = useDismissScoringFlagMutation(assignmentId);

  const [dismissingId, setDismissingId] = useState<number | null>(null);
  const [dismissReason, setDismissReason] = useState("");
  const [dismissError, setDismissError] = useState<string | null>(null);
  const [showResolved, setShowResolved] = useState(false);

  const canAnalyzeOrAct =
    assignmentStatus === "IN_PROGRESS" || assignmentStatus === "SUBMITTED_BY_ASSESSOR";
  const isSubmitted = assignmentStatus === "SUBMITTED_BY_ASSESSOR";

  const items = useMemo(() => {
    const raw = flagsQuery.data?.items ?? [];
    return showResolved ? raw : raw.filter((f) => f.status !== "RESOLVED");
  }, [flagsQuery.data, showResolved]);

  const workflowFlags = useMemo(
    () => items.filter((f) => f.group === "WORKFLOW"),
    [items],
  );
  const automatedFlags = useMemo(
    () => items.filter((f) => f.group === "AUTOMATED"),
    [items],
  );

  const aiConsentGranted = flagsQuery.data?.ai_consent_granted ?? true;

  const handleRunAnalysis = async () => {
    try {
      const res = await analyzeMut.mutateAsync();
      pushToast({
        variant: "info",
        title: t("assessor.scoringReview.analysisDoneTitle"),
        message:
          res.automated_status === "CONSENT_REQUIRED"
            ? t("assessor.scoringReview.analysisConsentPartialMsg")
            : t("assessor.scoringReview.analysisDoneMsg", {
                count: res.workflow_flags.length + res.automated_flags.length,
              }),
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

  const handleAcknowledge = async (flagId: number) => {
    try {
      await ackMut.mutateAsync(flagId);
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  const handleDismissSubmit = async (e: FormEvent, flagId: number) => {
    e.preventDefault();
    setDismissError(null);
    const trimmed = dismissReason.trim();
    if (trimmed.length < 3) {
      setDismissError(
        t("assessor.scoringReview.dismissReasonRequired", {
          defaultValue: "Please enter a brief plain-text reason (at least 3 characters).",
        }),
      );
      return;
    }
    try {
      await dismissMut.mutateAsync({ flagId, reason: trimmed });
      setDismissingId(null);
      setDismissReason("");
    } catch (err) {
      const mapped = mapApiError(err);
      setDismissError(mapped.backendMessage || mapped.message);
    }
  };

  const renderFlagCard = (flag: ScoringFlagRead) => {
    const canAct = canAnalyzeOrAct && (flag.status === "OPEN" || flag.status === "ACKNOWLEDGED");
    return (
      <li
        key={flag.id}
        className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <StatusChip label={flag.severity} tone={severityTone(flag.severity)} />
            <span className="font-bold text-slate-900">
              {flagTypeLabel(flag.flag_type, t)}
            </span>
            <StatusChip label={flag.status} tone={statusTone(flag.status)} />
            {flag.confidence !== null && (
              <span className="rounded bg-slate-200 px-2 py-0.5 text-[11px] font-semibold text-slate-700">
                {t("assessor.scoringReview.lowConfidenceTag", {
                  percent: Math.round(flag.confidence * 100),
                  defaultValue: `Confidence ~${Math.round(flag.confidence * 100)}%`,
                })}
              </span>
            )}
          </div>
          <span className="font-mono text-[10px] text-slate-500">{flag.engine_version}</span>
        </div>

        <p className="whitespace-pre-wrap text-slate-800">{flag.explanation}</p>

        {flag.resolution_reason && flag.status === "DISMISSED" && (
          <p className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] text-slate-700">
            <strong>{t("assessor.scoringReview.dismissedReasonLabel")}:</strong>{" "}
            {flag.resolution_reason}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2 pt-1">
          {flag.criterion_id !== null && (
            <button
              type="button"
              onClick={() => onJumpToCriterion(flag.criterion_id!)}
              className="inline-flex min-h-[42px] items-center gap-1 rounded-xl border border-brand-200 bg-white px-3 font-semibold text-brand-800 hover:bg-brand-50"
            >
              <span>{flag.criterion_code ?? `Criterion #${flag.criterion_id}`}</span>
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}

          {flag.evidence_ids.map((evId) => (
            <Link
              key={evId}
              to={`/assessor/candidates/${assignmentId}/verify/${evId}`}
              className="inline-flex min-h-[42px] items-center rounded-xl border border-slate-300 bg-white px-3 font-semibold text-slate-800 hover:bg-slate-100"
            >
              {t("assessor.scoringReview.openEvidenceLink", {
                id: evId,
                defaultValue: `Verify Evidence #${evId}`,
              })}
            </Link>
          ))}

          {canAct && flag.status === "OPEN" && (
            <Button
              type="button"
              variant="secondary"
              disabled={ackMut.isPending}
              onClick={() => void handleAcknowledge(flag.id)}
            >
              <Check className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("assessor.scoringReview.acknowledgeBtn")}</span>
            </Button>
          )}

          {canAct && dismissingId !== flag.id && (
            <Button
              type="button"
              variant="ghost"
              onClick={() => {
                setDismissingId(flag.id);
                setDismissReason("");
                setDismissError(null);
              }}
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("assessor.scoringReview.dismissBtn")}</span>
            </Button>
          )}
        </div>

        {dismissingId === flag.id && (
          <form
            onSubmit={(e) => void handleDismissSubmit(e, flag.id)}
            className="mt-2 space-y-2 rounded-xl border border-slate-300 bg-white p-3"
          >
            <label className="block space-y-1">
              <span className="font-semibold text-slate-800">
                {t("assessor.scoringReview.dismissReasonInputLabel")}
              </span>
              <input
                type="text"
                maxLength={500}
                value={dismissReason}
                onChange={(e) => setDismissReason(e.target.value)}
                placeholder={t("assessor.scoringReview.dismissReasonPlaceholder")}
                className="min-h-[40px] w-full rounded-lg border border-slate-300 px-3 text-xs"
              />
            </label>
            {dismissError && (
              <p role="alert" className="font-semibold text-rose-700">
                {dismissError}
              </p>
            )}
            <div className="flex gap-2">
              <Button type="submit" variant="primary" disabled={dismissMut.isPending}>
                {t("assessor.scoringReview.confirmDismissBtn")}
              </Button>
              <Button
                type="button"
                variant="secondary"
                onClick={() => {
                  setDismissingId(null);
                  setDismissError(null);
                }}
              >
                {t("common.cancel", { defaultValue: "Cancel" })}
              </Button>
            </div>
          </form>
        )}
      </li>
    );
  };

  return (
    <section
      aria-label={t("assessor.scoringReview.panelHeading")}
      className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-bold text-slate-900">
            <SearchCheck className="h-5 w-5 text-brand-600" aria-hidden="true" />
            <span>
              {t("assessor.scoringReview.panelHeading", {
                defaultValue: "Automated Review (advisory)",
              })}
            </span>
          </h2>
          <p className="mt-1 text-xs font-medium text-slate-600">
            {t("assessor.scoringReview.disclaimer", {
              defaultValue:
                "These are automated suggestions to help you review. You decide the result.",
            })}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex min-h-[40px] items-center gap-2 px-2 text-xs font-medium text-slate-700">
            <input
              type="checkbox"
              checked={showResolved}
              onChange={(e) => setShowResolved(e.target.checked)}
              className="h-4 w-4 rounded border-slate-300"
            />
            <span>{t("assessor.scoringReview.showResolvedLabel")}</span>
          </label>
          {canAnalyzeOrAct && (
            <Button
              type="button"
              variant="secondary"
              disabled={analyzeMut.isPending}
              onClick={() => void handleRunAnalysis()}
            >
              <SearchCheck className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.scoringReview.runAnalysisBtn")}</span>
            </Button>
          )}
        </div>
      </div>

      {isSubmitted && (
        <div className="mt-3 flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs font-semibold text-slate-700">
          <Lock className="h-4 w-4 shrink-0 text-slate-600" aria-hidden="true" />
          <span>
            {t("assessor.scoringReview.lockedAfterSubmitNotice", {
              defaultValue:
                "Results are locked after submission; any changes must go through a correction request.",
            })}
          </span>
        </div>
      )}

      {flagsQuery.isLoading ? (
        <p className="mt-3 text-xs text-slate-500">
          {t("assessor.scoringReview.loadingFlags")}
        </p>
      ) : (
        <div className="mt-4 grid gap-5 lg:grid-cols-2">
          {/* Group A: Workflow Checks (always available) */}
          <div className="space-y-2.5">
            <h3 className="text-xs font-bold uppercase tracking-wide text-slate-700">
              {t("assessor.scoringReview.workflowGroupHeading", {
                defaultValue: "Workflow Checks",
              })}{" "}
              ({workflowFlags.length})
            </h3>
            {workflowFlags.length === 0 ? (
              <p className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
                {t("assessor.scoringReview.noWorkflowFlags")}
              </p>
            ) : (
              <ul className="space-y-2">{workflowFlags.map(renderFlagCard)}</ul>
            )}
          </div>

          {/* Group B: Automated Checks (requires active candidate AI consent) */}
          <div className="space-y-2.5">
            <h3 className="text-xs font-bold uppercase tracking-wide text-slate-700">
              {t("assessor.scoringReview.automatedGroupHeading", {
                defaultValue: "Automated Checks",
              })}{" "}
              {aiConsentGranted ? `(${automatedFlags.length})` : ""}
            </h3>
            {!aiConsentGranted ? (
              <div
                role="status"
                className="flex items-start gap-2.5 rounded-xl border border-amber-300 bg-amber-50 p-3.5 text-xs text-amber-950"
              >
                <ShieldAlert
                  className="mt-0.5 h-4 w-4 shrink-0 text-amber-700"
                  aria-hidden="true"
                />
                <div className="space-y-1">
                  <p className="font-bold">
                    {t("assessor.scoringReview.consentRequiredTitle", {
                      defaultValue: "Automated checks paused (AI consent required)",
                    })}
                  </p>
                  <p>
                    {t("assessor.scoringReview.consentRequiredBody", {
                      defaultValue:
                        "Candidate consent for automated review of assessment notes (AI) is missing or revoked. Workflow checks remain active.",
                    })}
                  </p>
                </div>
              </div>
            ) : automatedFlags.length === 0 ? (
              <p className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
                {t("assessor.scoringReview.noAutomatedFlags")}
              </p>
            ) : (
              <ul className="space-y-2">{automatedFlags.map(renderFlagCard)}</ul>
            )}
          </div>
        </div>
      )}

      {items.some((f) => f.severity === "HIGH" && f.status === "OPEN") && (
        <div className="mt-3 flex items-center gap-2 text-xs font-semibold text-rose-800">
          <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{t("assessor.scoringReview.openHighHint")}</span>
        </div>
      )}
    </section>
  );
}
