import { FormEvent, useEffect, useMemo, useState } from "react";
import { Check, Plus, RotateCcw, Save, ShieldAlert, Sparkles, Trash2 } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { StatusChip } from "../../components/StatusChip";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  SkillSource,
  SkillStatus,
  WorkerSkill,
  WorkerSkillUpsertItem,
  extractSkillsWithAI,
  useConsentsQuery,
  useExperiencesQuery,
  usePutSkillsMutation,
  useWorkerSkillsQuery,
} from "./api";

interface EditableSkillRow {
  localKey: string;
  id: number | null;
  skill_name: string;
  source: SkillSource;
  confidence: number | null;
  status: SkillStatus;
}

function toEditableRow(skill: WorkerSkill): EditableSkillRow {
  return {
    localKey: `db-${skill.id}`,
    id: skill.id,
    skill_name: skill.skill_name,
    source: skill.source,
    confidence: skill.confidence,
    status: skill.status,
  };
}

export function WorkerSkillsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const [searchParams] = useSearchParams();

  const skillsQuery = useWorkerSkillsQuery();
  const experiencesQuery = useExperiencesQuery();
  const consentsQuery = useConsentsQuery();
  const putSkills = usePutSkillsMutation();

  const [selectedExpId, setSelectedExpId] = useState<string>(
    searchParams.get("experienceId") ?? "",
  );
  const [customText, setCustomText] = useState("");
  const [extracting, setExtracting] = useState(false);
  const [draftSkills, setDraftSkills] = useState<EditableSkillRow[]>([]);
  const [manualSkillName, setManualSkillName] = useState("");

  useEffect(() => {
    if (skillsQuery.data) {
      setDraftSkills(skillsQuery.data.map(toEditableRow));
    }
  }, [skillsQuery.data]);

  const experiences = useMemo(() => experiencesQuery.data ?? [], [experiencesQuery.data]);

  useEffect(() => {
    if (!selectedExpId && experiences.length > 0) {
      setSelectedExpId(String(experiences[0].id));
    }
  }, [experiences, selectedExpId]);

  const selectedExperience = useMemo(
    () => experiences.find((e) => String(e.id) === selectedExpId) ?? null,
    [experiences, selectedExpId],
  );

  const showMappedError = (err: unknown) => {
    const mapped = mapApiError(err);
    pushToast({
      variant: "error",
      title: t("common.errorTitle"),
      message: mapped.message,
      traceId: mapped.traceId,
      code: mapped.code,
      status: mapped.status,
    });
  };

  if (skillsQuery.isLoading || experiencesQuery.isLoading || consentsQuery.isLoading) {
    return <LoadingState />;
  }

  const err = skillsQuery.error ?? experiencesQuery.error ?? consentsQuery.error;
  if (err) {
    const mapped = mapApiError(err);
    return (
      <ErrorState
        message={mapped.message}
        onRetry={() => {
          void skillsQuery.refetch();
          void experiencesQuery.refetch();
          void consentsQuery.refetch();
        }}
      />
    );
  }

  const hasAiConsent = consentsQuery.data?.current?.AI?.granted === true;

  const handleExtract = async () => {
    const textToAnalyze = selectedExperience
      ? selectedExperience.original_description
      : customText.trim();
    if (!textToAnalyze) return;

    const inputRef = selectedExperience
      ? `experience:${selectedExperience.id}`
      : "worker:manual-text";

    setExtracting(true);
    try {
      const result = await extractSkillsWithAI({
        text: textToAnalyze,
        input_reference: inputRef,
      });
      // Reload from GET /workers/me/skills so all AI-proposed skills carry their persisted DB ids.
      await skillsQuery.refetch();
      pushToast({
        variant: "success",
        title: t("worker.skills.title"),
        message: t("worker.skills.extractedSuccess", { count: result.skills.length }),
      });
    } catch (error) {
      showMappedError(error);
    } finally {
      setExtracting(false);
    }
  };

  const updateRow = (localKey: string, patch: Partial<EditableSkillRow>) => {
    setDraftSkills((prev) =>
      prev.map((row) => (row.localKey === localKey ? { ...row, ...patch } : row)),
    );
  };

  const handleAddManual = (e: FormEvent) => {
    e.preventDefault();
    const cleaned = manualSkillName.trim();
    if (!cleaned) return;
    setDraftSkills((prev) => [
      ...prev,
      {
        localKey: `new-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        id: null,
        skill_name: cleaned,
        source: "MANUAL",
        confidence: null,
        status: "DECLARED",
      },
    ]);
    setManualSkillName("");
  };

  const handleSaveAll = async () => {
    if (draftSkills.length === 0) return;
    const payload: WorkerSkillUpsertItem[] = draftSkills
      .filter((row) => row.skill_name.trim().length > 0)
      .map((row) => ({
        ...(row.id !== null ? { id: row.id } : {}),
        skill_name: row.skill_name.trim(),
        source: row.source,
        confidence: row.confidence,
        status: row.status,
      }));

    try {
      const updated = await putSkills.mutateAsync(payload);
      setDraftSkills(updated.map(toEditableRow));
      pushToast({
        variant: "success",
        title: t("worker.skills.title"),
        message: t("worker.skills.savedSuccess"),
      });
    } catch (error) {
      showMappedError(error);
    }
  };

  return (
    <div className="space-y-6">
      {/* Declared-not-verified Banner */}
      <div
        role="status"
        className="flex items-start gap-3 rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm font-semibold text-amber-950"
      >
        <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" aria-hidden="true" />
        <span>{t("worker.skills.declaredBanner")}</span>
      </div>

      {/* AI Skill Extraction Card */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="text-2xl font-bold text-slate-900">{t("worker.skills.title")}</h1>
        <p className="mt-1 text-sm text-slate-600">{t("worker.skills.subtitle")}</p>

        {!hasAiConsent ? (
          <div
            role="alert"
            className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950"
          >
            <span>{t("worker.skills.aiConsentRequired")}</span>
            <Link
              to="/worker/profile#consents"
              className="inline-flex min-h-[44px] items-center rounded-xl bg-amber-700 px-4 py-2 text-sm font-semibold text-white hover:bg-amber-800"
            >
              {t("worker.skills.goToConsents")}
            </Link>
          </div>
        ) : (
          <div className="mt-4 space-y-4">
            {experiences.length > 0 ? (
              <div>
                <label
                  htmlFor="extract-source-exp"
                  className="mb-1.5 block text-sm font-semibold text-slate-800"
                >
                  {t("worker.skills.sourceExpLabel")}
                </label>
                <select
                  id="extract-source-exp"
                  value={selectedExpId}
                  onChange={(e) => setSelectedExpId(e.target.value)}
                  className="min-h-[48px] w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-base"
                >
                  {experiences.map((exp) => (
                    <option key={exp.id} value={String(exp.id)}>
                      #{exp.id} — {exp.role_title || exp.trade || "Experience"}:{" "}
                      {exp.original_description.slice(0, 80)}
                    </option>
                  ))}
                </select>
                {selectedExperience && (
                  <p className="mt-2 rounded-xl bg-slate-50 p-3 text-sm text-slate-700">
                    {selectedExperience.original_description}
                  </p>
                )}
              </div>
            ) : (
              <div>
                <p className="mb-2 text-sm text-amber-800">{t("worker.skills.noExpWarning")}</p>
                <label
                  htmlFor="extract-custom-text"
                  className="mb-1.5 block text-sm font-semibold text-slate-800"
                >
                  {t("worker.skills.customTextLabel")}
                </label>
                <textarea
                  id="extract-custom-text"
                  rows={3}
                  value={customText}
                  onChange={(e) => setCustomText(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 p-3 text-base"
                />
              </div>
            )}

            <Button
              type="button"
              disabled={
                extracting ||
                (!selectedExperience && !customText.trim())
              }
              onClick={() => void handleExtract()}
              icon={<Sparkles className="h-5 w-5" />}
            >
              {extracting ? t("worker.skills.extracting") : t("worker.skills.extractBtn")}
            </Button>
          </div>
        )}
      </section>

      {/* Review, Confirm, Edit, Add, Remove */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-xl font-bold text-slate-900">{t("worker.skills.listTitle")}</h2>
          {draftSkills.length > 0 && (
            <Button
              type="button"
              disabled={putSkills.isPending}
              onClick={() => void handleSaveAll()}
              icon={<Save className="h-5 w-5" />}
            >
              {t("worker.skills.saveChangesBtn")}
            </Button>
          )}
        </div>

        <form onSubmit={handleAddManual} className="mb-5 flex flex-wrap gap-2">
          <label htmlFor="manual-skill-input" className="sr-only">
            {t("worker.skills.addManualPlaceholder")}
          </label>
          <input
            id="manual-skill-input"
            type="text"
            value={manualSkillName}
            onChange={(e) => setManualSkillName(e.target.value)}
            placeholder={t("worker.skills.addManualPlaceholder")}
            className="min-h-[48px] min-w-[240px] flex-1 rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
          />
          <Button type="submit" variant="secondary" icon={<Plus className="h-5 w-5" />}>
            {t("worker.skills.addManualBtn")}
          </Button>
        </form>

        {draftSkills.length === 0 ? (
          <EmptyState description={t("worker.skills.empty")} />
        ) : (
          <div className="space-y-3">
            {draftSkills.map((row) => {
              const statusTone =
                row.status === "CONFIRMED"
                  ? "info"
                  : row.status === "REMOVED"
                    ? "danger"
                    : "warning";

              return (
                <div
                  key={row.localKey}
                  data-testid={`skill-row-${row.id ?? row.localKey}`}
                  className="flex flex-col justify-between gap-3 rounded-xl border border-slate-200 p-4 sm:flex-row sm:items-center"
                >
                  <div className="min-w-0 flex-1 space-y-2">
                    <input
                      type="text"
                      aria-label={`${t("worker.skills.editPlaceholder")} ${row.skill_name}`}
                      value={row.skill_name}
                      onChange={(e) =>
                        updateRow(row.localKey, { skill_name: e.target.value })
                      }
                      className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 py-2 text-base font-semibold"
                    />
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <StatusChip
                        label={t(`worker.skills.status.${row.status}`)}
                        tone={statusTone}
                      />
                      <StatusChip
                        label={t(`worker.skills.source.${row.source}`)}
                        tone="neutral"
                      />
                      {row.confidence !== null && (
                        <span className="font-semibold text-slate-600">
                          {t("worker.skills.confidence", {
                            pct: Math.round(row.confidence * 100),
                          })}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="flex shrink-0 flex-wrap gap-2">
                    {row.status !== "CONFIRMED" && (
                      <Button
                        type="button"
                        variant="primary"
                        onClick={() => updateRow(row.localKey, { status: "CONFIRMED" })}
                        icon={<Check className="h-4 w-4" />}
                      >
                        {t("worker.skills.confirmBtn")}
                      </Button>
                    )}
                    {row.status !== "REMOVED" ? (
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() => updateRow(row.localKey, { status: "REMOVED" })}
                        icon={<Trash2 className="h-4 w-4" />}
                      >
                        {t("worker.skills.removeBtn")}
                      </Button>
                    ) : (
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() => updateRow(row.localKey, { status: "DECLARED" })}
                        icon={<RotateCcw className="h-4 w-4" />}
                      >
                        {t("worker.skills.restoreBtn")}
                      </Button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
