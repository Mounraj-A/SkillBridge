import { useQuery } from "@tanstack/react-query";
import { CheckSquare, ClipboardCheck, Filter, RefreshCw, ShieldAlert } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { useLowDataMode } from "../../components/lowDataMode";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { mapApiError } from "../../services/errorMapper";
import { useAssessorCandidatesQuery, useChecklistQuery } from "../assessor/api";
import { useAuthStore } from "../auth/store";
import { getAssignmentEvidenceCompleteness, listAssignmentEvidence } from "./api";
import { EvidenceCompletenessMeter } from "./EvidenceCompletenessMeter";
import { EvidenceThumbnail } from "./EvidenceThumbnail";
import { EvidenceSseClient } from "./sseClient";
import { EvidenceRead } from "./types";
import { verificationStatusLabel } from "./verificationLabels";

export function EvidenceVerifyListPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { assignmentId: paramAssignmentId } = useParams<{ assignmentId?: string }>();
  const [searchParams] = useSearchParams();
  const initialCriterionParam = Number(searchParams.get("criterionId") ?? "");

  const token = useAuthStore((s) => s.accessToken);
  const { profile } = useLowDataMode();
  const candidatesQuery = useAssessorCandidatesQuery({ page: 1, page_size: 50 });

  const resolvedAssignmentId = useMemo(() => {
    const parsed = Number(paramAssignmentId);
    if (Number.isInteger(parsed) && parsed > 0) return parsed;
    const qp = Number(searchParams.get("assignmentId"));
    if (Number.isInteger(qp) && qp > 0) return qp;
    const items = candidatesQuery.data?.items ?? [];
    const active = items.find(
      (item) => item.status === "IN_PROGRESS" || item.status === "SUBMITTED_BY_ASSESSOR",
    );
    return active?.assignment_id ?? items[0]?.assignment_id ?? null;
  }, [paramAssignmentId, searchParams, candidatesQuery.data]);

  const [statusFilter, setStatusFilter] = useState<string>("ALL");
  const [criterionFilter, setCriterionFilter] = useState<string>(
    Number.isInteger(initialCriterionParam) && initialCriterionParam > 0
      ? String(initialCriterionParam)
      : "ALL",
  );
  const [showSuperseded, setShowSuperseded] = useState(false);

  const checklistQuery = useChecklistQuery(resolvedAssignmentId ?? 0);
  const completenessQuery = useQuery({
    queryKey: ["evidence-completeness", resolvedAssignmentId],
    enabled: Boolean(resolvedAssignmentId),
    queryFn: ({ signal }) => getAssignmentEvidenceCompleteness(resolvedAssignmentId!, signal),
  });
  const evidenceQuery = useQuery({
    queryKey: ["assignment-evidence", resolvedAssignmentId, profile.evidenceListLimit],
    enabled: Boolean(resolvedAssignmentId),
    queryFn: ({ signal }) =>
      listAssignmentEvidence(resolvedAssignmentId!, {
        limit: profile.evidenceListLimit,
        offset: 0,
        signal,
      }),
  });
  const sseRef = useRef<EvidenceSseClient | null>(null);
  const pollIntervalRef = useRef<number>(profile.ssePollIntervalMs);
  pollIntervalRef.current = profile.ssePollIntervalMs;

  useEffect(() => {
    sseRef.current?.setPollIntervalMs(profile.ssePollIntervalMs);
  }, [profile.ssePollIntervalMs]);

  useEffect(() => {
    if (!token || !resolvedAssignmentId) return;
    const client = new EvidenceSseClient({
      pollIntervalMs: pollIntervalRef.current,
      onStatusEvent: (evt) => {
        if (evt.assignment_id === resolvedAssignmentId) {
          void evidenceQuery.refetch();
          void completenessQuery.refetch();
        }
      },
      onPollTick: () => {
        void evidenceQuery.refetch();
        void completenessQuery.refetch();
      },
    });
    sseRef.current = client;
    client.start();
    return () => {
      client.stop();
      sseRef.current = null;
    };
  }, [token, resolvedAssignmentId, evidenceQuery, completenessQuery]);

  const criterionLabelById = useMemo(() => {
    const map = new Map<number, { code: string; description: string }>();
    for (const task of checklistQuery.data?.tasks ?? []) {
      for (const crit of task.criteria) {
        map.set(crit.id, { code: crit.criterion_code, description: crit.description });
      }
    }
    return map;
  }, [checklistQuery.data]);

  const filteredItems = useMemo(() => {
    const items: EvidenceRead[] = evidenceQuery.data ?? [];
    return items.filter((item) => {
      if (!showSuperseded && item.is_superseded && statusFilter !== "SUPERSEDED") {
        return false;
      }
      if (statusFilter !== "ALL" && item.status !== statusFilter) {
        return false;
      }
      if (criterionFilter !== "ALL" && String(item.criterion_id) !== criterionFilter) {
        return false;
      }
      return true;
    });
  }, [evidenceQuery.data, showSuperseded, statusFilter, criterionFilter]);

  if (candidatesQuery.isLoading && !resolvedAssignmentId) {
    return <LoadingState label={t("assessor.evidence.loadingVerificationList")} />;
  }

  if (!resolvedAssignmentId) {
    return (
      <EmptyState
        title={t("assessor.evidence.noAssignmentForVerifyTitle")}
        description={t("assessor.evidence.noAssignmentForVerifyBody")}
      />
    );
  }

  return (
    <div className="space-y-5">
      <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-2 text-xs font-semibold text-brand-700">
              <Link to={`/assessor/candidates/${resolvedAssignmentId}/checklist`} className="hover:underline">
                ← {t("assessor.evidence.backToChecklist")}
              </Link>
              <span>·</span>
              <Link to={`/assessor/candidates/${resolvedAssignmentId}/evidence`} className="hover:underline">
                {t("assessor.evidence.goToCapture")}
              </Link>
            </div>
            <h1 className="mt-2 flex items-center gap-2 text-2xl font-bold text-slate-900">
              <CheckSquare className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("assessor.evidence.verifyQueueTitle")}</span>
            </h1>
            {checklistQuery.data && (
              <p className="mt-1 text-sm text-slate-600">
                {checklistQuery.data.worker_name} — {checklistQuery.data.qualification_code} (v
                {checklistQuery.data.qualification_version})
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {candidatesQuery.data && candidatesQuery.data.items.length > 1 && (
              <label className="text-xs font-semibold text-slate-700">
                <span className="sr-only">{t("assessor.evidence.selectAssignmentLabel")}</span>
                <select
                  value={String(resolvedAssignmentId)}
                  onChange={(e) => navigate(`/assessor/candidates/${e.target.value}/verify`)}
                  className="min-h-[42px] rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold"
                >
                  {candidatesQuery.data.items.map((cand) => (
                    <option key={cand.assignment_id} value={cand.assignment_id}>
                      #{cand.assignment_id} {cand.worker_name} ({cand.qualification_code})
                    </option>
                  ))}
                </select>
              </label>
            )}
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                void evidenceQuery.refetch();
                void completenessQuery.refetch();
              }}
            >
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
              <span>{t("common.refresh", { defaultValue: "Refresh" })}</span>
            </Button>
          </div>
        </div>

        {completenessQuery.data && (
          <div className="mt-4">
            <EvidenceCompletenessMeter data={completenessQuery.data} compact />
          </div>
        )}

        {/* Filter bar */}
        <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-4">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-700">
            <Filter className="h-4 w-4 text-slate-500" aria-hidden="true" />
            <span>{t("common.filter", { defaultValue: "Filter" })}:</span>
          </div>
          <select
            aria-label={t("assessor.evidence.filterByStatus")}
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium"
          >
            <option value="ALL">{t("assessor.evidence.allStatuses")}</option>
            <option value="PENDING_VERIFICATION">
              {t("assessor.evidence.statusPendingVerification", { defaultValue: "Pending verification" })}
            </option>
            <option value="VERIFIED">
              {t("assessor.evidence.statusVerified", {
                defaultValue: "Accepted as evidence for this criterion",
              })}
            </option>
            <option value="REJECTED">
              {t("assessor.evidence.statusRejected", { defaultValue: "Not accepted" })}
            </option>
            <option value="ADDITIONAL_EVIDENCE_REQUIRED">
              {t("assessor.evidence.statusAdditionalRequired", {
                defaultValue: "More evidence needed",
              })}
            </option>
            <option value="PROCESSING">Processing</option>
            <option value="PROCESSING_FAILED">Processing failed</option>
            <option value="UPLOAD_FAILED">Upload failed</option>
          </select>

          <select
            aria-label={t("assessor.evidence.filterByCriterion")}
            value={criterionFilter}
            onChange={(e) => setCriterionFilter(e.target.value)}
            className="min-h-[40px] max-w-xs rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium"
          >
            <option value="ALL">{t("assessor.evidence.allCriteria")}</option>
            {(checklistQuery.data?.tasks ?? []).flatMap((task) =>
              task.criteria.map((c) => (
                <option key={c.id} value={String(c.id)}>
                  {c.criterion_code} — {c.description.slice(0, 50)}
                </option>
              )),
            )}
          </select>

          <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
            <input
              type="checkbox"
              checked={showSuperseded}
              onChange={(e) => setShowSuperseded(e.target.checked)}
              className="h-4 w-4 rounded border-slate-300"
            />
            <span>{t("assessor.evidence.showSuperseded")}</span>
          </label>
        </div>
      </div>

      {evidenceQuery.isLoading ? (
        <LoadingState label={t("assessor.evidence.loadingVerificationList")} />
      ) : evidenceQuery.isError ? (
        <ErrorState
          title={t("common.errorTitle")}
          message={mapApiError(evidenceQuery.error).message}
          onRetry={() => void evidenceQuery.refetch()}
        />
      ) : filteredItems.length === 0 ? (
        <EmptyState
          title={t("assessor.evidence.noMatchingEvidenceTitle")}
          description={t("assessor.evidence.noMatchingEvidenceBody")}
        />
      ) : (
        <ul className="space-y-3">
          {filteredItems.map((item) => {
            const crit = criterionLabelById.get(item.criterion_id);
            const chip = verificationStatusLabel(item.status, t);
            return (
              <li
                key={item.id}
                className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
              >
                <div className="flex min-w-0 flex-1 items-start gap-3.5">
                  <EvidenceThumbnail
                    evidenceId={item.id}
                    type={item.type}
                    thumbnailCount={item.thumbnail_count}
                    status={item.status}
                  />
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold text-slate-800">
                        {crit?.code ?? `Criterion #${item.criterion_id}`}
                      </span>
                      <StatusChip label={item.type} tone="neutral" />
                      <StatusChip label={chip.label} tone={chip.tone} />
                      <span className="text-[11px] font-semibold text-slate-500">
                        v{item.version}
                      </span>
                    </div>
                    <p className="truncate text-sm font-semibold text-slate-900">
                      {item.original_filename}
                    </p>
                    <p className="text-xs text-slate-600">
                      {new Date(item.captured_at).toLocaleString()} ·{" "}
                      {(item.size_bytes / (1024 * 1024)).toFixed(2)} MB
                      {item.duration_sec ? ` · ${item.duration_sec}s` : ""}
                    </p>
                    {item.quality_flags && item.quality_flags.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 pt-1">
                        {item.quality_flags.map((flag) => (
                          <span
                            key={flag}
                            className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-900"
                          >
                            <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                            {flag}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    to={`/assessor/candidates/${resolvedAssignmentId}/verify/${item.id}`}
                    className="inline-flex min-h-[44px] items-center gap-2 rounded-xl bg-brand-600 px-4 py-2 text-xs font-semibold text-white hover:bg-brand-700"
                  >
                    <ClipboardCheck className="h-4 w-4" aria-hidden="true" />
                    <span>{t("assessor.evidence.reviewAndVerifyBtn")}</span>
                  </Link>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
