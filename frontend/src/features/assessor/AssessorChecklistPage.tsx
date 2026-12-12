import { AxiosError } from "axios";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  ClipboardCheck,
  Flag,
  Lock,
  MessageSquarePlus,
  RefreshCw,
  Send,
} from "lucide-react";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { ApiEnvelope, mapApiError } from "../../services/errorMapper";
import { getAssignmentEvidenceCompleteness } from "../evidence/api";
import { EvidenceCompletenessMeter } from "../evidence/EvidenceCompletenessMeter";
import { validateCriterionScore, validateObservationText } from "../assessments/sharedValidation";
import { AutomatedReviewPanel } from "./AutomatedReviewPanel";
import {
  AssessmentResult,
  ChecklistCriterion,
  ChecklistTask,
  useAddObservationMutation,
  useAssessorCandidatesQuery,
  useChecklistQuery,
  useRequestCorrectionMutation,
  useSubmitAssessmentMutation,
  useUpdateResultFlagsMutation,
  useUpsertResultMutation,
} from "./api";

interface DraftValue {
  score: string;
  outcome: string;
  observation: string;
}

type SaveStatus = "idle" | "saving" | "saved" | "error" | "conflict";

interface ConflictInfo {
  yourValue: DraftValue;
  serverResult: AssessmentResult;
}

function initialDraftForCriterion(crit: ChecklistCriterion): DraftValue {
  const r = crit.result;
  return {
    score: r && r.score !== null ? String(r.score) : "",
    outcome: r?.outcome ?? "",
    observation: r?.observation ?? "",
  };
}

