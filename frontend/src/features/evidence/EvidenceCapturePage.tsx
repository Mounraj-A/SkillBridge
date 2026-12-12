import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ChevronDown, ChevronRight, RefreshCw, UploadCloud } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import {
  ChecklistCriterion,
  ChecklistTask,
  fetchAssessorCandidates,
  useChecklistQuery,
} from "../assessor/api";
import { useAuthStore } from "../auth/store";
import { getAssignmentEvidenceCompleteness, listAssignmentEvidence } from "./api";
import { CaptureRecorderPanel } from "./CaptureRecorderPanel";
import { formatBytes } from "./constants";
import { EvidenceCompletenessMeter } from "./EvidenceCompletenessMeter";
import { EvidenceThumbnail } from "./EvidenceThumbnail";
import { EvidenceRead } from "./types";
import { evidenceUploadManager } from "./uploadQueue";
import { useEvidenceQueueItems } from "./useEvidenceRuntime";

function evidenceChipTone(
  status: string,
): "neutral" | "info" | "success" | "warning" | "danger" {
  switch (status) {
    case "PENDING_VERIFICATION":
    case "VERIFIED":
      return "success";
    case "UPLOAD_FAILED":
    case "REJECTED":
      return "danger";
    case "PROCESSING_FAILED":
    case "ADDITIONAL_EVIDENCE_REQUIRED":
    case "BLOCKED":
      return "warning";
    case "UPLOADED":
    case "PROCESSING":
    case "UPLOADING":
      return "info";
    default:
      return "neutral";
  }
}

