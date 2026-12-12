import { Activity, ShieldCheck } from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  useAiEvaluationsQuery,
  useAiMetricsQuery,
  useAiModelsQuery,
  useCreateAiEvaluationMutation,
  useRetireAiModelMutation,
} from "./api";

export function AdminAIMonitoringPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [periodDays, setPeriodDays] = useState(7);
  const modelsQuery = useAiModelsQuery();
  const metricsQuery = useAiMetricsQuery(periodDays);
  const evalsQuery = useAiEvaluationsQuery();

  const retireMut = useRetireAiModelMutation();
  const createEvalMut = useCreateAiEvaluationMutation();

  const [evalModelId, setEvalModelId] = useState("");
  const [evalName, setEvalName] = useState("");
  const [evalDataset, setEvalDataset] = useState("");
  const [evalF1, setEvalF1] = useState("0.91");
  const [evalSynthetic, setEvalSynthetic] = useState(true);
  const [evalNotes, setEvalNotes] = useState("");

  const handleUploadEval = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await createEvalMut.mutateAsync({
        model_id: Number(evalModelId || modelsQuery.data?.models[0]?.id || 1),
        name: evalName.trim(),
        dataset_label: evalDataset.trim(),
        metrics: { f1: Number(evalF1) },
        is_synthetic: evalSynthetic,
        notes: evalNotes.trim() || undefined,
      });
      setEvalName("");
      setEvalDataset("");
      setEvalNotes("");
      pushToast({
        variant: "success",
        title: "Evaluation uploaded",
        message: "Evaluation record added to AI governance registry.",
      });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  if (modelsQuery.isLoading || metricsQuery.isLoading || evalsQuery.isLoading) {
    return <LoadingState />;
  }
  if (modelsQuery.error || !modelsQuery.data) {
    const mapped = modelsQuery.error ? mapApiError(modelsQuery.error) : null;
    return (
      <ErrorState
        message={mapped?.backendMessage || mapped?.message || t("common.errorTitle")}
        onRetry={() => void modelsQuery.refetch()}
      />
    );
  }

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <Activity className="h-6 w-6 text-brand-600" aria-hidden="true" />
              {t("governance.ai.title")}
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {t("governance.ai.subtitle")}
            </p>
          </div>
          <select
            aria-label="Metrics window"
            value={periodDays}
            onChange={(e) => setPeriodDays(Number(e.target.value))}
            className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm"
          >
            <option value={7}>Last 7 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
          </select>
        </div>

        <div className="mt-4 flex items-start gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">
          <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div>
            <p className="font-semibold">{modelsQuery.data.monitoring_only_statement}</p>
            <p className="mt-0.5">
              Telemetry retention policy: raw logs retained for{" "}
              {modelsQuery.data.log_retention_days} days; daily rollups track counts
              with zero inputs, outputs, or user IDs.
            </p>
          </div>
        </div>
      </section>

      {/* Latency & Outcome Metrics */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-bold text-slate-900">
          Component Request & Latency Metrics ({periodDays}d)
        </h2>
        <div className="mt-3 overflow-x-auto">
          <table className="min-w-full text-left text-xs text-slate-700">
            <thead>
              <tr className="border-b border-slate-200 text-slate-500">
                <th className="py-2 pr-3">Component</th>
                <th className="py-2 pr-3">Total</th>
                <th className="py-2 pr-3">OK</th>
                <th className="py-2 pr-3">Error</th>
                <th className="py-2 pr-3">Timeout</th>
                <th className="py-2 pr-3">Consent Blocked</th>
                <th className="py-2 pr-3">p50 (ms)</th>
                <th className="py-2">p95 (ms)</th>
              </tr>
            </thead>
            <tbody>
              {(metricsQuery.data?.components ?? []).length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-3 text-slate-500">
                    No AI/rule telemetry events recorded in this period yet.
                  </td>
                </tr>
              ) : (
                metricsQuery.data?.components.map((c) => (
                  <tr key={c.component} className="border-b border-slate-100">
                    <td className="py-2 pr-3 font-mono font-semibold">{c.component}</td>
                    <td className="py-2 pr-3 font-mono">{c.total_requests}</td>
                    <td className="py-2 pr-3 font-mono text-emerald-700">{c.ok_count}</td>
                    <td className="py-2 pr-3 font-mono text-rose-700">{c.error_count}</td>
                    <td className="py-2 pr-3 font-mono">{c.timeout_count}</td>
                    <td className="py-2 pr-3 font-mono">{c.consent_blocked_count}</td>
                    <td className="py-2 pr-3 font-mono">
                      {c.p50_latency_ms ?? "—"}
                    </td>
                    <td className="py-2 font-mono">{c.p95_latency_ms ?? "—"}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Model Registry */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-bold text-slate-900">
          Model & Rule Engine Registry
        </h2>
        <div className="mt-3 overflow-x-auto">
          <table className="min-w-full text-left text-xs text-slate-700">
            <thead>
              <tr className="border-b border-slate-200 text-slate-500">
                <th className="py-2 pr-3">Name</th>
                <th className="py-2 pr-3">Kind</th>
                <th className="py-2 pr-3">Version</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Config Hash</th>
                <th className="py-2">Action</th>
              </tr>
            </thead>
            <tbody>
              {modelsQuery.data.models.map((m) => (
                <tr key={m.id} className="border-b border-slate-100">
                  <td className="py-2 pr-3 font-mono font-semibold">{m.name}</td>
                  <td className="py-2 pr-3">{m.kind}</td>
                  <td className="py-2 pr-3 font-mono">{m.version}</td>
                  <td className="py-2 pr-3">
                    <StatusChip
                      label={m.status}
                      tone={m.status === "ACTIVE" ? "success" : "neutral"}
                    />
                  </td>
                  <td className="py-2 pr-3 font-mono">{m.config_hash.slice(0, 12)}…</td>
                  <td className="py-2">
                    {m.status === "ACTIVE" && (
                      <Button
                        variant="secondary"
                        onClick={() => void retireMut.mutateAsync(m.id)}
                        className="min-h-[36px] px-3 py-1 text-xs"
                      >
                        Retire Label
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Evaluations */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-bold text-slate-900">Evaluation Records</h2>
        <form
          onSubmit={(e) => void handleUploadEval(e)}
          className="mt-3 grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 sm:grid-cols-2 lg:grid-cols-6"
        >
          <select
            aria-label="Model for evaluation"
            value={evalModelId || String(modelsQuery.data.models[0]?.id ?? "")}
            onChange={(e) => setEvalModelId(e.target.value)}
            className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm"
          >
            {modelsQuery.data.models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name} ({m.version})
              </option>
            ))}
          </select>
          <input
            type="text"
            required
            placeholder="Eval name"
            value={evalName}
            onChange={(e) => setEvalName(e.target.value)}
            className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm"
          />
          <input
            type="text"
            required
            placeholder="Dataset label"
            value={evalDataset}
            onChange={(e) => setEvalDataset(e.target.value)}
            className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm"
          />
          <input
            type="number"
            step="0.001"
            min="0"
            max="1"
            placeholder="F1 score"
            value={evalF1}
            onChange={(e) => setEvalF1(e.target.value)}
            className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm"
          />
          <label className="flex min-h-[44px] items-center gap-2 text-xs font-medium text-slate-700">
            <input
              type="checkbox"
              checked={evalSynthetic}
              onChange={(e) => setEvalSynthetic(e.target.checked)}
              className="h-4 w-4"
            />
            Synthetic dataset
          </label>
          <Button
            type="submit"
            disabled={createEvalMut.isPending}
            className="min-h-[44px]"
          >
            Upload Record
          </Button>
          <input
            type="text"
            placeholder="Optional notes (plain text)"
            value={evalNotes}
            onChange={(e) => setEvalNotes(e.target.value)}
            className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm sm:col-span-2 lg:col-span-6"
          />
        </form>

        <div className="mt-4 space-y-2">
          {(evalsQuery.data ?? []).map((ev) => (
            <div
              key={ev.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 px-4 py-3 text-xs"
            >
              <div>
                <span className="font-bold text-slate-900">{ev.name}</span>{" "}
                <span className="text-slate-600">
                  ({ev.model_name} · {ev.dataset_label})
                </span>
                {ev.notes && <p className="mt-0.5 text-slate-600">{ev.notes}</p>}
              </div>
              <div className="flex items-center gap-2">
                {ev.is_synthetic && <StatusChip label="SYNTHETIC" tone="warning" />}
                <span className="font-mono font-semibold text-slate-800">
                  {JSON.stringify(ev.metrics)}
                </span>
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
