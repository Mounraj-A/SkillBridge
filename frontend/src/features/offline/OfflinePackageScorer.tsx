import {
  AlertTriangle,
  CheckCircle2,
  CloudOff,
  FilePlus2,
  Flag,
  Lock,
  Save,
  Send,
} from "lucide-react";
import { ChangeEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { Button } from "../../components/Button";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import {
  CriterionScoreDraftInput,
  validateCriterionScore,
  validateObservationText,
} from "../assessments/sharedValidation";
import { validateClientEvidenceFile } from "../evidence/constants";
import { getOrCreateDeviceId } from "../evidence/device";
import { EvidenceType } from "../evidence/types";
import { evidenceUploadManager } from "../evidence/uploadQueue";
import { useEvidenceQueueItems } from "../evidence/useEvidenceRuntime";
import {
  OfflinePackageCriterion,
  OfflinePackagePayload,
  OfflinePackageTask,
} from "./api";
import {
  loadOfflineObservationsForAssignment,
  loadOfflineResultsForAssignment,
  saveOfflineCriterionResult,
  saveOfflineObservation,
  StoredOfflineObservationEntry,
  StoredOfflineResultEntry,
} from "./offlineScoringService";

interface OfflinePackageScorerProps {
  ownerUserId: number;
  pkg: OfflinePackagePayload;
  onClose: () => void;
  onLocalChange?: () => void;
}

interface CriterionDraftState {
  score: string;
  outcome: string;
  observation: string;
  isNotAssessed: boolean;
  isBorderline: boolean;
  needsMoreEvidence: boolean;
  error: string | null;
  saving: boolean;
  savedAt: number | null;
}

function buildInitialDraft(
  _criterion: OfflinePackageCriterion,
  saved?: StoredOfflineResultEntry | null,
  fromPackage?: OfflinePackagePayload["existing_results"][number],
): CriterionDraftState {
  const score = saved?.score ?? fromPackage?.score ?? null;
  const outcome = saved?.outcome ?? fromPackage?.outcome ?? "";
  const observation = saved?.observation ?? fromPackage?.observation ?? "";
  const isBorderline = saved?.is_borderline ?? fromPackage?.is_borderline ?? false;
  const needsMoreEvidence =
    saved?.needs_more_evidence ?? fromPackage?.needs_more_evidence ?? false;
  const isNotAssessed = outcome === "NOT_ASSESSED";

  return {
    score: score !== null && score !== undefined ? String(score) : "",
    outcome: outcome ?? "",
    observation: observation ?? "",
    isNotAssessed,
    isBorderline,
    needsMoreEvidence,
    error: null,
    saving: false,
    savedAt: saved ? saved.updated_at : null,
  };
}

function detectEvidenceTypeFromFile(file: File): EvidenceType {
  const mime = file.type.toLowerCase();
  if (mime.startsWith("video/")) return "VIDEO";
  if (mime.startsWith("image/")) return "PHOTO";
  if (mime.startsWith("audio/")) return "AUDIO";
  return "DOC";
}

export function OfflinePackageScorer({
  ownerUserId,
  pkg,
  onClose,
  onLocalChange,
}: OfflinePackageScorerProps) {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [activeTaskId, setActiveTaskId] = useState<number>(() => pkg.tasks[0]?.id ?? 0);
  const [savedResults, setSavedResults] = useState<Record<number, StoredOfflineResultEntry>>({});
  const [drafts, setDrafts] = useState<Record<number, CriterionDraftState>>({});
  const [localObservations, setLocalObservations] = useState<StoredOfflineObservationEntry[]>([]);
  const [obsText, setObsText] = useState("");
  const [obsCriterionId, setObsCriterionId] = useState<number | "">("");
  const [obsError, setObsError] = useState<string | null>(null);
  const [savingObs, setSavingObs] = useState(false);

  const autosaveTimersRef = useRef<Record<number, number>>({});
  const isInProgress = pkg.assignment.status === "IN_PROGRESS";

  const { items: queueItems } = useEvidenceQueueItems(ownerUserId);
  const queuedForAssignment = useMemo(
    () =>
      queueItems.filter(
        (q) =>
          q.assignmentId === pkg.assignment.id &&
          q.status !== "CANCELLED" &&
          q.status !== "PENDING_VERIFICATION",
      ),
    [queueItems, pkg.assignment.id],
  );

  const refreshLocalState = useCallback(async () => {
    const [resMap, obsList] = await Promise.all([
      loadOfflineResultsForAssignment(ownerUserId, pkg.assignment.id),
      loadOfflineObservationsForAssignment(ownerUserId, pkg.assignment.id),
    ]);
    setSavedResults(resMap);
    setLocalObservations(obsList);

    const nextDrafts: Record<number, CriterionDraftState> = {};
    for (const task of pkg.tasks) {
      for (const c of task.criteria) {
        const pkgExisting = pkg.existing_results.find((r) => r.criterion_id === c.id);
        nextDrafts[c.id] = buildInitialDraft(c, resMap[c.id] ?? null, pkgExisting);
      }
    }
    setDrafts(nextDrafts);
  }, [ownerUserId, pkg]);

  useEffect(() => {
    void refreshLocalState();
    const timers = autosaveTimersRef.current;
    return () => {
      for (const timerId of Object.values(timers)) {
        window.clearTimeout(timerId);
      }
    };
  }, [refreshLocalState]);

  const activeTask: OfflinePackageTask | null = useMemo(
    () => pkg.tasks.find((tk) => tk.id === activeTaskId) ?? pkg.tasks[0] ?? null,
    [pkg.tasks, activeTaskId],
  );

  const pendingResultsCount = useMemo(
    () => Object.values(savedResults).filter((r) => r.sync_state === "PENDING").length,
    [savedResults],
  );
  const pendingObsCount = useMemo(
    () => localObservations.filter((o) => o.sync_state === "PENDING").length,
    [localObservations],
  );
  const totalLocalPending = pendingResultsCount + pendingObsCount + queuedForAssignment.length;

  const commitCriterionSave = useCallback(
    async (taskId: number, criterion: OfflinePackageCriterion, draft: CriterionDraftState) => {
      if (!isInProgress) return;
      const validationDraft: CriterionScoreDraftInput = {
        score: draft.score,
        outcome: draft.isNotAssessed ? "NOT_ASSESSED" : draft.outcome,
        observation: draft.observation,
        isNotAssessed: draft.isNotAssessed,
      };
      const check = validateCriterionScore(criterion, validationDraft);
      if (!check.valid) {
        setDrafts((prev) => ({
          ...prev,
          [criterion.id]: { ...draft, error: check.error, saving: false },
        }));
        return;
      }

      setDrafts((prev) => ({
        ...prev,
        [criterion.id]: { ...draft, error: null, saving: true },
      }));

      try {
        const res = await saveOfflineCriterionResult({
          userId: ownerUserId,
          assignmentId: pkg.assignment.id,
          taskId,
          criterion,
          draft: validationDraft,
          isBorderline: draft.isBorderline,
          needsMoreEvidence: draft.needsMoreEvidence,
        });
        if (!res.ok) {
          setDrafts((prev) => ({
            ...prev,
            [criterion.id]: { ...draft, error: res.error, saving: false },
          }));
          return;
        }
        setSavedResults((prev) => ({ ...prev, [criterion.id]: res.entry }));
        setDrafts((prev) => ({
          ...prev,
          [criterion.id]: {
            ...prev[criterion.id],
            error: null,
            saving: false,
            savedAt: res.entry.updated_at,
          },
        }));
        onLocalChange?.();
      } catch (err) {
        setDrafts((prev) => ({
          ...prev,
          [criterion.id]: {
            ...draft,
            error: err instanceof Error ? err.message : "Failed to save locally.",
            saving: false,
          },
        }));
      }
    },
    [isInProgress, onLocalChange, ownerUserId, pkg.assignment.id],
  );

  const scheduleDraftChange = (
    taskId: number,
    criterion: OfflinePackageCriterion,
    updater: (prev: CriterionDraftState) => CriterionDraftState,
    options?: { immediateSave?: boolean },
  ) => {
    if (!isInProgress) return;
    setDrafts((prev) => {
      const base =
        prev[criterion.id] ??
        buildInitialDraft(criterion, savedResults[criterion.id] ?? null);
      const next = updater({ ...base, error: null });

      if (autosaveTimersRef.current[criterion.id]) {
        window.clearTimeout(autosaveTimersRef.current[criterion.id]);
      }

      if (options?.immediateSave) {
        autosaveTimersRef.current[criterion.id] = window.setTimeout(() => {
          void commitCriterionSave(taskId, criterion, next);
        }, 0);
      } else {
        autosaveTimersRef.current[criterion.id] = window.setTimeout(() => {
          void commitCriterionSave(taskId, criterion, next);
        }, 650);
      }

      return { ...prev, [criterion.id]: next };
    });
  };

  const handleSaveObservation = async () => {
    if (!activeTask || !isInProgress) return;
    const check = validateObservationText(obsText, { required: true });
    if (!check.valid) {
      setObsError(check.error);
      return;
    }
    setObsError(null);
    setSavingObs(true);
    try {
      const saved = await saveOfflineObservation({
        userId: ownerUserId,
        assignmentId: pkg.assignment.id,
        taskId: activeTask.id,
        criterionId: obsCriterionId === "" ? null : Number(obsCriterionId),
        text: obsText,
      });
      if (!saved.ok) {
        setObsError(saved.error);
        return;
      }
      setObsText("");
      setObsCriterionId("");
      setLocalObservations((prev) => [saved.entry, ...prev]);
      onLocalChange?.();
      pushToast({
        variant: "success",
        title: t("offline.scorer.obsSavedTitle"),
        message: t("offline.scorer.notYetSyncedBadge"),
      });
    } finally {
      setSavingObs(false);
    }
  };

  const handleAttachOfflineEvidence = async (
    taskId: number,
    taskTitle: string,
    criterion: OfflinePackageCriterion,
    e: ChangeEvent<HTMLInputElement>,
  ) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || !isInProgress) return;

    const evType = detectEvidenceTypeFromFile(file);
    const check = validateClientEvidenceFile(evType, file);
    if (!check.ok) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message:
          check.code === "TOO_LARGE"
            ? t("assessor.evidence.fileTooLargeError", { max: String(check.maxBytes) })
            : t("assessor.evidence.fileTypeError"),
      });
      return;
    }

    try {
      await evidenceUploadManager.enqueue({
        ownerUserId,
        assignmentId: pkg.assignment.id,
        taskId,
        criterionId: criterion.id,
        criterionCode: criterion.criterion_code,
        taskTitle,
        type: evType,
        filename: file.name,
        mime: check.canonicalMime,
        durationSec: null,
        deviceId: getOrCreateDeviceId(),
        geo: null,
        replaceEvidenceId: null,
        blob: file,
      });
      onLocalChange?.();
      pushToast({
        variant: "success",
        title: t("offline.scorer.evidenceQueuedTitle"),
        message: t("offline.scorer.evidenceQueuedBody"),
      });
    } catch (err) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: err instanceof Error ? err.message : "Failed to encrypt evidence locally.",
      });
    }
  };

  return (
    <div
      data-testid="offline-package-scorer"
      className="mt-4 space-y-4 rounded-2xl border border-sky-200 bg-sky-50/40 p-4 sm:p-5"
    >
      {/* Header & Offline Persistence Indicators */}
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-sky-200 pb-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-base font-bold text-slate-900">
              {pkg.assignment.worker_display_name} — {pkg.assignment.qualification_code}
            </h3>
            <StatusChip label={pkg.assignment.status} tone={isInProgress ? "info" : "warning"} />
            <span
              data-testid="not-synced-badge"
              className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-semibold text-amber-900"
            >
              <CloudOff className="h-3.5 w-3.5" aria-hidden="true" />
              {t("offline.scorer.notYetSyncedBadge")}
            </span>
          </div>
          <p className="text-xs text-slate-600">
            {pkg.assignment.qualification_title} ({pkg.assignment.qualification_version}) ·{" "}
            {t("offline.scorer.pendingCountChip", { count: totalLocalPending })} ·{" "}
            <Link to="/assessor/sync" className="font-semibold text-sky-700 underline">
              {t("offline.scorer.openSyncCenterLink")}
            </Link>
          </p>
          {pkg.assignment.instructions && (
            <p className="text-xs italic text-slate-700">{pkg.assignment.instructions}</p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="secondary"
            disabled
            title={t("offline.scorer.submitBlockedBody")}
          >
            <Send className="h-4 w-4" aria-hidden="true" />
            {t("offline.scorer.submitBlockedBtn")}
          </Button>
          <Button type="button" variant="secondary" onClick={onClose}>
            {t("common.close")}
          </Button>
        </div>
      </div>

      {/* Explicit Offline Blocked Action Notices */}
      {!isInProgress ? (
        <div
          role="alert"
          data-testid="offline-start-blocked-banner"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 p-3.5 text-xs text-amber-950"
        >
            <div className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
              <div>
                <p className="font-semibold">
                  {pkg.assignment.status === "CANCELLED"
                    ? t("offline.scorer.cancelledTitle")
                    : t("offline.scorer.startBlockedTitle")}
                </p>
                <p className="mt-0.5">
                  {pkg.assignment.status === "CANCELLED"
                    ? t("offline.scorer.cancelledBody")
                    : t("offline.scorer.startBlockedBody")}
                </p>
              </div>
            </div>
          <Button type="button" variant="secondary" disabled>
            <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            {t("offline.scorer.startBlockedBtn")}
          </Button>
        </div>
      ) : (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs text-slate-700">
          <span>{t("offline.scorer.submitBlockedBody")}</span>
          <span className="font-mono text-[11px] font-semibold text-amber-800">
            {t("offline.scorer.pendingCountChip", { count: totalLocalPending })}
          </span>
        </div>
      )}

      {/* Task Switcher */}
      {pkg.tasks.length > 0 && (
        <div className="flex flex-wrap gap-2" role="tablist" aria-label="NOS Tasks">
          {pkg.tasks.map((tk) => {
            const active = tk.id === activeTask?.id;
            return (
              <button
                key={tk.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setActiveTaskId(tk.id)}
                className={`rounded-xl border px-3 py-2 text-left text-xs font-semibold transition ${
                  active
                    ? "border-brand-600 bg-brand-600 text-white"
                    : "border-slate-300 bg-white text-slate-800 hover:bg-slate-50"
                }`}
              >
                {tk.nos_code} · {tk.title}
              </button>
            );
          })}
        </div>
      )}

      {/* Active Task Criteria */}
      {activeTask && (
        <div className="space-y-3">
          {activeTask.criteria.map((c) => {
            const draft =
              drafts[c.id] ?? buildInitialDraft(c, savedResults[c.id] ?? null);
            const saved = savedResults[c.id];
            const discreteScoreLevels =
              c.scoring_type === "NUMERIC"
                ? (c.rubric?.levels.filter((l) => l.score_value !== null) ?? [])
                : [];
            const notAssessedDisallowed = c.mandatory || c.safety_critical;

            return (
              <article
                key={c.id}
                data-testid={`offline-criterion-${c.id}`}
                className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono text-xs font-bold text-sky-900">
                        {c.criterion_code}
                      </span>
                      <StatusChip label={c.scoring_type} tone="neutral" />
                      {c.mandatory && <StatusChip label="Mandatory" tone="info" />}
                      {c.safety_critical && <StatusChip label="Safety Critical" tone="danger" />}
                      {saved?.sync_state === "PENDING" && (
                        <StatusChip label="Local Draft (Pending)" tone="warning" />
                      )}
                      {saved?.sync_state === "SYNCING" && (
                        <StatusChip label="Syncing…" tone="info" />
                      )}
                      {saved?.sync_state === "SYNCED" && (
                        <StatusChip label="Synced" tone="success" />
                      )}
                      {saved?.sync_state === "CONFLICT" && (
                        <Link to="/assessor/sync" className="inline-flex items-center">
                          <StatusChip label="Sync Conflict" tone="danger" />
                        </Link>
                      )}
                      {saved?.sync_state === "REJECTED" && (
                        <Link to="/assessor/sync" className="inline-flex items-center">
                          <StatusChip label="Rejected by Server" tone="danger" />
                        </Link>
                      )}
                    </div>
                    {saved && (saved.sync_state === "CONFLICT" || saved.sync_state === "REJECTED") && saved.last_error && (
                      <p className="text-xs font-medium text-rose-700">
                        {saved.last_error}{" "}
                        <Link to="/assessor/sync" className="underline">
                          Resolve in Sync Center
                        </Link>
                      </p>
                    )}
                    <p className="text-sm font-medium text-slate-900">{c.description}</p>
                    {c.max_score !== null && c.scoring_type === "NUMERIC" && (
                      <p className="text-[11px] text-slate-500">Max score: {c.max_score}</p>
                    )}
                  </div>
                  <div className="text-right font-mono text-[11px] text-slate-500">
                    {saved ? (
                      <span>
                        v{saved.local_version} (base {saved.base_version ?? "new"})
                      </span>
                    ) : (
                      <span>Unscored</span>
                    )}
                  </div>
                </div>

                {/* Score / Outcome Controls */}
                {c.scoring_type === "NUMERIC" && (
                  <div className="space-y-2">
                    {discreteScoreLevels.length > 0 && (
                      <div className="flex flex-wrap gap-2">
                        {discreteScoreLevels.map((lvl) => {
                          const lvlStr = String(lvl.score_value);
                          const selected =
                            !draft.isNotAssessed && String(draft.score) === lvlStr;
                          return (
                            <button
                              key={lvl.id}
                              type="button"
                              disabled={!isInProgress || draft.isNotAssessed}
                              onClick={() =>
                                scheduleDraftChange(
                                  activeTask.id,
                                  c,
                                  (prev) => ({ ...prev, score: lvlStr, outcome: "" }),
                                  { immediateSave: true },
                                )
                              }
                              className={`rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
                                selected
                                  ? "border-sky-600 bg-sky-600 text-white"
                                  : "border-slate-300 bg-slate-50 text-slate-800 hover:bg-slate-100 disabled:opacity-50"
                              }`}
                            >
                              {lvlStr} — {lvl.label}
                            </button>
                          );
                        })}
                      </div>
                    )}
                    <div className="flex flex-wrap items-center gap-2">
                      <label
                        htmlFor={`offline-score-${c.id}`}
                        className="text-xs font-semibold text-slate-700"
                      >
                        Numeric Score
                      </label>
                      <input
                        id={`offline-score-${c.id}`}
                        aria-label={`Score for ${c.criterion_code}`}
                        type="number"
                        step="0.01"
                        disabled={!isInProgress || draft.isNotAssessed}
                        value={draft.score}
                        onChange={(e) =>
                          scheduleDraftChange(activeTask.id, c, (prev) => ({
                            ...prev,
                            score: e.target.value,
                          }))
                        }
                        className="w-28 rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm disabled:bg-slate-100"
                      />
                    </div>
                  </div>
                )}

                {c.scoring_type === "CATEGORICAL" && (
                  <div className="flex flex-wrap gap-2">
                    {(c.allowed_outcomes ?? []).map((opt) => {
                      const active = !draft.isNotAssessed && draft.outcome === opt;
                      return (
                        <button
                          key={opt}
                          type="button"
                          disabled={!isInProgress || draft.isNotAssessed}
                          onClick={() =>
                            scheduleDraftChange(
                              activeTask.id,
                              c,
                              (prev) => ({ ...prev, outcome: opt, score: "" }),
                              { immediateSave: true },
                            )
                          }
                          className={`rounded-lg border px-3 py-1.5 text-xs font-semibold ${
                            active
                              ? "border-sky-600 bg-sky-600 text-white"
                              : "border-slate-300 bg-slate-50 text-slate-800 hover:bg-slate-100 disabled:opacity-50"
                          }`}
                        >
                          {opt}
                        </button>
                      );
                    })}
                  </div>
                )}

                {c.scoring_type === "PASS_FAIL" && (
                  <div className="flex flex-wrap gap-2">
                    {["PASS", "FAIL"].map((opt) => {
                      const active = !draft.isNotAssessed && draft.outcome === opt;
                      return (
                        <button
                          key={opt}
                          type="button"
                          disabled={!isInProgress || draft.isNotAssessed}
                          onClick={() =>
                            scheduleDraftChange(
                              activeTask.id,
                              c,
                              (prev) => ({ ...prev, outcome: opt, score: "" }),
                              { immediateSave: true },
                            )
                          }
                          className={`rounded-lg border px-3 py-1.5 text-xs font-semibold ${
                            active
                              ? "border-sky-600 bg-sky-600 text-white"
                              : "border-slate-300 bg-slate-50 text-slate-800 hover:bg-slate-100 disabled:opacity-50"
                          }`}
                        >
                          {opt}
                        </button>
                      );
                    })}
                  </div>
                )}

                {/* Flags & NOT_ASSESSED */}
                <div className="flex flex-wrap items-center gap-4 text-xs text-slate-700">
                  <label className="inline-flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      disabled={!isInProgress || notAssessedDisallowed}
                      checked={draft.isNotAssessed}
                      onChange={(e) =>
                        scheduleDraftChange(activeTask.id, c, (prev) => ({
                          ...prev,
                          isNotAssessed: e.target.checked,
                          score: e.target.checked ? "" : prev.score,
                          outcome: e.target.checked ? "NOT_ASSESSED" : "",
                        }))
                      }
                      className="h-4 w-4 rounded border-slate-300"
                    />
                    <span>Not Assessed</span>
                  </label>
                  <label className="inline-flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      disabled={!isInProgress}
                      checked={draft.isBorderline}
                      onChange={(e) =>
                        scheduleDraftChange(
                          activeTask.id,
                          c,
                          (prev) => ({ ...prev, isBorderline: e.target.checked }),
                          { immediateSave: true },
                        )
                      }
                      className="h-4 w-4 rounded border-slate-300"
                    />
                    <Flag className="h-3.5 w-3.5 text-amber-600" aria-hidden="true" />
                    <span>Borderline</span>
                  </label>
                  <label className="inline-flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      disabled={!isInProgress}
                      checked={draft.needsMoreEvidence}
                      onChange={(e) =>
                        scheduleDraftChange(
                          activeTask.id,
                          c,
                          (prev) => ({ ...prev, needsMoreEvidence: e.target.checked }),
                          { immediateSave: true },
                        )
                      }
                      className="h-4 w-4 rounded border-slate-300"
                    />
                    <span>Needs more evidence</span>
                  </label>
                </div>

                {/* Observation note */}
                <div>
                  <label
                    htmlFor={`offline-obs-${c.id}`}
                    className="block text-xs font-semibold text-slate-700"
                  >
                    Criterion Observation{" "}
                    {draft.isNotAssessed ? "(Reason required)" : "(Optional)"}
                  </label>
                  <textarea
                    id={`offline-obs-${c.id}`}
                    rows={2}
                    disabled={!isInProgress}
                    value={draft.observation}
                    onChange={(e) =>
                      scheduleDraftChange(activeTask.id, c, (prev) => ({
                        ...prev,
                        observation: e.target.value,
                      }))
                    }
                    placeholder={
                      draft.isNotAssessed
                        ? "Enter reason why criterion was Not Assessed (min 3 characters)..."
                        : "Enter practical observation note (max 1000 characters)..."
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs disabled:bg-slate-100"
                  />
                </div>

                {draft.error && (
                  <p role="alert" className="text-xs font-semibold text-rose-700">
                    {draft.error}
                  </p>
                )}

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      variant="primary"
                      data-testid={`offline-save-${c.id}`}
                      disabled={!isInProgress || draft.saving}
                      onClick={() => void commitCriterionSave(activeTask.id, c, draft)}
                    >
                      <Save className="h-3.5 w-3.5" aria-hidden="true" />
                      {draft.saving ? "Saving…" : t("offline.scorer.saveDraftBtn")}
                    </Button>
                    {isInProgress && (
                      <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-300 bg-slate-50 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100">
                        <FilePlus2 className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t("offline.scorer.attachEvidenceBtn")}</span>
                        <input
                          type="file"
                          className="sr-only"
                          onChange={(e) =>
                            void handleAttachOfflineEvidence(
                              activeTask.id,
                              activeTask.title,
                              c,
                              e,
                            )
                          }
                        />
                      </label>
                    )}
                  </div>
                  {draft.savedAt && (
                    <span className="inline-flex items-center gap-1 text-[11px] font-medium text-emerald-700">
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      {t("offline.scorer.savedLocallyAt", {
                        time: new Date(draft.savedAt).toLocaleTimeString(),
                      })}
                    </span>
                  )}
                </div>
              </article>
            );
          })}

          {/* Offline Task/Criterion Observation Composer */}
          <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
            <h4 className="text-xs font-bold uppercase tracking-wide text-slate-700">
              {t("offline.scorer.observationsTitle")} ({activeTask.nos_code})
            </h4>
            <div className="grid gap-2 sm:grid-cols-3">
              <select
                aria-label="Observation criterion scope"
                disabled={!isInProgress}
                value={obsCriterionId}
                onChange={(e) =>
                  setObsCriterionId(e.target.value ? Number(e.target.value) : "")
                }
                className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
              >
                <option value="">General task observation</option>
                {activeTask.criteria.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.criterion_code}
                  </option>
                ))}
              </select>
              <input
                type="text"
                aria-label="New offline observation"
                disabled={!isInProgress}
                value={obsText}
                onChange={(e) => {
                  setObsText(e.target.value);
                  setObsError(null);
                }}
                placeholder={t("offline.scorer.obsPlaceholder")}
                className="sm:col-span-2 rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
              />
            </div>
            {obsError && (
              <p role="alert" className="text-xs font-semibold text-rose-700">
                {obsError}
              </p>
            )}
            <div className="flex items-center justify-between">
              <Button
                type="button"
                variant="secondary"
                disabled={!isInProgress || savingObs}
                onClick={() => void handleSaveObservation()}
              >
                {t("offline.scorer.addObsBtn")}
              </Button>
              <span className="text-[11px] text-slate-500">
                {queuedForAssignment.length} encrypted media file(s) queued for this assessment
              </span>
            </div>

            {localObservations.length > 0 && (
              <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-slate-50 text-xs">
                {localObservations.map((obs) => (
                  <li key={obs.local_id} className="flex items-center justify-between gap-2 p-2.5">
                    <span className="text-slate-800">{obs.text}</span>
                    <StatusChip label={obs.sync_state} tone="warning" />
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
