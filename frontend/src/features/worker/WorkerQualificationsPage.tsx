import {
  AlertTriangle,
  Award,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  GitCompare,
  Info,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { ChipTone, StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  MatchBand,
  QualificationChoiceStatus,
  QualificationMatchItem,
  useChooseQualificationMutation,
  useConsentsQuery,
  useLatestQualificationMatchesQuery,
  useRequestQualificationReviewMutation,
  useRunQualificationMatchMutation,
  useWorkerQualificationChoiceQuery,
  useWorkerQualificationDetailQuery,
  useWorkerSkillsQuery,
} from "./api";

function bandTone(band: MatchBand): ChipTone {
  if (band === "STRONG") return "success";
  if (band === "PARTIAL") return "warning";
  return "neutral";
}

function choiceTone(status: QualificationChoiceStatus): ChipTone {
  if (status === "CONFIRMED_BY_ASSESSOR") return "success";
  if (status === "REJECTED_BY_ASSESSOR") return "danger";
  if (status === "REVIEW_REQUESTED") return "info";
  return "warning";
}

function QualificationDetailPanel({
  qualificationId,
}: {
  qualificationId: number;
}) {
  const { t } = useTranslation();
  const detailQuery = useWorkerQualificationDetailQuery(qualificationId);

  if (detailQuery.isLoading) {
    return <p className="mt-3 text-sm text-slate-600">{t("common.loading")}</p>;
  }
  if (detailQuery.error || !detailQuery.data) {
    return (
      <p className="mt-3 text-sm text-rose-700">{t("worker.qualifications.detailLoadError")}</p>
    );
  }

  const detail = detailQuery.data;
  const activeVer = detail.active_version;

  return (
    <div className="mt-4 space-y-3 rounded-xl border border-slate-200 bg-white p-4">
      {activeVer.packs.length > 0 && (
        <div>
          <p className="text-xs font-bold uppercase tracking-wide text-slate-500">
            {t("worker.qualifications.qpTitle")}
          </p>
          <ul className="mt-1 space-y-1 text-sm text-slate-800">
            {activeVer.packs.map((pack) => (
              <li key={pack.id}>
                <span className="font-mono text-xs font-bold text-slate-600">{pack.qp_code}</span>{" "}
                — {pack.title}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div>
        <p className="text-xs font-bold uppercase tracking-wide text-slate-500">
          {t("worker.qualifications.nosAndCriteria")}
        </p>
        <div className="mt-2 space-y-2.5">
          {activeVer.nos_items.map((nos) => (
            <div key={nos.id} className="rounded-lg border border-slate-100 bg-slate-50 p-3">
              <p className="text-sm font-bold text-slate-900">
                {nos.nos_code}: {nos.title}
              </p>
              {nos.description && (
                <p className="mt-0.5 text-xs text-slate-600">{nos.description}</p>
              )}
              <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-700">
                {nos.criteria.map((crit) => (
                  <li key={crit.id}>
                    <span className="font-mono font-semibold">{crit.criterion_code}:</span>{" "}
                    {crit.description}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export function WorkerQualificationsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const consentsQuery = useConsentsQuery();
  const skillsQuery = useWorkerSkillsQuery();
  const matchesQuery = useLatestQualificationMatchesQuery();
  const choiceQuery = useWorkerQualificationChoiceQuery();

  const runMatchMutation = useRunQualificationMatchMutation();
  const chooseMutation = useChooseQualificationMutation();
  const reviewMutation = useRequestQualificationReviewMutation();

  const [detailQualId, setDetailQualId] = useState<number | null>(null);
  const [compareIds, setCompareIds] = useState<number[]>([]);
  const [choiceNote, setChoiceNote] = useState("");

  if (
    consentsQuery.isLoading ||
    skillsQuery.isLoading ||
    matchesQuery.isLoading ||
    choiceQuery.isLoading
  ) {
    return <LoadingState />;
  }

  const firstError =
    consentsQuery.error ?? skillsQuery.error ?? matchesQuery.error ?? choiceQuery.error;
  if (firstError) {
    const mapped = mapApiError(firstError);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => {
          void consentsQuery.refetch();
          void skillsQuery.refetch();
          void matchesQuery.refetch();
          void choiceQuery.refetch();
        }}
      />
    );
  }

  const hasAiConsent = consentsQuery.data?.current?.AI?.granted === true;
  const confirmedSkills = (skillsQuery.data ?? []).filter((s) => s.status === "CONFIRMED");
  const matchData = matchesQuery.data;
  const suggestions = matchData?.suggestions ?? [];
  const currentChoice = choiceQuery.data ?? null;

  const isChoiceLockedByReview = currentChoice?.status === "CONFIRMED_BY_ASSESSOR";

  const showErrorToast = (err: unknown) => {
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

  const handleRunMatch = async (force: boolean) => {
    try {
      const res = await runMatchMutation.mutateAsync(force);
      pushToast({
        variant: "success",
        title: t("worker.qualifications.title"),
        message: res.message,
      });
    } catch (err) {
      showErrorToast(err);
    }
  };

  const handleChoose = async (item: QualificationMatchItem) => {
    try {
      await chooseMutation.mutateAsync({
        qualification_version_id: item.qualification_version_id,
        match_id: item.id,
        note: choiceNote.trim() || undefined,
      });
      pushToast({
        variant: "success",
        title: item.qualification_code,
        message: t("worker.qualifications.chosenSuccess", { code: item.qualification_code }),
      });
    } catch (err) {
      showErrorToast(err);
    }
  };

  const handleRequestReview = async () => {
    try {
      await reviewMutation.mutateAsync(choiceNote.trim() || undefined);
      pushToast({
        variant: "success",
        title: t("worker.qualifications.title"),
        message: t("worker.qualifications.reviewRequestedSuccess"),
      });
    } catch (err) {
      showErrorToast(err);
    }
  };

  const toggleCompare = (versionId: number) => {
    setCompareIds((prev) => {
      if (prev.includes(versionId)) {
        return prev.filter((id) => id !== versionId);
      }
      if (prev.length >= 2) {
        return [prev[1], versionId];
      }
      return [...prev, versionId];
    });
  };

  const comparedItems = suggestions.filter((s) =>
    compareIds.includes(s.qualification_version_id),
  );

  return (
    <div className="space-y-6">
      {/* Mandatory human-review disclaimer banner */}
      <div
        role="status"
        className="flex items-start gap-3 rounded-2xl border border-blue-200 bg-blue-50 p-4 text-sm font-semibold text-blue-950"
      >
        <Info className="mt-0.5 h-5 w-5 shrink-0 text-blue-700" aria-hidden="true" />
        <span>{t("worker.qualifications.disclaimer")}</span>
      </div>

      {/* Header & Match Trigger */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <Award className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("worker.qualifications.title")}</span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">{t("worker.qualifications.subtitle")}</p>
          </div>

          {hasAiConsent && confirmedSkills.length > 0 && (
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="primary"
                disabled={runMatchMutation.isPending}
                onClick={() => void handleRunMatch(false)}
              >
                <Sparkles className="h-4 w-4" aria-hidden="true" />
                <span>{t("worker.qualifications.findSuggestionsBtn")}</span>
              </Button>
              {matchData?.reused_cached_run && (
                <Button
                  type="button"
                  variant="secondary"
                  disabled={runMatchMutation.isPending}
                  onClick={() => void handleRunMatch(true)}
                >
                  <RefreshCw className="h-4 w-4" aria-hidden="true" />
                  <span>{t("worker.qualifications.runAgainBtn")}</span>
                </Button>
              )}
            </div>
          )}
        </div>

        {!hasAiConsent && (
          <div
            role="alert"
            className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950"
          >
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-5 w-5 shrink-0 text-amber-700" aria-hidden="true" />
              <span>{t("worker.qualifications.aiConsentRequired")}</span>
            </div>
            <Link
              to="/worker/profile#consents"
              className="inline-flex min-h-[44px] items-center rounded-xl bg-amber-700 px-4 py-2 text-sm font-semibold text-white hover:bg-amber-800"
            >
              {t("worker.skills.goToConsents")}
            </Link>
          </div>
        )}

        {hasAiConsent && confirmedSkills.length === 0 && (
          <div
            role="alert"
            className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950"
          >
            <span>{t("worker.qualifications.noConfirmedSkills")}</span>
            <Link
              to="/worker/skills"
              className="inline-flex min-h-[44px] items-center rounded-xl bg-amber-700 px-4 py-2 text-sm font-semibold text-white hover:bg-amber-800"
            >
              {t("worker.dashboard.reviewSkills")}
            </Link>
          </div>
        )}

        {matchData?.reused_cached_run && suggestions.length > 0 && (
          <p className="mt-3 text-xs text-slate-600">{matchData.message}</p>
        )}
      </section>

      {/* Current Qualification Choice Status */}
      {currentChoice && (
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-lg font-bold text-slate-900">
                  {t("worker.qualifications.currentChoiceTitle")}
                </h2>
                <StatusChip
                  label={t(`worker.qualifications.choiceStatus.${currentChoice.status}`)}
                  tone={choiceTone(currentChoice.status)}
                />
                {currentChoice.is_illustrative && (
                  <StatusChip label={t("worker.qualifications.illustrativeBadge")} tone="warning" />
                )}
              </div>
              <p className="mt-1 text-sm text-slate-700">
                <span className="font-mono font-semibold">{currentChoice.qualification_code}</span>{" "}
                — {currentChoice.qualification_title} (v{currentChoice.version})
              </p>
            </div>
          </div>

          {!currentChoice.chosen_version_is_active && (
            <div
              role="alert"
              className="mt-4 flex items-start gap-2 rounded-xl border border-rose-300 bg-rose-50 p-3 text-sm font-medium text-rose-900"
            >
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
              <span>{t("worker.qualifications.chosenVersionInactive")}</span>
            </div>
          )}

          {currentChoice.status === "CONFIRMED_BY_ASSESSOR" && (
            <div className="mt-4 rounded-xl border border-emerald-200 bg-emerald-50 p-3.5 text-sm text-emerald-950">
              <p className="font-semibold">{t("worker.qualifications.confirmedBannerTitle")}</p>
              {currentChoice.assessor_review_note && (
                <p className="mt-1 text-xs">{currentChoice.assessor_review_note}</p>
              )}
            </div>
          )}

          {currentChoice.status === "REJECTED_BY_ASSESSOR" && (
            <div
              role="alert"
              className="mt-4 rounded-xl border border-rose-300 bg-rose-50 p-3.5 text-sm text-rose-950"
            >
              <p className="font-semibold">{t("worker.qualifications.mismatchBannerTitle")}</p>
              {currentChoice.assessor_review_note && (
                <p className="mt-1 text-xs font-medium">
                  {t("worker.qualifications.assessorReasonLabel")}{" "}
                  {currentChoice.assessor_review_note}
                </p>
              )}
              <p className="mt-1 text-xs">{t("worker.qualifications.mismatchNextStep")}</p>
            </div>
          )}

          {currentChoice.status !== "REJECTED_BY_ASSESSOR" &&
            currentChoice.status !== "CONFIRMED_BY_ASSESSOR" &&
            currentChoice.info_requested_at && (
              <div
                role="status"
                className="mt-4 rounded-xl border border-blue-200 bg-blue-50 p-3.5 text-sm text-blue-950"
              >
                <p className="font-semibold">{t("worker.qualifications.moreInfoBannerTitle")}</p>
                {currentChoice.assessor_review_note && (
                  <p className="mt-1 text-xs">{currentChoice.assessor_review_note}</p>
                )}
              </div>
            )}

          {(currentChoice.status === "CHOSEN" ||
            (currentChoice.status === "REVIEW_REQUESTED" &&
              Boolean(currentChoice.info_requested_at))) &&
            currentChoice.chosen_version_is_active && (
            <div className="mt-4 space-y-3 border-t border-slate-100 pt-4">
              <div>
                <label
                  htmlFor="worker-choice-note"
                  className="mb-1 block text-xs font-semibold text-slate-700"
                >
                  {t("worker.qualifications.noteLabel")}
                </label>
                <input
                  id="worker-choice-note"
                  type="text"
                  value={choiceNote}
                  onChange={(e) => setChoiceNote(e.target.value)}
                  placeholder={t("worker.qualifications.notePlaceholder")}
                  className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3.5 py-2 text-sm"
                />
              </div>
              <Button
                type="button"
                variant="primary"
                disabled={reviewMutation.isPending}
                onClick={() => void handleRequestReview()}
              >
                <Send className="h-4 w-4" aria-hidden="true" />
                <span>{t("worker.qualifications.requestReviewBtn")}</span>
              </Button>
            </div>
          )}
        </section>
      )}

      {/* Side-by-Side Comparison Panel */}
      {comparedItems.length === 2 && (
        <section className="rounded-2xl border border-brand-200 bg-brand-50/40 p-6 shadow-sm">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-lg font-bold text-slate-900">
              <GitCompare className="h-5 w-5 text-brand-700" aria-hidden="true" />
              <span>{t("worker.qualifications.compareTitle")}</span>
            </h2>
            <Button type="button" variant="ghost" onClick={() => setCompareIds([])}>
              {t("worker.qualifications.clearCompare")}
            </Button>
          </div>
          <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50 text-xs font-bold uppercase text-slate-700">
                <tr>
                  <th className="px-4 py-2.5">{t("worker.qualifications.compareField")}</th>
                  <th className="px-4 py-2.5">{comparedItems[0].qualification_code}</th>
                  <th className="px-4 py-2.5">{comparedItems[1].qualification_code}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                <tr>
                  <td className="px-4 py-2 font-semibold">{t("worker.qualifications.colTitle")}</td>
                  <td className="px-4 py-2">{comparedItems[0].qualification_title}</td>
                  <td className="px-4 py-2">{comparedItems[1].qualification_title}</td>
                </tr>
                <tr>
                  <td className="px-4 py-2 font-semibold">{t("worker.qualifications.colBand")}</td>
                  <td className="px-4 py-2">
                    {comparedItems[0].band} ({comparedItems[0].score.toFixed(2)})
                  </td>
                  <td className="px-4 py-2">
                    {comparedItems[1].band} ({comparedItems[1].score.toFixed(2)})
                  </td>
                </tr>
                <tr>
                  <td className="px-4 py-2 font-semibold">
                    {t("worker.qualifications.colMatchedNos")}
                  </td>
                  <td className="px-4 py-2">{comparedItems[0].matched_nos.length}</td>
                  <td className="px-4 py-2">{comparedItems[1].matched_nos.length}</td>
                </tr>
                <tr>
                  <td className="px-4 py-2 font-semibold">
                    {t("worker.qualifications.colUnmatchedNos")}
                  </td>
                  <td className="px-4 py-2">{comparedItems[0].unmatched_nos.length}</td>
                  <td className="px-4 py-2">{comparedItems[1].unmatched_nos.length}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Empty vs Suggestion Cards */}
      {suggestions.length === 0 ? (
        <EmptyState
          description={
            confirmedSkills.length === 0
              ? t("worker.qualifications.emptyNeedSkills")
              : t("worker.qualifications.emptyNoMatches")
          }
        />
      ) : (
        <div className="space-y-4">
          {matchData?.no_strong_match && (
            <div
              role="status"
              className="rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm font-medium text-amber-950"
            >
              {t("worker.qualifications.noStrongMatchBanner")}
            </div>
          )}

          {suggestions.map((item) => {
            const isChosen =
              currentChoice?.qualification_version_id === item.qualification_version_id;
            const isExpanded = detailQualId === item.qualification_id;
            const isCompared = compareIds.includes(item.qualification_version_id);

            return (
              <article
                key={item.id}
                className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-lg bg-slate-100 px-2.5 py-0.5 font-mono text-xs font-bold text-slate-700">
                        {item.qualification_code}
                      </span>
                      <StatusChip
                        label={`${t(`worker.qualifications.bands.${item.band}`)} (${item.score.toFixed(2)})`}
                        tone={bandTone(item.band)}
                      />
                      {item.is_illustrative && (
                        <StatusChip
                          label={t("worker.qualifications.illustrativeBadge")}
                          tone="warning"
                        />
                      )}
                      {isChosen && (
                        <StatusChip
                          label={t("worker.qualifications.selectedChip")}
                          tone="info"
                        />
                      )}
                    </div>
                    <h2 className="mt-2 text-lg font-bold text-slate-900">
                      {item.qualification_title}
                    </h2>
                    <p className="mt-1 text-xs text-slate-600">
                      {item.sector} • {t("worker.qualifications.versionLabel")}: v{item.version} •{" "}
                      {t("worker.qualifications.nsqfLabel")}:{" "}
                      {item.nsqf_level !== null
                        ? item.nsqf_level
                        : t("worker.qualifications.nsqfNotSet")}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      variant={isCompared ? "primary" : "secondary"}
                      onClick={() => toggleCompare(item.qualification_version_id)}
                    >
                      <GitCompare className="h-4 w-4" aria-hidden="true" />
                      <span>
                        {isCompared
                          ? t("worker.qualifications.comparedBtn")
                          : t("worker.qualifications.compareBtn")}
                      </span>
                    </Button>

                    <Button
                      type="button"
                      variant="primary"
                      disabled={isChoiceLockedByReview || chooseMutation.isPending}
                      onClick={() => void handleChoose(item)}
                    >
                      <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                      <span>
                        {isChosen
                          ? t("worker.qualifications.chosenBtn")
                          : t("worker.qualifications.chooseBtn")}
                      </span>
                    </Button>
                  </div>
                </div>

                <p className="mt-3 text-sm text-slate-700">{item.explanation}</p>

                <div className="mt-4 grid gap-4 md:grid-cols-2">
                  <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-3.5">
                    <p className="text-xs font-bold uppercase text-emerald-900">
                      {t("worker.qualifications.matchedNosTitle")} ({item.matched_nos.length})
                    </p>
                    {item.matched_nos.length === 0 ? (
                      <p className="mt-1 text-xs text-slate-600">
                        {t("worker.qualifications.none")}
                      </p>
                    ) : (
                      <ul className="mt-1.5 space-y-1 text-xs text-emerald-950">
                        {item.matched_nos.map((m) => (
                          <li key={m.nos_id}>
                            <strong>{m.nos_title}</strong> — {m.matched_skill_name} (
                            {m.strength.toFixed(2)})
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5">
                    <p className="text-xs font-bold uppercase text-slate-700">
                      {t("worker.qualifications.unmatchedNosTitle")} ({item.unmatched_nos.length})
                    </p>
                    {item.unmatched_nos.length === 0 ? (
                      <p className="mt-1 text-xs text-slate-600">
                        {t("worker.qualifications.allNosMatched")}
                      </p>
                    ) : (
                      <ul className="mt-1.5 space-y-1 text-xs text-slate-700">
                        {item.unmatched_nos.map((u) => (
                          <li key={u.nos_id}>{u.nos_title}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>

                <div className="mt-4">
                  <button
                    type="button"
                    onClick={() =>
                      setDetailQualId(isExpanded ? null : item.qualification_id)
                    }
                    className="inline-flex min-h-[40px] items-center gap-1.5 text-sm font-semibold text-brand-700 hover:underline"
                  >
                    {isExpanded ? (
                      <ChevronUp className="h-4 w-4" aria-hidden="true" />
                    ) : (
                      <ChevronDown className="h-4 w-4" aria-hidden="true" />
                    )}
                    <span>
                      {isExpanded
                        ? t("worker.qualifications.hideDetails")
                        : t("worker.qualifications.viewDetails")}
                    </span>
                  </button>

                  {isExpanded && (
                    <QualificationDetailPanel qualificationId={item.qualification_id} />
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
