import {
  CheckCircle2,
  ClipboardCheck,
  Eye,
  GitCompare,
  Lock,
  Play,
  Scale,
  ShieldAlert,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  type BlindedCriterionItem,
  type ComparisonCriterionRow,
  fetchReviewerEvidencePlaybackUrl,
  useAssessmentComparison,
  useMyReviewerAssignments,
  useOpenQualityDispute,
  usePersonalQualityMetrics,
  useResolveQualityDispute,
  useReviewerChecklist,
  useSaveReviewerCriterion,
  useSubmitReviewerAssignment,
  useWithdrawQualityDispute,
} from "./api";

type TabId = "reviews" | "compare" | "personal";

function statusTone(status: string): "success" | "warning" | "danger" | "neutral" | "info" {
  if (status === "SUBMITTED" || status === "RESOLVED") return "success";
  if (status === "IN_PROGRESS" || status === "OPEN") return "warning";
  if (status === "VOIDED" || status === "EXCLUDED") return "danger";
  return "info";
}

function BlindedReviewWorkspace({
  raId,
  onBack,
}: {
  raId: number;
  onBack: () => void;
}) {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const checklistQuery = useReviewerChecklist(raId);
  const saveMutation = useSaveReviewerCriterion(raId);
  const submitMutation = useSubmitReviewerAssignment(raId);

  const [drafts, setDrafts] = useState<
    Record<number, { score?: string; outcome?: string; note?: string }>
  >({});
  const [playbackMedia, setPlaybackMedia] = useState<{
    evidenceId: number;
    url: string;
    mime: string;
  } | null>(null);
  const [loadingMediaId, setLoadingMediaId] = useState<number | null>(null);

  if (checklistQuery.isLoading) {
    return <LoadingState label={t("common.loading")} />;
  }
  if (checklistQuery.isError || !checklistQuery.data) {
    return (
      <div className="space-y-3">
        <Button variant="secondary" onClick={onBack}>
          {t("quality.actions.backToQueue")}
        </Button>
        <ErrorState
          title={t("quality.errors.loadChecklistFailed")}
          message={mapApiError(checklistQuery.error).message}
          onRetry={() => void checklistQuery.refetch()}
        />
      </div>
    );
  }

  const data = checklistQuery.data;

  const currentVal = (item: BlindedCriterionItem) => {
    const d = drafts[item.criterion_id];
    return {
      score:
        d?.score !== undefined
          ? d.score
          : item.own_score !== null && item.own_score !== undefined
            ? String(item.own_score)
            : "",
      outcome:
        d?.outcome !== undefined
          ? d.outcome
          : item.own_outcome ?? "",
      note: d?.note !== undefined ? d.note : item.own_note ?? "",
    };
  };

  const handleSaveCriterion = async (item: BlindedCriterionItem) => {
    const val = currentVal(item);
    try {
      await saveMutation.mutateAsync({
        criterionId: item.criterion_id,
        payload: {
          score: item.scoring_type === "NUMERIC" && val.score.trim() ? val.score.trim() : null,
          outcome: item.scoring_type !== "NUMERIC" ? val.outcome || null : null,
          note: val.note.trim() || null,
          expected_version: item.own_version || null,
        },
      });
      pushToast({
        variant: "success",
        title: t("quality.reviews.savedToast", { code: item.criterion_code }),
        message: t("quality.reviews.savedToast", { code: item.criterion_code }),
      });
    } catch (err) {
      pushToast({ variant: "error", title: t("common.errorTitle"), message: mapApiError(err).message });
    }
  };

  const handleSubmit = async () => {
    try {
      await submitMutation.mutateAsync();
      setPlaybackMedia(null);
      pushToast({
        variant: "success",
        title: t("quality.reviews.submittedToast"),
        message: t("quality.reviews.submittedToast"),
      });
    } catch (err) {
      pushToast({ variant: "error", title: t("common.errorTitle"), message: mapApiError(err).message });
    }
  };

  const handlePlayEvidence = async (evidenceId: number) => {
    setLoadingMediaId(evidenceId);
    try {
      const res = await fetchReviewerEvidencePlaybackUrl(raId, evidenceId);
      setPlaybackMedia({ evidenceId, url: res.url, mime: res.mime });
    } catch (err) {
      pushToast({ variant: "error", title: t("common.errorTitle"), message: mapApiError(err).message });
    } finally {
      setLoadingMediaId(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <Button variant="secondary" onClick={onBack}>
            {t("quality.actions.backToQueue")}
          </Button>
          <h2 className="mt-2 text-lg font-semibold text-slate-900">
            {data.study_code} · {data.qualification_code} ({data.qualification_version})
          </h2>
          <p className="text-sm text-slate-600">{data.qualification_title}</p>
        </div>
        <div className="flex items-center gap-2">
          <StatusChip label={data.condition} tone={data.condition === "SKILLBRIDGE" ? "info" : "neutral"} />
          <StatusChip label={data.role} tone="neutral" />
          <StatusChip label={data.status} tone={statusTone(data.status)} />
        </div>
      </div>

      <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
        <div className="flex items-start gap-2">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
          <div>
            <p className="font-medium">{t("quality.notices.researchOnlyTitle")}</p>
            <p className="text-xs text-amber-800">{data.official_non_mutation_notice}</p>
          </div>
        </div>
      </div>

      {data.condition === "BASELINE" ? (
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm text-slate-700">
          <p className="font-medium">{t("quality.reviews.baselineModeTitle")}</p>
          <p className="text-xs text-slate-600">{data.baseline_information_notice}</p>
        </div>
      ) : (
        <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Eye className="h-4 w-4 text-sky-600" />
              {t("quality.reviews.verifiedEvidenceTitle")}
            </h3>
            {data.read_only && (
              <span className="inline-flex items-center gap-1 text-xs font-medium text-slate-500">
                <Lock className="h-3.5 w-3.5" />
                {t("quality.reviews.evidenceClosed")}
              </span>
            )}
          </div>
          {data.verified_evidence.length === 0 ? (
            <p className="mt-2 text-xs text-slate-500">
              {data.read_only
                ? t("quality.reviews.evidenceEndedAfterSubmit")
                : t("quality.reviews.noVerifiedEvidence")}
            </p>
          ) : (
            <div className="mt-3 grid gap-2 sm:grid-cols-2">
              {data.verified_evidence.map((ev) => (
                <div
                  key={ev.id}
                  className="flex flex-col justify-between rounded border border-slate-200 p-2.5 text-xs"
                >
                  <div>
                    <div className="flex items-center justify-between font-medium text-slate-800">
                      <span>
                        {ev.type} #{ev.id}
                      </span>
                      {ev.duration_sec !== null && <span>{ev.duration_sec}s</span>}
                    </div>
                    {ev.segments.length > 0 && (
                      <ul className="mt-1 space-y-0.5 text-slate-600">
                        {ev.segments.map((seg) => (
                          <li key={seg.id}>
                            {seg.start_sec}s–{seg.end_sec}s: {seg.label ?? "Segment"}
                          </li>
                        ))}
                      </ul>
                    )}
                    {ev.integrity_flags && ev.integrity_flags.length > 0 && (
                      <div className="mt-2 rounded border border-amber-200 bg-amber-50 p-2 text-[11px] text-amber-950">
                        <p className="font-semibold">
                          {t("assessor.evidence.integritySignalsHeading", {
                            defaultValue: "Worth a second look (Advisory)",
                          })}
                        </p>
                        {ev.integrity_flags.map((fl) => (
                          <p key={fl.id} className="mt-0.5">
                            {fl.flag_type}: {fl.explanation}
                          </p>
                        ))}
                      </div>
                    )}
                  </div>
                  <Button
                    variant="secondary"
                    className="mt-2"
                    disabled={!ev.playback_available || loadingMediaId === ev.id}
                    onClick={() => void handlePlayEvidence(ev.id)}
                  >
                    <Play className="mr-1 h-3.5 w-3.5" />
                    {t("quality.reviews.playPlaybackCopy")}
                  </Button>
                </div>
              ))}
            </div>
          )}

          {playbackMedia && (
            <div className="mt-3 rounded border border-sky-200 bg-sky-50 p-3">
              <div className="mb-2 flex items-center justify-between text-xs font-medium text-sky-900">
                <span>
                  {t("quality.reviews.playbackStreaming", { id: playbackMedia.evidenceId })}
                </span>
                <button
                  type="button"
                  className="text-sky-700 underline"
                  onClick={() => setPlaybackMedia(null)}
                >
                  {t("common.close")}
                </button>
              </div>
              {playbackMedia.mime.startsWith("audio/") ? (
                <audio controls src={playbackMedia.url} className="w-full" />
              ) : playbackMedia.mime.startsWith("image/") ? (
                <img
                  src={playbackMedia.url}
                  alt={`Evidence ${playbackMedia.evidenceId}`}
                  className="max-h-72 rounded border"
                />
              ) : (
                <video controls src={playbackMedia.url} className="max-h-80 w-full rounded bg-black" />
              )}
            </div>
          )}
        </div>
      )}

      <div className="space-y-3">
        {data.criteria.map((item) => {
          const val = currentVal(item);
          return (
            <div
              key={item.criterion_id}
              className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <span className="text-xs font-medium text-sky-700">
                    {item.nos_code} · {item.criterion_code}
                  </span>
                  <p className="text-sm font-medium text-slate-900">{item.description}</p>
                </div>
                <StatusChip label={item.scoring_type} tone="neutral" />
              </div>

              {item.rubric_levels && item.rubric_levels.length > 0 && (
                <div className="mt-2 rounded bg-slate-50 p-2.5 text-xs">
                  <p className="font-semibold text-slate-700">
                    {item.rubric_title ?? t("quality.reviews.rubricTitle")}
                  </p>
                  <div className="mt-1 grid gap-1.5 sm:grid-cols-2">
                    {item.rubric_levels.map((lvl) => (
                      <div key={`${item.criterion_id}-${lvl.sort_order}`} className="rounded border border-slate-200 bg-white p-1.5">
                        <span className="font-medium text-slate-900">
                          {lvl.label} (
                          {lvl.score_value !== null ? lvl.score_value : lvl.outcome_value})
                        </span>
                        <p className="text-slate-600">{lvl.description}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div className="mt-3 grid gap-3 sm:grid-cols-3">
                {item.scoring_type === "NUMERIC" ? (
                  <div>
                    <label className="block text-xs font-medium text-slate-700">
                      {t("quality.reviews.scoreLabel")}{" "}
                      {item.max_score ? `(max ${item.max_score})` : ""}
                    </label>
                    <input
                      type="number"
                      step="0.01"
                      disabled={data.read_only}
                      value={val.score}
                      onChange={(e) =>
                        setDrafts((prev) => ({
                          ...prev,
                          [item.criterion_id]: { ...prev[item.criterion_id], score: e.target.value },
                        }))
                      }
                      className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm"
                    />
                  </div>
                ) : (
                  <div>
                    <label className="block text-xs font-medium text-slate-700">
                      {t("quality.reviews.outcomeLabel")}
                    </label>
                    <select
                      disabled={data.read_only}
                      value={val.outcome}
                      onChange={(e) =>
                        setDrafts((prev) => ({
                          ...prev,
                          [item.criterion_id]: {
                            ...prev[item.criterion_id],
                            outcome: e.target.value,
                          },
                        }))
                      }
                      className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm"
                    >
                      <option value="">--</option>
                      {(item.allowed_outcomes ?? ["PASS", "FAIL"]).map((opt) => (
                        <option key={opt} value={opt}>
                          {opt}
                        </option>
                      ))}
                      <option value="NOT_ASSESSED">NOT_ASSESSED</option>
                    </select>
                  </div>
                )}
                <div className="sm:col-span-2">
                  <label className="block text-xs font-medium text-slate-700">
                    {t("quality.reviews.noteLabel")}
                  </label>
                  <div className="mt-1 flex gap-2">
                    <input
                      type="text"
                      disabled={data.read_only}
                      value={val.note}
                      onChange={(e) =>
                        setDrafts((prev) => ({
                          ...prev,
                          [item.criterion_id]: { ...prev[item.criterion_id], note: e.target.value },
                        }))
                      }
                      className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm"
                    />
                    {!data.read_only && (
                      <Button
                        variant="secondary"
                        disabled={saveMutation.isPending}
                        onClick={() => void handleSaveCriterion(item)}
                      >
                        {t("common.save")}
                      </Button>
                    )}
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {!data.read_only && (
        <div className="flex justify-end">
          <Button
            variant="primary"
            disabled={submitMutation.isPending}
            onClick={() => void handleSubmit()}
          >
            <CheckCircle2 className="mr-1.5 h-4 w-4" />
            {t("quality.actions.submitBlindedReview")}
          </Button>
        </div>
      )}
    </div>
  );
}

function ComparisonTab({ initialAssignmentId }: { initialAssignmentId: number | null }) {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const [assnInput, setAssnInput] = useState(
    initialAssignmentId ? String(initialAssignmentId) : "",
  );
  const [selectedAssnId, setSelectedAssnId] = useState<number | null>(initialAssignmentId);

  const compQuery = useAssessmentComparison(selectedAssnId);
  const openDispute = useOpenQualityDispute(selectedAssnId ?? 0);
  const resolveDispute = useResolveQualityDispute(selectedAssnId ?? 0);
  const withdrawDispute = useWithdrawQualityDispute(selectedAssnId ?? 0);

  const [disputeNotes, setDisputeNotes] = useState<Record<number, string>>({});
  const [resolveNoteById, setResolveNoteById] = useState<Record<number, string>>({});
  const [resolveValById, setResolveValById] = useState<Record<number, string>>({});

  const handleOpenDispute = async (row: ComparisonCriterionRow) => {
    if (!selectedAssnId) return;
    try {
      await openDispute.mutateAsync({
        assignment_id: selectedAssnId,
        criterion_id: row.criterion_id,
        note: disputeNotes[row.criterion_id]?.trim() || undefined,
      });
      pushToast({
        variant: "success",
        title: t("quality.disputes.openedToast"),
        message: t("quality.disputes.openedToast"),
      });
    } catch (err) {
      pushToast({ variant: "error", title: t("common.errorTitle"), message: mapApiError(err).message });
    }
  };

  const handleResolveDispute = async (row: ComparisonCriterionRow, disputeId: number) => {
    const resNote = resolveNoteById[disputeId]?.trim();
    const resVal = resolveValById[disputeId]?.trim();
    if (!resNote || resNote.length < 3) {
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: t("quality.disputes.noteRequired"),
      });
      return;
    }
    try {
      await resolveDispute.mutateAsync({
        disputeId,
        payload: {
          resolution_note: resNote,
          score: row.scoring_type === "NUMERIC" ? resVal || null : null,
          outcome: row.scoring_type !== "NUMERIC" ? resVal || null : null,
        },
      });
      pushToast({
        variant: "success",
        title: t("quality.disputes.resolvedToast"),
        message: t("quality.disputes.resolvedToast"),
      });
    } catch (err) {
      pushToast({ variant: "error", title: t("common.errorTitle"), message: mapApiError(err).message });
    }
  };

  const handleWithdrawDispute = async (disputeId: number) => {
    try {
      await withdrawDispute.mutateAsync({ disputeId, reason: "Withdrawn via UI" });
      pushToast({
        variant: "success",
        title: t("quality.disputes.withdrawnToast"),
        message: t("quality.disputes.withdrawnToast"),
      });
    } catch (err) {
      pushToast({ variant: "error", title: t("common.errorTitle"), message: mapApiError(err).message });
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-2 rounded-lg border border-slate-200 bg-white p-3">
        <div>
          <label className="block text-xs font-medium text-slate-700">
            {t("quality.compare.assignmentIdLabel")}
          </label>
          <input
            type="number"
            min={1}
            value={assnInput}
            onChange={(e) => setAssnInput(e.target.value)}
            placeholder="e.g. 12"
            className="mt-1 rounded border border-slate-300 px-2.5 py-1.5 text-sm"
          />
        </div>
        <Button
          variant="primary"
          onClick={() => {
            const parsed = Number(assnInput);
            if (Number.isInteger(parsed) && parsed > 0) {
              setSelectedAssnId(parsed);
            }
          }}
        >
          {t("quality.compare.loadBtn")}
        </Button>
      </div>

      {!selectedAssnId ? (
        <EmptyState
          title={t("quality.compare.emptyTitle")}
          description={t("quality.compare.emptyDesc")}
        />
      ) : compQuery.isLoading ? (
        <LoadingState label={t("common.loading")} />
      ) : compQuery.isError ? (
        <ErrorState
          title={t("quality.compare.unavailableTitle")}
          message={mapApiError(compQuery.error).message}
          onRetry={() => void compQuery.refetch()}
        />
      ) : compQuery.data ? (
        <div className="space-y-3">
          <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
            <p className="font-semibold">{compQuery.data.official_non_mutation_notice}</p>
            <p className="mt-0.5 text-amber-800">{compQuery.data.metrics_before_discussion_notice}</p>
          </div>
          <div className="text-sm font-semibold text-slate-900">
            {compQuery.data.study_code} · {compQuery.data.qualification_code} (
            {compQuery.data.qualification_version})
          </div>
          {compQuery.data.criteria.map((row) => (
            <div
              key={row.criterion_id}
              className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="text-xs font-medium text-sky-700">
                    {row.nos_code} · {row.criterion_code}
                  </span>
                  <p className="text-sm font-medium text-slate-900">{row.description}</p>
                </div>
                <StatusChip
                  label={row.differs ? t("quality.compare.differsBadge") : t("quality.compare.agreedBadge")}
                  tone={row.differs ? "warning" : "success"}
                />
              </div>

              <div className="mt-2 grid gap-2 sm:grid-cols-3">
                {row.entries.map((e, idx) => (
                  <div
                    key={`${row.criterion_id}-${idx}`}
                    className="rounded border border-slate-200 bg-slate-50 p-2 text-xs"
                  >
                    <p className="font-semibold text-slate-800">
                      {e.rater_pseudo_code} ({e.rater_role})
                    </p>
                    <p className="mt-0.5 text-slate-900">
                      {e.score !== null ? `Score: ${e.score}` : `Outcome: ${e.outcome ?? "—"}`}
                    </p>
                    {e.note && <p className="mt-0.5 text-slate-600">{e.note}</p>}
                  </div>
                ))}
              </div>

              <div className="mt-3 space-y-2 border-t border-slate-100 pt-2">
                {row.disputes.map((d) => (
                  <div
                    key={d.id}
                    className="rounded border border-slate-200 bg-slate-50 p-2.5 text-xs"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-semibold">Dispute #{d.id}</span>
                      <StatusChip label={d.status} tone={statusTone(d.status)} />
                    </div>
                    {d.resolution_note && <p className="mt-1 text-slate-700">{d.resolution_note}</p>}
                    {d.status === "OPEN" && (
                      <div className="mt-2 flex flex-wrap gap-2">
                        <input
                          type="text"
                          placeholder={t("quality.disputes.valuePlaceholder")}
                          value={resolveValById[d.id] ?? ""}
                          onChange={(e) =>
                            setResolveValById((p) => ({ ...p, [d.id]: e.target.value }))
                          }
                          className="rounded border border-slate-300 px-2 py-1 text-xs"
                        />
                        <input
                          type="text"
                          placeholder={t("quality.disputes.notePlaceholder")}
                          value={resolveNoteById[d.id] ?? ""}
                          onChange={(e) =>
                            setResolveNoteById((p) => ({ ...p, [d.id]: e.target.value }))
                          }
                          className="min-w-[200px] flex-1 rounded border border-slate-300 px-2 py-1 text-xs"
                        />
                        <Button
                          variant="primary"
                          onClick={() => void handleResolveDispute(row, d.id)}
                        >
                          {t("quality.disputes.resolveBtn")}
                        </Button>
                        <Button
                          variant="secondary"
                          onClick={() => void handleWithdrawDispute(d.id)}
                        >
                          {t("quality.disputes.withdrawBtn")}
                        </Button>
                      </div>
                    )}
                  </div>
                ))}

                {!row.disputes.some((d) => d.status === "OPEN") && (
                  <div className="flex flex-wrap gap-2">
                    <input
                      type="text"
                      placeholder={t("quality.disputes.openNotePlaceholder")}
                      value={disputeNotes[row.criterion_id] ?? ""}
                      onChange={(e) =>
                        setDisputeNotes((p) => ({
                          ...p,
                          [row.criterion_id]: e.target.value,
                        }))
                      }
                      className="flex-1 rounded border border-slate-300 px-2.5 py-1 text-xs"
                    />
                    <Button
                      variant="secondary"
                      onClick={() => void handleOpenDispute(row)}
                    >
                      {t("quality.disputes.openBtn")}
                    </Button>
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function PersonalMetricsTab() {
  const { t } = useTranslation();
  const q = usePersonalQualityMetrics();

  if (q.isLoading) return <LoadingState label={t("common.loading")} />;
  if (q.isError || !q.data) {
    return (
      <ErrorState
        title={t("quality.personal.errorTitle")}
        message={mapApiError(q.error).message}
        onRetry={() => void q.refetch()}
      />
    );
  }

  const data = q.data;
  if (!data.visible) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-center shadow-sm">
        <Scale className="mx-auto h-8 w-8 text-slate-400" />
        <h3 className="mt-2 text-base font-semibold text-slate-900">
          {t("quality.personal.thresholdTitle")}
        </h3>
        <p className="mt-1 text-sm text-slate-600">{data.notice}</p>
        <p className="mt-2 text-xs font-medium text-slate-500">
          {t("quality.personal.progressLabel", {
            count: data.items_count,
            min: data.min_required,
          })}
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="rounded-lg border border-sky-200 bg-sky-50 p-3 text-xs text-sky-900">
        {data.notice} ({data.items_count} items)
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        {data.buckets.map((b) => (
          <div
            key={b.scoring_type}
            className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm"
          >
            <div className="flex items-center justify-between">
              <h4 className="font-semibold text-slate-900">{b.scoring_type}</h4>
              <span className="text-xs text-slate-500">
                n={b.n_items} ({b.n_assessments} assessments)
              </span>
            </div>
            <div className="mt-2 space-y-1 text-xs text-slate-700">
              {b.metrics.map((m) => (
                <div key={m.metric} className="flex justify-between">
                  <span>{m.metric}</span>
                  <span className="font-mono font-medium">
                    {m.value ?? "N/A"}{" "}
                    {m.ci_low !== null && m.ci_high !== null
                      ? `[${m.ci_low}, ${m.ci_high}]`
                      : ""}
                  </span>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function AssessorConsistencyPage() {
  const { t } = useTranslation();
  const [tab, setTab] = useState<TabId>("reviews");
  const [selectedRaId, setSelectedRaId] = useState<number | null>(null);
  const [compareAssnId, setCompareAssnId] = useState<number | null>(null);

  const queueQuery = useMyReviewerAssignments();

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">{t("quality.assessorPage.title")}</h1>
        <p className="mt-1 text-sm text-slate-600">{t("quality.assessorPage.subtitle")}</p>
      </div>

      <div className="flex flex-wrap gap-2 border-b border-slate-200 pb-2">
        <Button
          variant={tab === "reviews" ? "primary" : "secondary"}
          onClick={() => setTab("reviews")}
        >
          <ClipboardCheck className="mr-1.5 h-4 w-4" />
          {t("quality.tabs.reviews")}
        </Button>
        <Button
          variant={tab === "compare" ? "primary" : "secondary"}
          onClick={() => setTab("compare")}
        >
          <GitCompare className="mr-1.5 h-4 w-4" />
          {t("quality.tabs.compare")}
        </Button>
        <Button
          variant={tab === "personal" ? "primary" : "secondary"}
          onClick={() => setTab("personal")}
        >
          <Scale className="mr-1.5 h-4 w-4" />
          {t("quality.tabs.personal")}
        </Button>
      </div>

      {tab === "reviews" &&
        (selectedRaId ? (
          <BlindedReviewWorkspace raId={selectedRaId} onBack={() => setSelectedRaId(null)} />
        ) : queueQuery.isLoading ? (
          <LoadingState label={t("common.loading")} />
        ) : queueQuery.isError ? (
          <ErrorState
            title={t("quality.errors.loadQueueFailed")}
            message={mapApiError(queueQuery.error).message}
            onRetry={() => void queueQuery.refetch()}
          />
        ) : !queueQuery.data || queueQuery.data.length === 0 ? (
          <EmptyState
            title={t("quality.reviews.emptyTitle")}
            description={t("quality.reviews.emptyDesc")}
          />
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {queueQuery.data.map((ra) => (
              <div
                key={ra.reviewer_assignment_id}
                className="flex flex-col justify-between rounded-lg border border-slate-200 bg-white p-4 shadow-sm"
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-slate-900">{ra.study_code}</span>
                    <div className="flex gap-1.5">
                      <StatusChip label={ra.condition} tone={ra.condition === "SKILLBRIDGE" ? "info" : "neutral"} />
                      <StatusChip label={ra.status} tone={statusTone(ra.status)} />
                    </div>
                  </div>
                  <p className="mt-1 text-sm text-slate-700">
                    {ra.qualification_code} · {ra.qualification_title} ({ra.qualification_version})
                  </p>
                  <p className="mt-1 text-xs text-slate-500">
                    {ra.scored_criteria} / {ra.total_criteria} {t("quality.reviews.criteriaScored")}
                  </p>
                </div>
                <div className="mt-3 flex gap-2">
                  <Button
                    variant="primary"
                    disabled={ra.status === "VOIDED" || ra.status === "EXCLUDED"}
                    onClick={() => setSelectedRaId(ra.reviewer_assignment_id)}
                  >
                    {ra.status === "SUBMITTED"
                      ? t("quality.actions.viewSubmitted")
                      : t("quality.actions.openReview")}
                  </Button>
                  {ra.status === "SUBMITTED" && (
                    <Button
                      variant="secondary"
                      onClick={() => {
                        setCompareAssnId(ra.assignment_id);
                        setTab("compare");
                      }}
                    >
                      {t("quality.actions.compare")}
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        ))}

      {tab === "compare" && <ComparisonTab initialAssignmentId={compareAssnId} />}
      {tab === "personal" && <PersonalMetricsTab />}
    </div>
  );
}