function makeUuid(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function CriterionScorerCard({
  assignmentId,
  taskId,
  criterion,
  isEditable,
  isSubmitted,
  isHighlighted = false,
}: {
  assignmentId: number;
  taskId: number;
  criterion: ChecklistCriterion;
  isEditable: boolean;
  isSubmitted: boolean;
  isHighlighted?: boolean;
}) {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const upsertMut = useUpsertResultMutation();
  const flagsMut = useUpdateResultFlagsMutation();
  const obsMut = useAddObservationMutation();
  const corrMut = useRequestCorrectionMutation();

  const [draft, setDraft] = useState<DraftValue>(() => initialDraftForCriterion(criterion));
  const [saveStatus, setSaveStatus] = useState<SaveStatus>("idle");
  const [saveErrorText, setSaveErrorText] = useState<string | null>(null);
  const [conflict, setConflict] = useState<ConflictInfo | null>(null);
  const [isNotAssessedMode, setIsNotAssessedMode] = useState<boolean>(
    criterion.result?.outcome === "NOT_ASSESSED",
  );
  const [obsText, setObsText] = useState("");
  const [showCorrForm, setShowCorrForm] = useState(false);
  const [corrScore, setCorrScore] = useState("");
  const [corrOutcome, setCorrOutcome] = useState("");
  const [corrReason, setCorrReason] = useState("");

  const pendingTimerRef = useRef<number | null>(null);
  const retryTimerRef = useRef<number | null>(null);
  const createClientIdRef = useRef<string>(makeUuid());
  const draftRef = useRef<DraftValue>(draft);
  draftRef.current = draft;

  // Sync local state only when server result changes cleanly (not during unresolved conflict/error)
  useEffect(() => {
    if (saveStatus !== "error" && saveStatus !== "conflict") {
      setDraft(initialDraftForCriterion(criterion));
      setIsNotAssessedMode(criterion.result?.outcome === "NOT_ASSESSED");
    }
  }, [criterion.result?.version, criterion.result?.updated_at]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    return () => {
      if (pendingTimerRef.current) window.clearTimeout(pendingTimerRef.current);
      if (retryTimerRef.current) window.clearTimeout(retryTimerRef.current);
    };
  }, []);

  const performSave = useCallback(
    async (valueToSave: DraftValue, notAssessedFlag: boolean) => {
      if (!isEditable) return;
      const check = validateCriterionScore(criterion, {
        score: notAssessedFlag ? null : valueToSave.score,
        outcome: notAssessedFlag
          ? "NOT_ASSESSED"
          : criterion.scoring_type === "NUMERIC"
            ? null
            : valueToSave.outcome,
        observation: valueToSave.observation,
        isNotAssessed: notAssessedFlag,
      });
      if (!check.valid) {
        if (!check.incomplete) {
          setSaveStatus("error");
          setSaveErrorText(check.error);
        }
        return;
      }

      setSaveStatus("saving");
      setSaveErrorText(null);
      try {
        const storedVersion = criterion.result?.version ?? 0;
        await upsertMut.mutateAsync({
          assignmentId,
          criterionId: criterion.id,
          score: check.score,
          outcome: check.outcome,
          observation: check.observation,
          version: storedVersion,
          client_id: storedVersion === 0 ? createClientIdRef.current : null,
        });
        setSaveStatus("saved");
        setConflict(null);
      } catch (err) {
        if (err instanceof AxiosError && err.response?.status === 409) {
          const envelope = err.response.data as ApiEnvelope<unknown> & {
            error?: { details?: { server_result?: AssessmentResult } };
          };
          const srv = envelope.error?.details?.server_result;
          setSaveStatus("conflict");
          if (srv) {
            setConflict({ yourValue: valueToSave, serverResult: srv });
          } else {
            setSaveErrorText(mapApiError(err).backendMessage || mapApiError(err).message);
          }
          return;
        }
        const mapped = mapApiError(err);
        setSaveStatus("error");
        setSaveErrorText(mapped.backendMessage || mapped.message);
        // Retry failed save automatically (non-validation transient errors)
        if (!mapped.status || mapped.status >= 500 || mapped.status === 429) {
          if (retryTimerRef.current) window.clearTimeout(retryTimerRef.current);
          retryTimerRef.current = window.setTimeout(() => {
            void performSave(draftRef.current, notAssessedFlag);
          }, 2500);
        }
      }
    },
    [assignmentId, criterion, isEditable, upsertMut],
  );

  const scheduleAutosave = (nextDraft: DraftValue, nextNotAssessed: boolean) => {
    setDraft(nextDraft);
    if (!isEditable) return;
    if (pendingTimerRef.current) window.clearTimeout(pendingTimerRef.current);
    pendingTimerRef.current = window.setTimeout(() => {
      void performSave(nextDraft, nextNotAssessed);
    }, 650);
  };

  const handleReloadAfterConflict = () => {
    if (conflict) {
      setDraft({
        score: conflict.serverResult.score !== null ? String(conflict.serverResult.score) : "",
        outcome: conflict.serverResult.outcome ?? "",
        observation: conflict.serverResult.observation ?? "",
      });
      setIsNotAssessedMode(conflict.serverResult.outcome === "NOT_ASSESSED");
    }
    setConflict(null);
    setSaveStatus("idle");
    setSaveErrorText(null);
    void upsertMut.reset();
  };

  const handleToggleFlag = async (field: "is_borderline" | "needs_more_evidence", checked: boolean) => {
    try {
      await flagsMut.mutateAsync({
        assignmentId,
        criterionId: criterion.id,
        is_borderline:
          field === "is_borderline" ? checked : (criterion.result?.is_borderline ?? false),
        needs_more_evidence:
          field === "needs_more_evidence"
            ? checked
            : (criterion.result?.needs_more_evidence ?? false),
        version: criterion.result?.version ?? 0,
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

  const handleAddObservation = async (e: FormEvent) => {
    e.preventDefault();
    const obsCheck = validateObservationText(obsText, { required: true });
    if (!obsCheck.valid || !obsCheck.cleaned) {
      if (!obsCheck.valid && obsText.length > 0) {
        pushToast({
          variant: "error",
          title: t("common.errorTitle"),
          message: obsCheck.error,
        });
      }
      return;
    }
    try {
      await obsMut.mutateAsync({
        assignmentId,
        task_id: taskId,
        criterion_id: criterion.id,
        text: obsCheck.cleaned,
      });
      setObsText("");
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

  const handleRequestCorrection = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await corrMut.mutateAsync({
        assignmentId,
        criterion_id: criterion.id,
        new_score: criterion.scoring_type === "NUMERIC" ? Number(corrScore) : null,
        new_outcome: criterion.scoring_type === "NUMERIC" ? null : corrOutcome,
        reason: corrReason.trim(),
      });
      pushToast({
        variant: "success",
        title: t("assessor.checklist.correctionTitle"),
        message: t("assessor.checklist.correctionSubmittedMsg"),
      });
      setShowCorrForm(false);
      setCorrReason("");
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

  const discreteLevels =
    criterion.rubric?.levels.filter((l) => l.score_value !== null) ?? [];
  const allowNotAssessed = !criterion.mandatory && !criterion.safety_critical;

  return (
    <article
      id={`criterion-card-${criterion.id}`}
      aria-label={criterion.criterion_code}
      className={`rounded-2xl border bg-white p-5 shadow-sm transition ${
        isHighlighted
          ? "border-brand-500 ring-2 ring-brand-500 ring-offset-2"
          : "border-slate-200"
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-bold text-slate-700">
              {criterion.criterion_code}
            </span>
            <StatusChip label={criterion.scoring_type} tone="neutral" />
            {criterion.mandatory && (
              <StatusChip label={t("assessor.checklist.mandatoryChip")} tone="info" />
            )}
            {criterion.safety_critical && (
              <StatusChip label={t("assessor.checklist.safetyChip")} tone="danger" />
            )}
          </div>
          <p className="mt-2 text-sm font-semibold text-slate-900">{criterion.description}</p>
        </div>

        {/* Visible autosave indicator (always kept accessible for tests & assessors) */}
        <div role="status" aria-live="polite" className="flex items-center gap-2">
          {saveStatus === "saving" && (
            <StatusChip label={t("assessor.checklist.statusSaving")} tone="info" />
          )}
          {saveStatus === "saved" && (
            <StatusChip label={t("assessor.checklist.statusSaved")} tone="success" />
          )}
          {saveStatus === "error" && (
            <StatusChip label={t("assessor.checklist.statusError")} tone="danger" />
          )}
          {saveStatus === "conflict" && (
            <StatusChip label={t("assessor.checklist.statusConflict")} tone="warning" />
          )}
        </div>
      </div>

      {/* Rubric reference */}
      {criterion.rubric && (
        <div className="mt-3 rounded-xl border border-slate-100 bg-slate-50 p-3 text-xs">
          <p className="font-bold text-slate-800">{criterion.rubric.title}</p>
          <ul className="mt-1.5 space-y-1 text-slate-700">
            {criterion.rubric.levels.map((lvl) => (
              <li key={lvl.id}>
                <strong>
                  {lvl.label}
                  {lvl.score_value !== null ? ` (${lvl.score_value})` : ""}
                  {lvl.outcome_value ? ` [${lvl.outcome_value}]` : ""}:
                </strong>{" "}
                {lvl.description}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Score / Outcome Controls */}
      <div className="mt-4 space-y-3">
        {allowNotAssessed && isEditable && (
          <label className="inline-flex min-h-[36px] items-center gap-2 text-xs font-semibold text-slate-700">
            <input
              type="checkbox"
              checked={isNotAssessedMode}
              onChange={(e) => {
                const checked = e.target.checked;
                setIsNotAssessedMode(checked);
                const next: DraftValue = checked
                  ? { ...draft, score: "", outcome: "NOT_ASSESSED" }
                  : { ...draft, outcome: "" };
                scheduleAutosave(next, checked);
              }}
              className="h-4 w-4 rounded border-slate-300"
            />
            <span>{t("assessor.checklist.markNotAssessed")}</span>
          </label>
        )}

        {isNotAssessedMode ? (
          <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
            {t("assessor.checklist.notAssessedReasonHint")}
          </div>
        ) : criterion.scoring_type === "NUMERIC" ? (
          discreteLevels.length > 0 ? (
            <div className="flex flex-wrap gap-2" role="group" aria-label={`Score ${criterion.criterion_code}`}>
              {discreteLevels.map((lvl) => {
                const valStr = String(lvl.score_value);
                const selected = draft.score !== "" && Number(draft.score) === lvl.score_value;
                return (
                  <button
                    key={lvl.id}
                    type="button"
                    disabled={!isEditable}
                    aria-pressed={selected}
                    onClick={() => scheduleAutosave({ ...draft, score: valStr }, false)}
                    className={`min-h-[44px] rounded-xl border px-3.5 py-2 text-sm font-semibold transition ${
                      selected
                        ? "border-brand-600 bg-brand-600 text-white"
                        : "border-slate-300 bg-white text-slate-800 hover:bg-slate-50 disabled:opacity-60"
                    }`}
                  >
                    {lvl.label} ({lvl.score_value})
                  </button>
                );
              })}
            </div>
          ) : (
            <label className="block">
              <span className="mb-1 block text-xs font-semibold text-slate-700">
                {t("assessor.checklist.numericScoreLabel", {
                  max: criterion.max_score ?? 0,
                })}
              </span>
              <input
                type="number"
                step="0.01"
                min={0}
                max={criterion.max_score ?? undefined}
                disabled={!isEditable}
                value={draft.score}
                onChange={(e) => scheduleAutosave({ ...draft, score: e.target.value }, false)}
                className="min-h-[44px] w-44 rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />
            </label>
          )
        ) : criterion.scoring_type === "CATEGORICAL" ? (
          <div className="flex flex-wrap gap-2" role="group" aria-label={`Outcome ${criterion.criterion_code}`}>
            {(criterion.allowed_outcomes ?? []).map((opt) => {
              const selected = draft.outcome === opt;
              return (
                <button
                  key={opt}
                  type="button"
                  disabled={!isEditable}
                  aria-pressed={selected}
                  onClick={() => scheduleAutosave({ ...draft, outcome: opt }, false)}
                  className={`min-h-[44px] rounded-xl border px-3.5 py-2 text-sm font-semibold transition ${
                    selected
                      ? "border-brand-600 bg-brand-600 text-white"
                      : "border-slate-300 bg-white text-slate-800 hover:bg-slate-50 disabled:opacity-60"
                  }`}
                >
                  {opt}
                </button>
              );
            })}
          </div>
        ) : (
          <div className="flex flex-wrap gap-2" role="group" aria-label={`Toggle ${criterion.criterion_code}`}>
            {(["PASS", "FAIL"] as const).map((opt) => {
              const selected = draft.outcome === opt;
              return (
                <button
                  key={opt}
                  type="button"
                  disabled={!isEditable}
                  aria-pressed={selected}
                  onClick={() => scheduleAutosave({ ...draft, outcome: opt }, false)}
                  className={`min-h-[44px] rounded-xl border px-4 py-2 text-sm font-semibold transition ${
                    selected
                      ? "border-brand-600 bg-brand-600 text-white"
                      : "border-slate-300 bg-white text-slate-800 hover:bg-slate-50 disabled:opacity-60"
                  }`}
                >
                  {opt}
                </button>
              );
            })}
          </div>
        )}

        {/* Result rationale / NOT_ASSESSED reason note */}
        <div className="flex flex-wrap items-end gap-2">
          <label className="block flex-1">
            <span className="mb-1 block text-xs font-semibold text-slate-700">
              {isNotAssessedMode
                ? t("assessor.checklist.notAssessedReasonLabel")
                : t("assessor.checklist.criterionNoteLabel")}
            </span>
            <input
              type="text"
              disabled={!isEditable}
              maxLength={1000}
              value={draft.observation}
              onChange={(e) =>
                scheduleAutosave({ ...draft, observation: e.target.value }, isNotAssessedMode)
              }
              className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-50"
            />
          </label>
          {isEditable && (
            <Button
              type="button"
              variant="secondary"
              onClick={() => void performSave(draft, isNotAssessedMode)}
            >
              {t("assessor.checklist.saveDraftBtn")}
            </Button>
          )}
        </div>

        {/* Inline save error (keeps typed value) */}
        {saveErrorText && (
          <p role="alert" className="text-xs font-semibold text-rose-700">
            {saveErrorText}
          </p>
        )}

        {/* 409 Conflict Side-by-Side Panel */}
        {conflict && (
          <div
            role="alert"
            className="space-y-2 rounded-xl border border-amber-300 bg-amber-50 p-3.5 text-xs text-amber-950"
          >
            <p className="font-bold">{t("assessor.checklist.conflictHeading")}</p>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="rounded-lg border border-amber-200 bg-white p-2">
                <p className="font-semibold text-slate-600">{t("assessor.checklist.yourValue")}</p>
                <p>
                  {conflict.yourValue.score || conflict.yourValue.outcome || "—"} (
                  {conflict.yourValue.observation || t("assessor.checklist.noNote")})
                </p>
              </div>
              <div className="rounded-lg border border-amber-200 bg-white p-2">
                <p className="font-semibold text-slate-600">{t("assessor.checklist.serverValue")}</p>
                <p>
                  {conflict.serverResult.score ?? conflict.serverResult.outcome ?? "—"} (v
                  {conflict.serverResult.version})
                </p>
              </div>
            </div>
            <Button type="button" variant="secondary" onClick={handleReloadAfterConflict}>
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("assessor.checklist.reloadBtn")}</span>
            </Button>
          </div>
        )}

        {/* Borderline & Needs More Evidence Flags */}
        <div className="flex flex-wrap gap-4 border-t border-slate-100 pt-3 text-xs">
          <label className="inline-flex min-h-[36px] items-center gap-2 font-medium text-slate-800">
            <input
              type="checkbox"
              disabled={!isEditable}
              checked={criterion.result?.is_borderline ?? false}
              onChange={(e) => void handleToggleFlag("is_borderline", e.target.checked)}
              className="h-4 w-4 rounded border-slate-300"
            />
            <Flag className="h-3.5 w-3.5 text-amber-600" aria-hidden="true" />
            <span>{t("assessor.checklist.borderlineFlag")}</span>
          </label>
          <label className="inline-flex min-h-[36px] items-center gap-2 font-medium text-slate-800">
            <input
              type="checkbox"
              disabled={!isEditable}
              checked={criterion.result?.needs_more_evidence ?? false}
              onChange={(e) => void handleToggleFlag("needs_more_evidence", e.target.checked)}
              className="h-4 w-4 rounded border-slate-300"
            />
            <AlertTriangle className="h-3.5 w-3.5 text-rose-600" aria-hidden="true" />
            <span>{t("assessor.checklist.needsMoreEvidenceFlag")}</span>
          </label>
          <Link
            to={`/assessor/candidates/${assignmentId}/evidence?taskId=${taskId}&criterionId=${criterion.id}`}
            className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-brand-200 bg-brand-50 px-3 text-xs font-semibold text-brand-800 hover:bg-brand-100"
          >
            <Camera className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t("assessor.checklist.captureEvidenceLink")}</span>
          </Link>
          <Link
            to={`/assessor/candidates/${assignmentId}/verify?criterionId=${criterion.id}`}
            className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3 text-xs font-semibold text-slate-800 hover:bg-slate-100"
          >
            <span>
              {t("assessor.checklist.verifyEvidenceCounts", {
                usable: criterion.usable_evidence_count ?? 0,
                verified: criterion.verified_evidence_count ?? 0,
                defaultValue: `Verify evidence (${criterion.usable_evidence_count ?? 0} usable · ${criterion.verified_evidence_count ?? 0} verified)`,
              })}
            </span>
          </Link>
        </div>

        {/* Append-only criterion observations rendered strictly as plain text */}
        {criterion.observations.length > 0 && (
          <ul className="space-y-1.5 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
            {criterion.observations.map((obs) => (
              <li key={obs.id} className="whitespace-pre-wrap text-slate-800">
                <span className="font-mono text-[11px] text-slate-500">
                  [{new Date(obs.created_at).toLocaleTimeString()}]{" "}
                </span>
                {obs.text}
              </li>
            ))}
          </ul>
        )}

        {isEditable && (
          <form onSubmit={(e) => void handleAddObservation(e)} className="flex gap-2">
            <input
              type="text"
              maxLength={1000}
              value={obsText}
              onChange={(e) => setObsText(e.target.value)}
              placeholder={t("assessor.checklist.addObsPlaceholder")}
              className="min-h-[40px] flex-1 rounded-xl border border-slate-300 px-3 py-1.5 text-xs"
            />
            <Button type="submit" variant="secondary" disabled={!obsText.trim() || obsMut.isPending}>
              <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("assessor.checklist.addObsBtn")}</span>
            </Button>
          </form>
        )}

        {/* Post-submit correction request */}
        {isSubmitted && criterion.result && (
          <div className="border-t border-slate-100 pt-3">
            {!showCorrForm ? (
              <button
                type="button"
                onClick={() => setShowCorrForm(true)}
                className="text-xs font-semibold text-brand-700 hover:underline"
              >
                {t("assessor.checklist.requestCorrectionLink")}
              </button>
            ) : (
              <form
                onSubmit={(e) => void handleRequestCorrection(e)}
                className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs"
              >
                <p className="font-bold text-slate-800">{t("assessor.checklist.correctionTitle")}</p>
                {criterion.scoring_type === "NUMERIC" ? (
                  <input
                    type="number"
                    step="0.01"
                    required
                    placeholder="Proposed score"
                    value={corrScore}
                    onChange={(e) => setCorrScore(e.target.value)}
                    className="min-h-[38px] w-40 rounded-lg border border-slate-300 px-2.5 py-1"
                  />
                ) : (
                  <input
                    type="text"
                    required
                    placeholder="Proposed outcome"
                    value={corrOutcome}
                    onChange={(e) => setCorrOutcome(e.target.value)}
                    className="min-h-[38px] w-56 rounded-lg border border-slate-300 px-2.5 py-1"
                  />
                )}
                <input
                  type="text"
                  required
                  minLength={3}
                  placeholder={t("assessor.checklist.correctionReasonPlaceholder")}
                  value={corrReason}
                  onChange={(e) => setCorrReason(e.target.value)}
                  className="min-h-[38px] w-full rounded-lg border border-slate-300 px-2.5 py-1"
                />
                <div className="flex gap-2">
                  <Button type="submit" variant="primary" disabled={corrMut.isPending}>
                    {t("assessor.checklist.submitCorrectionBtn")}
                  </Button>
                  <Button type="button" variant="ghost" onClick={() => setShowCorrForm(false)}>
                    {t("common.cancel", { defaultValue: "Cancel" })}
                  </Button>
                </div>
              </form>
            )}
          </div>
        )}
      </div>
    </article>
  );
}

export function AssessorChecklistPage() {
  const { assignmentId } = useParams<{ assignmentId: string }>();
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const candidatesQuery = useAssessorCandidatesQuery({ page: 1, page_size: 50 });
  const [selectedId, setSelectedId] = useState<number>(Number(assignmentId ?? "0"));

  useEffect(() => {
    if (assignmentId) {
      setSelectedId(Number(assignmentId));
    } else if (selectedId === 0 && candidatesQuery.data?.items.length) {
      const preferred =
        candidatesQuery.data.items.find((c) => c.status === "IN_PROGRESS") ??
        candidatesQuery.data.items[0];
      setSelectedId(preferred.assignment_id);
    }
  }, [assignmentId, candidatesQuery.data, selectedId]);

  const checklistQuery = useChecklistQuery(selectedId);
  const completenessQuery = useQuery({
    queryKey: ["assessor", "completeness", selectedId],
    queryFn: () => getAssignmentEvidenceCompleteness(selectedId),
    enabled: selectedId > 0,
    retry: false,
  });
  const submitMut = useSubmitAssessmentMutation();
  const [activeTaskIdx, setActiveTaskIdx] = useState(0);
  const [showSubmitModal, setShowSubmitModal] = useState(false);
  const [highlightedCriterionId, setHighlightedCriterionId] = useState<number | null>(null);

  if (checklistQuery.isLoading || (!selectedId && candidatesQuery.isLoading)) {
    return <LoadingState />;
  }
  if (!selectedId && !(candidatesQuery.data?.items.length)) {
    return <EmptyState description={t("assessor.checklist.noAssignments")} />;
  }
  if (checklistQuery.error) {
    const mapped = mapApiError(checklistQuery.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void checklistQuery.refetch()}
      />
    );
  }

  const data = checklistQuery.data;
  if (!data) return null;

  const isEditable = data.status === "IN_PROGRESS";
  const isSubmitted = data.status === "SUBMITTED_BY_ASSESSOR";
  const activeTask: ChecklistTask | undefined = data.tasks[activeTaskIdx] ?? data.tasks[0];

  const handleJumpToCriterion = (criterionId: number) => {
    const taskIdx = data.tasks.findIndex((task) =>
      task.criteria.some((c) => c.id === criterionId),
    );
    if (taskIdx >= 0) {
      setActiveTaskIdx(taskIdx);
    }
    setHighlightedCriterionId(criterionId);
    window.setTimeout(() => {
      const targetEl = document.getElementById(`criterion-card-${criterionId}`);
      targetEl?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    }, 60);
    window.setTimeout(() => {
      setHighlightedCriterionId((prev) => (prev === criterionId ? null : prev));
    }, 3000);
  };

  const missingOnClient = data.tasks.flatMap((task) =>
    task.criteria
      .filter((c) => {
        const r = c.result;
        if (!r) return true;
        if (c.mandatory || c.safety_critical) {
          return r.outcome === "NOT_ASSESSED" || (r.score === null && r.outcome === null);
        }
        const explicitNa =
          r.outcome === "NOT_ASSESSED" && Boolean(r.observation && r.observation.trim().length >= 3);
        const hasVal = r.score !== null || (r.outcome !== null && r.outcome !== "NOT_ASSESSED");
        return !(hasVal || explicitNa);
      })
      .map((c) => ({ nosCode: task.nos_code, criterionCode: c.criterion_code, mandatory: c.mandatory })),
  );

  const handleConfirmSubmit = async () => {
    try {
      await submitMut.mutateAsync({ assignmentId: data.assignment_id, version: data.version });
      setShowSubmitModal(false);
      pushToast({
        variant: "success",
        title: t("assessor.checklist.title"),
        message: t("assessor.checklist.submittedSuccess"),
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
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <Link
              to={`/assessor/candidates/${data.assignment_id}`}
              className="text-xs font-semibold text-brand-700 hover:underline"
            >
              ← {t("assessor.checklist.backToDetail")}
            </Link>
            <h1 className="mt-2 flex items-center gap-2 text-2xl font-bold text-slate-900">
              <ClipboardCheck className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>
                {t("assessor.checklist.title")} — {data.worker_name}
              </span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {data.qualification_code} (v{data.qualification_version}) — {data.qualification_title}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <StatusChip label={data.status} tone={isSubmitted ? "success" : "info"} />
            {/* Progress count only ("N of M entered"); NO pass/competent/percentage badges */}
            <StatusChip
              label={t("assessor.checklist.progressText", {
                entered: data.progress.entered_criteria,
                total: data.progress.total_criteria,
              })}
              tone="neutral"
            />
            {data.status === "SCHEDULED" && (
              <Link
                to={`/assessor/candidates/${data.assignment_id}/start`}
                className="inline-flex min-h-[44px] items-center rounded-xl bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
              >
                {t("assessor.checklist.goToStartBtn")}
              </Link>
            )}
            {isEditable && (
              <Button type="button" variant="primary" onClick={() => setShowSubmitModal(true)}>
                <Send className="h-4 w-4" aria-hidden="true" />
                <span>{t("assessor.checklist.openSubmitBtn")}</span>
              </Button>
            )}
          </div>
        </div>

        {isSubmitted && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs font-semibold text-slate-700">
            <div className="flex items-center gap-2">
              <Lock className="h-4 w-4 text-slate-600" aria-hidden="true" />
              <span>{t("assessor.checklist.readOnlyAfterSubmit")}</span>
            </div>
            <Link
              to={`/assessor/candidates/${data.assignment_id}/gaps`}
              className="rounded-lg bg-brand-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-brand-700"
            >
              {t("assessor.gaps.openGapReviewBtn")}
            </Link>
          </div>
        )}

        {/* Simple Progress Bar (count ratio without percentage badge) */}
        <div className="mt-4">
          <div className="flex justify-between text-xs font-semibold text-slate-600">
            <span>
              {t("assessor.checklist.progressText", {
                entered: data.progress.entered_criteria,
                total: data.progress.total_criteria,
              })}
            </span>
            <span>
              {t("assessor.checklist.mandatoryProgressText", {
                entered: data.progress.mandatory_entered,
                total: data.progress.mandatory_total,
              })}
            </span>
          </div>
          <div className="mt-1.5 h-2.5 w-full overflow-hidden rounded-full bg-slate-100">
            <div
              className="h-full bg-brand-600 transition-all"
              style={{
                width: `${
                  data.progress.total_criteria > 0
                    ? (data.progress.entered_criteria / data.progress.total_criteria) * 100
                    : 0
                }%`,
              }}
            />
          </div>
        </div>

        {/* Evidence Completeness Meter */}
        {completenessQuery.data && (
          <div className="mt-4">
            <EvidenceCompletenessMeter data={completenessQuery.data} compact />
          </div>
        )}

        {/* NOS Task Selector Tabs */}
        <div className="mt-5 flex flex-wrap gap-2">
          {data.tasks.map((task, idx) => {
            const selected = idx === activeTaskIdx;
            const taskEntered = task.criteria.filter(
              (c) => c.result && (c.result.score !== null || c.result.outcome !== null),
            ).length;
            return (
              <button
                key={task.id}
                type="button"
                onClick={() => setActiveTaskIdx(idx)}
                className={`min-h-[44px] rounded-xl border px-3.5 py-2 text-left text-xs font-semibold transition ${
                  selected
                    ? "border-brand-600 bg-brand-600 text-white"
                    : "border-slate-200 bg-slate-50 text-slate-800 hover:bg-slate-100"
                }`}
              >
                {task.nos_code}: {task.title} ({taskEntered}/{task.criteria.length})
              </button>
            );
          })}
        </div>
      </section>

      {/* Automated Review (advisory) Panel */}
      <AutomatedReviewPanel
        assignmentId={data.assignment_id}
        assignmentStatus={data.status}
        onJumpToCriterion={handleJumpToCriterion}
      />

      {activeTask && (
        <section className="space-y-4">
          {activeTask.criteria.map((criterion) => (
            <CriterionScorerCard
              key={criterion.id}
              assignmentId={data.assignment_id}
              taskId={activeTask.id}
              criterion={criterion}
              isEditable={isEditable}
              isSubmitted={isSubmitted}
              isHighlighted={highlightedCriterionId === criterion.id}
            />
          ))}
        </section>
      )}

      {/* Submit Confirmation Dialog */}
      {showSubmitModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="submit-checklist-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
        >
          <div className="w-full max-w-lg space-y-4 rounded-2xl bg-white p-6 shadow-xl">
            <h2 id="submit-checklist-title" className="text-lg font-bold text-slate-900">
              {t("assessor.checklist.submitDialogTitle")}
            </h2>

            {missingOnClient.length > 0 ? (
              <div className="rounded-xl border border-rose-200 bg-rose-50 p-3.5 text-xs text-rose-900">
                <p className="font-bold">{t("assessor.checklist.missingCriteriaHeading")}</p>
                <ul className="mt-1.5 list-disc space-y-1 pl-4">
                  {missingOnClient.map((m) => (
                    <li key={m.criterionCode}>
                      {m.nosCode} / {m.criterionCode}
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <div className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs font-semibold text-emerald-900">
                <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                <span>{t("assessor.checklist.readyToSubmitMsg")}</span>
              </div>
            )}

            {data.progress.needs_more_evidence_count > 0 && (
              <div className="rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-950">
                <p className="font-bold">{t("assessor.checklist.evidenceWarningHeading")}</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-4">
                  {data.progress.needs_more_evidence_criteria.map((c) => (
                    <li key={c.criterion_id}>
                      {c.nos_code} / {c.criterion_code}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {(data.progress.unverified_scored_criteria_count ?? 0) > 0 && (
              <div
                role="alert"
                className="rounded-xl border border-amber-300 bg-amber-50 p-3.5 text-xs text-amber-950"
              >
                <p className="font-bold">
                  {t("assessor.checklist.unverifiedScoredWarningHeading", {
                    count: data.progress.unverified_scored_criteria_count ?? 0,
                    defaultValue: `${data.progress.unverified_scored_criteria_count ?? 0} scored criteria still lack verified evidence:`,
                  })}
                </p>
                <p className="mt-0.5 text-[11px]">
                  {t("assessor.checklist.unverifiedScoredWarningNote", {
                    defaultValue:
                      "You can submit now and verify evidence afterward, or pause to verify these items first.",
                  })}
                </p>
                <ul className="mt-1.5 list-disc space-y-0.5 pl-4">
                  {(data.progress.unverified_scored_criteria ?? []).map((c) => (
                    <li key={c.criterion_id}>
                      {c.nos_code} / {c.criterion_code}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {(data.progress.open_high_flags_count ?? 0) > 0 && (
              <div
                role="alert"
                className="rounded-xl border border-rose-300 bg-rose-50 p-3.5 text-xs text-rose-950"
              >
                <p className="font-bold">
                  {t("assessor.checklist.openHighFlagsWarningHeading", {
                    count: data.progress.open_high_flags_count ?? 0,
                    defaultValue: `${data.progress.open_high_flags_count ?? 0} open HIGH advisory flags remain:`,
                  })}
                </p>
                <ul className="mt-1.5 list-disc space-y-0.5 pl-4">
                  {(data.progress.open_high_flags ?? []).map((f) => (
                    <li key={f.id}>
                      {f.criterion_code ? `${f.criterion_code}: ` : ""}
                      {f.explanation}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="flex justify-end gap-2">
              <Button type="button" variant="secondary" onClick={() => setShowSubmitModal(false)}>
                {t("common.cancel", { defaultValue: "Cancel" })}
              </Button>
              <Button
                type="button"
                variant="primary"
                disabled={missingOnClient.length > 0 || submitMut.isPending}
                onClick={() => void handleConfirmSubmit()}
              >
                {t("assessor.checklist.confirmSubmitBtn")}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
