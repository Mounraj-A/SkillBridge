import {
  AlertTriangle,
  BookOpen,
  Building2,
  ClipboardCheck,
  FileBarChart,
  Layers,
  Link2,
  Plus,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../../components/StateViews";
import { StatusChip } from "../../../components/StatusChip";
import { useToastStore } from "../../../components/toastStore";
import { mapApiError } from "../../../services/errorMapper";
import {
  type TrainingMode,
  type TrainingModule,
  useAdminCoverageQuery,
  useAdminMappingsQuery,
  useAdminModulesQuery,
  useAdminProvidersQuery,
  useCreateMappingMutation,
  useCreateModuleMutation,
  useCreateProviderMutation,
  useUpdateMappingMutation,
  useUpdateModuleMutation,
  useUpdateProgrammeHoursMutation,
  useUpdateProviderMutation,
} from "../../training/api";
import { TrainingEnrolmentsReviewPanel } from "../../training/TrainingEnrolmentsReviewPanel";
import { useAdminQualificationsQuery } from "../qualifications/api";
import { AdminTrainingReportSection } from "./AdminTrainingReportSection";

type TrainingTab = "modules" | "providers" | "mappings" | "coverage" | "enrolments" | "report";

export function AdminTrainingPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const [activeTab, setActiveTab] = useState<TrainingTab>("modules");

  const [modSearch, setModSearch] = useState("");
  const [mapQualFilter, setMapQualFilter] = useState("");
  const [needsAttnOnly, setNeedsAttnOnly] = useState(false);

  const providersQuery = useAdminProvidersQuery();
  const modulesQuery = useAdminModulesQuery({ q: modSearch.trim() || undefined });
  const mappingsQuery = useAdminMappingsQuery({
    qualification_code: mapQualFilter.trim() || undefined,
    needs_attention_only: needsAttnOnly,
  });
  const coverageQuery = useAdminCoverageQuery();
  const qualsQuery = useAdminQualificationsQuery();

  const createProvMut = useCreateProviderMutation();
  const updateProvMut = useUpdateProviderMutation();
  const createModMut = useCreateModuleMutation();
  const updateModMut = useUpdateModuleMutation();
  const createMapMut = useCreateMappingMutation();
  const updateMapMut = useUpdateMappingMutation();
  const updateHoursMut = useUpdateProgrammeHoursMutation();

  // Provider form state
  const [provName, setProvName] = useState("");
  const [provLocation, setProvLocation] = useState("");
  const [provRegion, setProvRegion] = useState("");
  const [provEmail, setProvEmail] = useState("");

  // Module create/edit form state
  const [editingMod, setEditingMod] = useState<TrainingModule | null>(null);
  const [modCode, setModCode] = useState("");
  const [modTitle, setModTitle] = useState("");
  const [modDesc, setModDesc] = useState("");
  const [modHours, setModHours] = useState("8");
  const [modMode, setModMode] = useState<TrainingMode>("CLASSROOM");
  const [modLangs, setModLangs] = useState("en, ta");
  const [modProviderId, setModProviderId] = useState("");
  const [modLocation, setModLocation] = useState("");

  // Mapping create state
  const [mapModCode, setMapModCode] = useState("");
  const [mapQualCode, setMapQualCode] = useState("");
  const [mapNosCode, setMapNosCode] = useState("");
  const [mapCritCode, setMapCritCode] = useState("");
  const [mapWeight, setMapWeight] = useState("4");

  // Programme hours edit state
  const [hoursByQualId, setHoursByQualId] = useState<Record<number, string>>({});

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

  const handleCreateProvider = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await createProvMut.mutateAsync({
        name: provName.trim(),
        location: provLocation.trim(),
        region: provRegion.trim(),
        contact_email: provEmail.trim() || null,
      });
      setProvName("");
      setProvLocation("");
      setProvRegion("");
      setProvEmail("");
      pushToast({
        variant: "success",
        title: t("admin.training.title"),
        message: t("admin.training.providerSavedMsg"),
      });
    } catch (err) {
      showErr(err);
    }
  };

  const handleSaveModule = async (e: React.FormEvent) => {
    e.preventDefault();
    const langs = modLangs
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      if (editingMod) {
        const updated = await updateModMut.mutateAsync({
          id: editingMod.id,
          payload: {
            title: modTitle.trim(),
            description: modDesc.trim(),
            duration_hours: Number(modHours),
            mode: modMode,
            languages: langs,
            provider_id: Number(modProviderId),
            location: modLocation.trim(),
          },
        });
        setEditingMod(null);
        pushToast({
          variant: "success",
          title: t("admin.training.title"),
          message: t("admin.training.moduleUpdatedMsg", { rev: updated.revision }),
        });
      } else {
        await createModMut.mutateAsync({
          code: modCode.trim(),
          title: modTitle.trim(),
          description: modDesc.trim(),
          duration_hours: Number(modHours),
          mode: modMode,
          languages: langs,
          provider_id: Number(modProviderId),
          location: modLocation.trim(),
        });
        pushToast({
          variant: "success",
          title: t("admin.training.title"),
          message: t("admin.training.moduleCreatedMsg"),
        });
      }
      setModCode("");
      setModTitle("");
      setModDesc("");
      setModLocation("");
    } catch (err) {
      showErr(err);
    }
  };

  const handleCreateMapping = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await createMapMut.mutateAsync({
        module_code: mapModCode.trim(),
        qualification_code: mapQualCode.trim(),
        nos_code: mapNosCode.trim(),
        criterion_code: mapCritCode.trim() || null,
        relevance_weight: Number(mapWeight),
      });
      setMapModCode("");
      setMapQualCode("");
      setMapNosCode("");
      setMapCritCode("");
      pushToast({
        variant: "success",
        title: t("admin.training.title"),
        message: t("admin.training.mappingSavedMsg"),
      });
    } catch (err) {
      showErr(err);
    }
  };

  const tabs: Array<{ key: TrainingTab; label: string; icon: typeof BookOpen }> = [
    { key: "modules", label: t("admin.training.tabs.modules"), icon: BookOpen },
    { key: "providers", label: t("admin.training.tabs.providers"), icon: Building2 },
    { key: "mappings", label: t("admin.training.tabs.mappings"), icon: Link2 },
    { key: "coverage", label: t("admin.training.tabs.coverage"), icon: Layers },
    { key: "enrolments", label: t("admin.training.tabs.enrolments"), icon: ClipboardCheck },
    { key: "report", label: t("admin.training.tabs.report"), icon: FileBarChart },
  ];

  const providers = providersQuery.data?.items ?? [];
  const modules = modulesQuery.data?.items ?? [];
  const mappings = mappingsQuery.data?.items ?? [];
  const coverage = coverageQuery.data;
  const qualifications = qualsQuery.data ?? [];

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="text-2xl font-bold text-slate-900">{t("admin.training.title")}</h1>
        <p className="mt-1 text-sm text-slate-600">{t("admin.training.subtitle")}</p>

        <div
          role="tablist"
          aria-label={t("admin.training.tabsAria")}
          className="mt-5 flex flex-wrap gap-2 border-t border-slate-100 pt-4"
        >
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const selected = activeTab === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setActiveTab(tab.key)}
                className={`inline-flex min-h-[44px] items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold ${
                  selected
                    ? "bg-brand-600 text-white"
                    : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
      </section>

      {activeTab === "modules" && (
        <div className="space-y-6">
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-lg font-bold text-slate-900">
              {editingMod
                ? t("admin.training.editModuleHeading", { code: editingMod.code })
                : t("admin.training.createModuleHeading")}
            </h2>
            <p className="mt-1 text-xs text-slate-600">{t("admin.training.revisionNotice")}</p>
            <form onSubmit={(e) => void handleSaveModule(e)} className="mt-4 grid gap-3 sm:grid-cols-2">
              {!editingMod && (
                <input
                  type="text"
                  required
                  value={modCode}
                  onChange={(e) => setModCode(e.target.value)}
                  placeholder={t("admin.training.moduleCodePlaceholder")}
                  className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
                />
              )}
              <input
                type="text"
                required
                value={modTitle}
                onChange={(e) => setModTitle(e.target.value)}
                placeholder={t("admin.training.moduleTitlePlaceholder")}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <input
                type="number"
                step="0.5"
                min="0.5"
                required
                value={modHours}
                onChange={(e) => setModHours(e.target.value)}
                placeholder={t("admin.training.durationPlaceholder")}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <select
                value={modMode}
                onChange={(e) => setModMode(e.target.value as TrainingMode)}
                className="min-h-[42px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
              >
                <option value="CLASSROOM">CLASSROOM</option>
                <option value="ONLINE">ONLINE</option>
                <option value="BLENDED">BLENDED</option>
                <option value="ON_THE_JOB">ON_THE_JOB</option>
              </select>
              <select
                required
                value={modProviderId}
                onChange={(e) => setModProviderId(e.target.value)}
                className="min-h-[42px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
              >
                <option value="">{t("admin.training.selectProviderOpt")}</option>
                {providers.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.location})
                  </option>
                ))}
              </select>
              <input
                type="text"
                required
                value={modLocation}
                onChange={(e) => setModLocation(e.target.value)}
                placeholder={t("admin.training.locationPlaceholder")}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <input
                type="text"
                required
                value={modLangs}
                onChange={(e) => setModLangs(e.target.value)}
                placeholder="en, ta"
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <textarea
                required
                rows={2}
                value={modDesc}
                onChange={(e) => setModDesc(e.target.value)}
                placeholder={t("admin.training.descriptionPlaceholder")}
                className="rounded-xl border border-slate-300 p-3 text-sm sm:col-span-2"
              />
              <div className="flex gap-2 sm:col-span-2">
                <Button type="submit" variant="primary" disabled={createModMut.isPending || updateModMut.isPending}>
                  <Plus className="h-4 w-4" aria-hidden="true" />
                  <span>{editingMod ? t("admin.training.saveRevisionBtn") : t("admin.training.addModuleBtn")}</span>
                </Button>
                {editingMod && (
                  <Button type="button" variant="secondary" onClick={() => setEditingMod(null)}>
                    {t("common.cancel", { defaultValue: "Cancel" })}
                  </Button>
                )}
              </div>
            </form>
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-lg font-bold text-slate-900">
                {t("admin.training.modulesListHeading")}
              </h2>
              <input
                type="search"
                value={modSearch}
                onChange={(e) => setModSearch(e.target.value)}
                placeholder={t("admin.training.searchPlaceholder")}
                className="min-h-[40px] rounded-xl border border-slate-300 px-3 text-sm"
              />
            </div>

            {modulesQuery.isLoading ? (
              <LoadingState />
            ) : modulesQuery.error ? (
              <ErrorState message={mapApiError(modulesQuery.error).message} />
            ) : modules.length === 0 ? (
              <EmptyState description={t("admin.training.emptyModules")} />
            ) : (
              <div className="mt-4 space-y-3">
                {modules.map((m) => (
                  <article
                    key={m.id}
                    className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-4"
                  >
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-bold">{m.code}</span>
                        <StatusChip label={`Rev ${m.revision}`} tone="info" />
                        <StatusChip label={m.mode} tone="neutral" />
                        <StatusChip
                          label={m.active ? t("admin.training.activeTag") : t("admin.training.inactiveTag")}
                          tone={m.active ? "success" : "danger"}
                        />
                        {m.is_illustrative && (
                          <StatusChip
                            label={t("worker.qualifications.illustrativeBadge")}
                            tone="warning"
                          />
                        )}
                      </div>
                      <h3 className="mt-1 font-bold text-slate-900">{m.title}</h3>
                      <p className="mt-0.5 text-xs text-slate-700">{m.description}</p>
                      <p className="mt-1 text-xs text-slate-500">
                        {m.duration_hours}h · {m.provider_name} ({m.location})
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() => {
                          setEditingMod(m);
                          setModTitle(m.title);
                          setModDesc(m.description);
                          setModHours(String(m.duration_hours));
                          setModMode(m.mode);
                          setModLangs(m.languages.join(", "));
                          setModProviderId(String(m.provider_id));
                          setModLocation(m.location);
                        }}
                      >
                        {t("admin.training.editBtn")}
                      </Button>
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() =>
                          void updateModMut.mutateAsync({
                            id: m.id,
                            payload: { active: !m.active },
                          })
                        }
                      >
                        {m.active ? t("admin.training.deactivateBtn") : t("admin.training.activateBtn")}
                      </Button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </section>
        </div>
      )}

      {activeTab === "providers" && (
        <div className="space-y-6">
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-lg font-bold text-slate-900">
              {t("admin.training.addProviderHeading")}
            </h2>
            <form onSubmit={(e) => void handleCreateProvider(e)} className="mt-4 grid gap-3 sm:grid-cols-2">
              <input
                type="text"
                required
                value={provName}
                onChange={(e) => setProvName(e.target.value)}
                placeholder={t("admin.training.providerNamePlaceholder")}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <input
                type="text"
                required
                value={provLocation}
                onChange={(e) => setProvLocation(e.target.value)}
                placeholder={t("admin.training.cityPlaceholder")}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <input
                type="text"
                required
                value={provRegion}
                onChange={(e) => setProvRegion(e.target.value)}
                placeholder={t("admin.training.regionPlaceholder")}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <input
                type="email"
                value={provEmail}
                onChange={(e) => setProvEmail(e.target.value)}
                placeholder={t("admin.training.emailOptionalPlaceholder")}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <div className="sm:col-span-2">
                <Button type="submit" variant="primary" disabled={createProvMut.isPending}>
                  {t("admin.training.addProviderBtn")}
                </Button>
              </div>
            </form>
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="space-y-3">
              {providers.map((p) => (
                <article
                  key={p.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4"
                >
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="font-bold text-slate-900">{p.name}</h3>
                      <StatusChip
                        label={p.active ? t("admin.training.activeTag") : t("admin.training.inactiveTag")}
                        tone={p.active ? "success" : "danger"}
                      />
                      {p.is_illustrative && (
                        <StatusChip label={t("worker.qualifications.illustrativeBadge")} tone="warning" />
                      )}
                    </div>
                    <p className="mt-0.5 text-xs text-slate-600">
                      {p.location}, {p.region}
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() =>
                      void updateProvMut.mutateAsync({
                        id: p.id,
                        payload: { active: !p.active },
                      })
                    }
                  >
                    {p.active ? t("admin.training.deactivateBtn") : t("admin.training.activateBtn")}
                  </Button>
                </article>
              ))}
            </div>
          </section>
        </div>
      )}

      {activeTab === "mappings" && (
        <div className="space-y-6">
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-lg font-bold text-slate-900">
              {t("admin.training.createMappingHeading")}
            </h2>
            <form onSubmit={(e) => void handleCreateMapping(e)} className="mt-4 grid gap-3 sm:grid-cols-3">
              <input
                type="text"
                required
                value={mapModCode}
                onChange={(e) => setMapModCode(e.target.value)}
                placeholder={t("admin.training.moduleCodePlaceholder")}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <input
                type="text"
                required
                value={mapQualCode}
                onChange={(e) => setMapQualCode(e.target.value)}
                placeholder={t("admin.training.qualCodePlaceholder")}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <input
                type="text"
                required
                value={mapNosCode}
                onChange={(e) => setMapNosCode(e.target.value)}
                placeholder={t("admin.training.nosCodePlaceholder")}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <input
                type="text"
                value={mapCritCode}
                onChange={(e) => setMapCritCode(e.target.value)}
                placeholder={t("admin.training.critCodeOptionalPlaceholder")}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <input
                type="number"
                min="1"
                max="5"
                required
                value={mapWeight}
                onChange={(e) => setMapWeight(e.target.value)}
                className="min-h-[42px] rounded-xl border border-slate-300 px-3 text-sm"
              />
              <Button type="submit" variant="primary" disabled={createMapMut.isPending}>
                {t("admin.training.addMappingBtn")}
              </Button>
            </form>
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-lg font-bold text-slate-900">
                {t("admin.training.mappingsHeading")}
              </h2>
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="text"
                  value={mapQualFilter}
                  onChange={(e) => setMapQualFilter(e.target.value)}
                  placeholder={t("admin.training.filterQualCode")}
                  className="min-h-[38px] rounded-xl border border-slate-300 px-3 text-sm"
                />
                <label className="flex cursor-pointer items-center gap-2 text-xs font-semibold text-slate-800">
                  <input
                    type="checkbox"
                    checked={needsAttnOnly}
                    onChange={(e) => setNeedsAttnOnly(e.target.checked)}
                    className="h-4 w-4 rounded"
                  />
                  <span>{t("admin.training.needsAttentionFilter")}</span>
                </label>
              </div>
            </div>

            <div className="mt-4 space-y-2.5">
              {mappings.map((mp) => (
                <article
                  key={mp.id}
                  className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border p-4 ${
                    mp.needs_attention
                      ? "border-amber-300 bg-amber-50"
                      : "border-slate-200 bg-slate-50"
                  }`}
                >
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold">{mp.module_code}</span>
                      <span className="text-xs text-slate-700">
                        → {mp.qualification_code} / {mp.nos_code}
                        {mp.criterion_code ? ` / ${mp.criterion_code}` : " (whole NOS)"}
                      </span>
                      <StatusChip label={`Weight ${mp.relevance_weight}`} tone="neutral" />
                      {mp.needs_attention && (
                        <StatusChip label={t("admin.training.needsAttentionTag")} tone="warning" />
                      )}
                    </div>
                    {mp.attention_reason && (
                      <p className="mt-1 text-xs font-semibold text-amber-900">
                        {mp.attention_reason}
                      </p>
                    )}
                  </div>
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() =>
                      void updateMapMut.mutateAsync({
                        id: mp.id,
                        payload: { active: !mp.active },
                      })
                    }
                  >
                    {mp.active ? t("admin.training.deactivateBtn") : t("admin.training.activateBtn")}
                  </Button>
                </article>
              ))}
            </div>
          </section>
        </div>
      )}

      {activeTab === "coverage" && (
        <div className="space-y-6">
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-lg font-bold text-slate-900">
              {t("admin.training.programmeHoursHeading")}
            </h2>
            <div className="mt-3 space-y-2.5">
              {qualifications.map((q) => {
                const draftVal =
                  hoursByQualId[q.id] ??
                  (q.full_programme_hours !== undefined && q.full_programme_hours !== null
                    ? String(q.full_programme_hours)
                    : "");
                return (
                  <div
                    key={q.id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm"
                  >
                    <div>
                      <span className="font-mono text-xs font-bold">{q.code}</span> —{" "}
                      <span className="font-semibold">{q.title}</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <input
                        type="number"
                        step="0.5"
                        min="0.5"
                        value={draftVal}
                        onChange={(e) =>
                          setHoursByQualId((prev) => ({ ...prev, [q.id]: e.target.value }))
                        }
                        placeholder="Hours"
                        className="min-h-[38px] w-28 rounded-xl border border-slate-300 bg-white px-2.5 text-sm"
                      />
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() =>
                          void updateHoursMut.mutateAsync({
                            qualificationId: q.id,
                            full_programme_hours: draftVal.trim() ? Number(draftVal) : null,
                          })
                        }
                      >
                        {t("admin.training.saveHoursBtn")}
                      </Button>
                    </div>
                  </div>
                );
              })}
            </div>
          </section>

          {coverage && coverage.data_quality_warnings.length > 0 && (
            <section className="rounded-2xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950">
              <div className="flex items-center gap-2 font-bold">
                <AlertTriangle className="h-4 w-4 text-amber-700" aria-hidden="true" />
                <span>{t("admin.training.circularWarningsHeading")}</span>
              </div>
              <ul className="mt-1.5 list-disc space-y-1 pl-5">
                {coverage.data_quality_warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </section>
          )}

          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-lg font-bold text-slate-900">
                {t("admin.training.coverageHeading")}
              </h2>
              {coverage && (
                <StatusChip
                  label={t("admin.training.uncoveredCountChip", {
                    count: coverage.uncovered_count,
                  })}
                  tone={coverage.uncovered_count > 0 ? "warning" : "success"}
                />
              )}
            </div>
            <div className="mt-4 space-y-2.5">
              {(coverage?.items ?? []).map((row) => (
                <div
                  key={`${row.qualification_code}-${row.criterion_code}`}
                  className={`rounded-xl border p-3.5 text-xs ${
                    row.uncovered
                      ? "border-amber-300 bg-amber-50/70"
                      : "border-slate-200 bg-slate-50"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-bold">
                      {row.qualification_code} (v{row.version}) • {row.nos_code} •{" "}
                      {row.criterion_code}
                    </span>
                    <StatusChip
                      label={
                        row.uncovered
                          ? t("admin.training.uncoveredTag")
                          : t("admin.training.coveredCountTag", {
                              count: row.mapped_modules.length,
                            })
                      }
                      tone={row.uncovered ? "warning" : "success"}
                    />
                  </div>
                  <p className="mt-1 text-slate-800">{row.criterion_description}</p>
                </div>
              ))}
            </div>
          </section>
        </div>
      )}

      {activeTab === "enrolments" && <TrainingEnrolmentsReviewPanel />}

      {activeTab === "report" && <AdminTrainingReportSection />}
    </div>
  );
}