export function EvidenceCapturePage() {
  const { t } = useTranslation();
  const { assignmentId: paramAssignmentId } = useParams<{ assignmentId?: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();

  const user = useAuthStore((s) => s.user);
  const ownerUserId = user?.id ?? 0;

  const queryAssignmentId = searchParams.get("assignmentId");
  const queryTaskId = searchParams.get("taskId");
  const queryCriterionId = searchParams.get("criterionId");
  const queryReplaceId = searchParams.get("replaceId");

  const candidatesQuery = useQuery({
    queryKey: ["assessor", "candidates", "evidence-fallback"],
    queryFn: () => fetchAssessorCandidates({ page: 1, page_size: 20 }),
    enabled: !paramAssignmentId && !queryAssignmentId,
  });

  const resolvedAssignmentId = useMemo(() => {
    const raw = paramAssignmentId ?? queryAssignmentId;
    if (raw && Number(raw) > 0) return Number(raw);
    const list = candidatesQuery.data?.items ?? [];
    const inProg = list.find((c) => c.status === "IN_PROGRESS");
    return inProg?.assignment_id ?? list[0]?.assignment_id ?? 0;
  }, [paramAssignmentId, queryAssignmentId, candidatesQuery.data]);

  const checklistQuery = useChecklistQuery(resolvedAssignmentId);
  const completenessQuery = useQuery({
    queryKey: ["assessor", "completeness", resolvedAssignmentId],
    queryFn: () => getAssignmentEvidenceCompleteness(resolvedAssignmentId),
    enabled: resolvedAssignmentId > 0,
  });

  const [selectedTaskId, setSelectedTaskId] = useState<number>(0);
  const [selectedCriterionId, setSelectedCriterionId] = useState<number>(0);
  const [replaceEvidenceId, setReplaceEvidenceId] = useState<number | null>(
    queryReplaceId ? Number(queryReplaceId) : null,
  );
  const [showSuperseded, setShowSuperseded] = useState(false);

  const tasks: ChecklistTask[] = useMemo(
    () => checklistQuery.data?.tasks ?? [],
    [checklistQuery.data],
  );

  // Sync URL taskId / criterionId or default to the first criterion in the checklist
  useEffect(() => {
    if (tasks.length === 0) return;
    const reqCritId = queryCriterionId ? Number(queryCriterionId) : 0;
    const reqTaskId = queryTaskId ? Number(queryTaskId) : 0;

    if (reqCritId > 0) {
      for (const task of tasks) {
        const match = task.criteria.find((c) => c.id === reqCritId);
        if (match) {
          setSelectedTaskId(task.id);
          setSelectedCriterionId(match.id);
          return;
        }
      }
    }
    if (reqTaskId > 0) {
      const task = tasks.find((tk) => tk.id === reqTaskId);
      if (task && task.criteria.length > 0) {
        setSelectedTaskId(task.id);
        setSelectedCriterionId(task.criteria[0].id);
        return;
      }
    }
    if (selectedCriterionId === 0 || !tasks.some((tk) => tk.criteria.some((c) => c.id === selectedCriterionId))) {
      const firstTask = tasks[0];
      const firstCrit = firstTask?.criteria[0];
      if (firstTask && firstCrit) {
        setSelectedTaskId(firstTask.id);
        setSelectedCriterionId(firstCrit.id);
      }
    }
  }, [tasks, queryTaskId, queryCriterionId, selectedCriterionId]);

  const selectedTask = useMemo(
    () => tasks.find((tk) => tk.id === selectedTaskId) ?? tasks[0] ?? null,
    [tasks, selectedTaskId],
  );
  const selectedCriterion: ChecklistCriterion | null = useMemo(
    () =>
      selectedTask?.criteria.find((c) => c.id === selectedCriterionId) ??
      selectedTask?.criteria[0] ??
      null,
    [selectedTask, selectedCriterionId],
  );

  const evidenceListQuery = useQuery({
    queryKey: ["assessor", "evidence", resolvedAssignmentId, selectedCriterion?.id ?? 0],
    queryFn: () =>
      listAssignmentEvidence(resolvedAssignmentId, {
        criterionId: selectedCriterion?.id,
        limit: 100,
      }),
    enabled: resolvedAssignmentId > 0 && Boolean(selectedCriterion?.id),
  });

  const { items: queueItems, lowBandwidthMode } = useEvidenceQueueItems(ownerUserId || null);

  const activeQueueForCriterion = useMemo(
    () =>
      queueItems.filter(
        (q) =>
          q.assignmentId === resolvedAssignmentId &&
          q.criterionId === (selectedCriterion?.id ?? -1) &&
          q.status !== "CANCELLED" &&
          q.status !== "PENDING_VERIFICATION",
      ),
    [queueItems, resolvedAssignmentId, selectedCriterion?.id],
  );

  const { activeEvidence, supersededEvidence } = useMemo(() => {
    const all = evidenceListQuery.data ?? [];
    // Active items sorted in chronological capture order (Clip 1, Clip 2, ...) for clear ordering
    const active = [...all]
      .filter((e) => !e.is_superseded && e.status !== "SUPERSEDED")
      .sort((a, b) => a.id - b.id);
    const superseded = all.filter((e) => e.is_superseded || e.status === "SUPERSEDED");
    return { activeEvidence: active, supersededEvidence: superseded };
  }, [evidenceListQuery.data]);

  const handleSelectCriterion = (taskId: number, criterionId: number) => {
    setSelectedTaskId(taskId);
    setSelectedCriterionId(criterionId);
    setReplaceEvidenceId(null);
    const next = new URLSearchParams(searchParams);
    next.set("assignmentId", String(resolvedAssignmentId));
    next.set("taskId", String(taskId));
    next.set("criterionId", String(criterionId));
    next.delete("replaceId");
    setSearchParams(next, { replace: true });
  };

  const handleRefreshConsent = async () => {
    const res = await completenessQuery.refetch();
    const d = res.data ?? completenessQuery.data;
    return {
      mediaConsentGranted: Boolean(d?.media_consent_granted),
      gpsConsentGranted: Boolean(d?.gps_consent_granted),
    };
  };

  if (
    (!paramAssignmentId && !queryAssignmentId && candidatesQuery.isLoading) ||
    checklistQuery.isLoading ||
    completenessQuery.isLoading
  ) {
    return <LoadingState label={t("common.loading", { defaultValue: "Loading…" })} />;
  }

  if (resolvedAssignmentId <= 0) {
    return (
      <EmptyState
        title={t("assessor.checklist.noAssignments")}
        description={t("assessor.evidence.noAssignmentDesc")}
      />
    );
  }

  if (checklistQuery.isError || completenessQuery.isError || !checklistQuery.data || !completenessQuery.data) {
    return (
      <ErrorState
        message={t("assessor.evidence.loadError")}
        onRetry={() => {
          void checklistQuery.refetch();
          void completenessQuery.refetch();
        }}
      />
    );
  }

  const checklist = checklistQuery.data;
  const completeness = completenessQuery.data;
  const isInProgress = checklist.status === "IN_PROGRESS";

  const renderServerItemCard = (ev: EvidenceRead, clipOrdinal?: number) => (
    <div
      key={ev.id}
      data-testid={`evidence-item-${ev.id}`}
      className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3.5"
    >
      <div className="flex min-w-0 flex-1 items-start gap-3">
        <EvidenceThumbnail
          evidenceId={ev.id}
          type={ev.type}
          thumbnailCount={ev.thumbnail_count}
          status={ev.status}
        />
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            {clipOrdinal !== undefined && (
              <span className="rounded-md bg-slate-200 px-2 py-0.5 text-[11px] font-bold text-slate-800">
                {t("assessor.evidence.clipOrderLabel", { num: clipOrdinal })}
              </span>
            )}
            <span className="truncate text-sm font-bold text-slate-900">
              {ev.original_filename}
            </span>
            <StatusChip label={ev.status} tone={evidenceChipTone(ev.status)} />
            <span className="text-[11px] font-mono text-slate-500">v{ev.version}</span>
          </div>
          <p className="text-xs text-slate-600">
            {ev.type} • {ev.mime} • {formatBytes(ev.size_bytes)}
            {ev.duration_sec !== null ? ` • ${ev.duration_sec}s` : ""}
          </p>
          {ev.quality_flags && ev.quality_flags.length > 0 && (
            <div className="flex flex-wrap gap-1 pt-0.5">
              {ev.quality_flags.map((flag) => (
                <StatusChip key={flag} label={flag} tone="warning" />
              ))}
            </div>
          )}
          {(ev.failure_reason || ev.processing_error) && (
            <p className="text-xs font-semibold text-rose-700">
              {ev.failure_reason ?? ev.processing_error}
            </p>
          )}
        </div>
      </div>

      {isInProgress && !ev.is_superseded && ev.status !== "SUPERSEDED" && (
        <Button
          type="button"
          variant="secondary"
          onClick={() => {
            setReplaceEvidenceId(ev.id);
            window.scrollTo({ top: 0, behavior: "smooth" });
          }}
        >
          <RefreshCw className="h-4 w-4" aria-hidden="true" />
          <span>{t("assessor.evidence.replaceBtn")}</span>
        </Button>
      )}
    </div>
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link
          to={`/assessor/candidates/${resolvedAssignmentId}/checklist`}
          className="inline-flex min-h-[44px] items-center gap-1.5 text-sm font-semibold text-brand-700 hover:underline"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          <span>{t("assessor.evidence.backToChecklist")}</span>
        </Link>

        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-800">
            <input
              type="checkbox"
              checked={lowBandwidthMode}
              onChange={(e) => evidenceUploadManager.setLowBandwidthMode(e.target.checked)}
              className="h-4 w-4 rounded border-slate-300"
            />
            <span>{t("assessor.evidence.lowBandwidthToggle")}</span>
          </label>
          <Link
            to="/assessor/uploads"
            className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-slate-300 bg-white px-3.5 text-xs font-semibold text-slate-800 hover:bg-slate-50"
          >
            <UploadCloud className="h-4 w-4" aria-hidden="true" />
            <span>
              {t("assessor.evidence.openQueueLink")} ({queueItems.length})
            </span>
          </Link>
        </div>
      </div>

      {/* Header + Completeness Meter */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-xl font-bold text-slate-900">
              {t("assessor.evidence.captureTitle")}
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {checklist.worker_name} • {checklist.qualification_code} ({checklist.qualification_version})
            </p>
          </div>
          <StatusChip
            label={checklist.status}
            tone={isInProgress ? "info" : "neutral"}
          />
        </div>

        <EvidenceCompletenessMeter data={completeness} />

        {/* Criterion selector */}
        <div className="grid gap-3 pt-1 sm:grid-cols-2">
          <div>
            <label
              htmlFor="evidence-task-select"
              className="block text-xs font-bold text-slate-700"
            >
              {t("assessor.evidence.taskSelectLabel")}
            </label>
            <select
              id="evidence-task-select"
              value={selectedTask?.id ?? ""}
              onChange={(e) => {
                const nextTask = tasks.find((tk) => tk.id === Number(e.target.value));
                if (nextTask && nextTask.criteria[0]) {
                  handleSelectCriterion(nextTask.id, nextTask.criteria[0].id);
                }
              }}
              className="mt-1 min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm font-medium text-slate-900"
            >
              {tasks.map((tk) => (
                <option key={tk.id} value={tk.id}>
                  {tk.nos_code}: {tk.title}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="evidence-criterion-select"
              className="block text-xs font-bold text-slate-700"
            >
              {t("assessor.evidence.criterionSelectLabel")}
            </label>
            <select
              id="evidence-criterion-select"
              value={selectedCriterion?.id ?? ""}
              onChange={(e) => {
                if (selectedTask) {
                  handleSelectCriterion(selectedTask.id, Number(e.target.value));
                }
              }}
              className="mt-1 min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm font-medium text-slate-900"
            >
              {(selectedTask?.criteria ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.criterion_code} — {c.description.slice(0, 72)}
                </option>
              ))}
            </select>
          </div>
        </div>
      </section>

      {/* Capture / File Upload Panel */}
      {selectedTask && selectedCriterion && (
        <CaptureRecorderPanel
          ownerUserId={ownerUserId}
          assignmentId={resolvedAssignmentId}
          taskId={selectedTask.id}
          taskTitle={`${selectedTask.nos_code}: ${selectedTask.title}`}
          criterionId={selectedCriterion.id}
          criterionCode={selectedCriterion.criterion_code}
          criterionText={selectedCriterion.description}
          mediaConsentGranted={completeness.media_consent_granted}
          gpsConsentGranted={completeness.gps_consent_granted}
          isInProgress={isInProgress}
          lowBandwidthMode={lowBandwidthMode}
          replaceEvidenceId={replaceEvidenceId}
          onClearReplace={() => setReplaceEvidenceId(null)}
          onRefreshConsent={handleRefreshConsent}
          onEnqueued={() => {
            void queryClient.invalidateQueries({
              queryKey: ["assessor", "completeness", resolvedAssignmentId],
            });
            void evidenceListQuery.refetch();
          }}
        />
      )}

      {/* Criterion Evidence List (local pending + server clips with ordering + collapsible superseded) */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-bold text-slate-900">
            {t("assessor.evidence.criterionClipsHeading", {
              code: selectedCriterion?.criterion_code ?? "",
            })}
          </h2>
          <Button
            type="button"
            variant="secondary"
            onClick={() => void evidenceListQuery.refetch()}
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
            <span>{t("assessor.evidence.refreshBtn")}</span>
          </Button>
        </div>

        {activeQueueForCriterion.length > 0 && (
          <div className="space-y-2">
            {activeQueueForCriterion.map((q) => (
              <div
                key={q.localId}
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-brand-200 bg-brand-50/60 p-3 text-xs"
              >
                <div>
                  <p className="font-bold text-slate-900">{q.filename}</p>
                  <p className="text-slate-600">
                    {q.type} • {formatBytes(q.sizeBytes)}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <StatusChip
                    label={t(`assessor.uploads.statuses.${q.status}`)}
                    tone={q.status === "BLOCKED" ? "warning" : "info"}
                  />
                  <Link to="/assessor/uploads" className="font-semibold text-brand-700 hover:underline">
                    {t("assessor.evidence.viewInQueue")}
                  </Link>
                </div>
              </div>
            ))}
          </div>
        )}

        {evidenceListQuery.isLoading ? (
          <LoadingState label={t("common.loading", { defaultValue: "Loading…" })} />
        ) : activeEvidence.length === 0 ? (
          <EmptyState
            title={t("assessor.evidence.noClipsTitle")}
            description={t("assessor.evidence.noClipsDesc")}
          />
        ) : (
          <div className="space-y-2.5">
            {activeEvidence.map((ev, idx) => renderServerItemCard(ev, idx + 1))}
          </div>
        )}

        {supersededEvidence.length > 0 && (
          <div className="border-t border-slate-200 pt-3">
            <button
              type="button"
              onClick={() => setShowSuperseded((v) => !v)}
              className="inline-flex min-h-[44px] items-center gap-1.5 text-xs font-semibold text-slate-700 hover:text-slate-900"
            >
              {showSuperseded ? (
                <ChevronDown className="h-4 w-4" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-4 w-4" aria-hidden="true" />
              )}
              <span>
                {t("assessor.evidence.supersededToggle", {
                  count: supersededEvidence.length,
                })}
              </span>
            </button>
            {showSuperseded && (
              <div className="mt-2 space-y-2 opacity-80">
                {supersededEvidence.map((ev) => renderServerItemCard(ev))}
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
