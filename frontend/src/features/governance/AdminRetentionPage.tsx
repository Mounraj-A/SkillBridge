import { AlertTriangle, DatabaseBackup, Play, ShieldCheck, Trash2 } from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  useApproveRetentionDryRunMutation,
  useRetentionReportQuery,
  useRunRetentionMutation,
} from "./api";

export function AdminRetentionPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const reportQuery = useRetentionReportQuery();
  const runMut = useRunRetentionMutation();
  const approveMut = useApproveRetentionDryRunMutation();

  const [dryRunId, setDryRunId] = useState("");
  const [confirmToken, setConfirmToken] = useState("");
  const [confirmPhrase, setConfirmPhrase] = useState("");
  const [backupConfirmed, setBackupConfirmed] = useState(false);
  const [execReason, setExecReason] = useState("");
  const [approveReason, setApproveReason] = useState("");

  const onErr = (err: unknown) => {
    const mapped = mapApiError(err);
    pushToast({
      variant: "error",
      title: t("common.errorTitle"),
      message: mapped.backendMessage || mapped.message,
    });
  };

  const handleDryRun = async () => {
    try {
      const res = await runMut.mutateAsync({ mode: "DRY_RUN" });
      if (!res) return;
      setDryRunId(String(res.id));
      if (res.confirmation_token) {
        setConfirmToken(res.confirmation_token);
      }
      pushToast({
        variant: "success",
        title: "Retention Dry-Run Completed",
        message: `Dry-run #${res.id} recorded eligible counts.`,
      });
    } catch (err) {
      onErr(err);
    }
  };

  const handleApproveDryRun = async (e: FormEvent) => {
    e.preventDefault();
    if (!dryRunId) return;
    try {
      await approveMut.mutateAsync({
        runId: Number(dryRunId),
        reason: approveReason.trim(),
      });
      pushToast({
        variant: "success",
        title: "Second-Admin Approval Recorded",
        message: `Dry-run #${dryRunId} approved for execution.`,
      });
    } catch (err) {
      onErr(err);
    }
  };

  const handleExecute = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await runMut.mutateAsync({
        mode: "EXECUTE",
        dry_run_id: Number(dryRunId),
        confirmation_token: confirmToken.trim(),
        confirmation_phrase: confirmPhrase.trim(),
        recent_backup_confirmed: backupConfirmed,
        reason: execReason.trim(),
      });
      setConfirmPhrase("");
      setBackupConfirmed(false);
      setExecReason("");
      pushToast({
        variant: "success",
        title: "Retention Executed",
        message: "Bounded retention deletion completed safely.",
      });
    } catch (err) {
      onErr(err);
    }
  };

  if (reportQuery.isLoading) return <LoadingState />;
  if (reportQuery.error || !reportQuery.data) {
    const mapped = reportQuery.error ? mapApiError(reportQuery.error) : null;
    return (
      <ErrorState
        message={mapped?.backendMessage || mapped?.message || t("common.errorTitle")}
        onRetry={() => void reportQuery.refetch()}
      />
    );
  }

  const rep = reportQuery.data;

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <DatabaseBackup className="h-6 w-6 text-brand-600" aria-hidden="true" />
              {t("governance.retention.title")}
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {t("governance.retention.subtitle")}
            </p>
          </div>
          <Button
            onClick={() => void handleDryRun()}
            disabled={runMut.isPending}
            className="min-h-[44px]"
          >
            <Play className="h-4 w-4" aria-hidden="true" />
            {t("governance.retention.dryRunBtn")}
          </Button>
        </div>

        <div className="mt-4 space-y-2">
          <div
            className={`flex items-start gap-2 rounded-xl border p-3 text-xs ${
              rep.execute_enabled
                ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                : "border-amber-200 bg-amber-50 text-amber-900"
            }`}
          >
            {rep.execute_enabled ? (
              <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            ) : (
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            )}
            <div>
              <strong>
                EXECUTE Status:{" "}
                {rep.execute_enabled
                  ? `ENABLED (env=${rep.environment}, cap=${rep.max_rows_per_run} rows/run)`
                  : "DISABLED (RETENTION_EXECUTE_ENABLED=false)"}
              </strong>
              <p className="mt-0.5">{rep.excluded_legal_review_note}</p>
            </div>
          </div>

          <p className="text-xs text-slate-600">
            <strong>Supported v1 categories:</strong>{" "}
            {rep.supported_categories.join(", ")}
          </p>
        </div>
      </section>

      {/* Dual-Admin Approve + Guarded Execute */}
      <div className="grid gap-6 lg:grid-cols-2">
        <form
          onSubmit={(e) => void handleApproveDryRun(e)}
          className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
        >
          <h2 className="text-base font-bold text-slate-900">
            Step 2: Second-Admin Approval
          </h2>
          <p className="text-xs text-slate-600">
            A different active ADMIN from the one who ran DRY_RUN must approve before
            EXECUTE can proceed (within {rep.dry_run_max_age_hours} hours).
          </p>
          <input
            type="number"
            min={1}
            required
            placeholder="Dry-Run ID"
            value={dryRunId}
            onChange={(e) => setDryRunId(e.target.value)}
            className="min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm"
          />
          <input
            type="text"
            minLength={5}
            required
            placeholder="Approval reason"
            value={approveReason}
            onChange={(e) => setApproveReason(e.target.value)}
            className="min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm"
          />
          <Button
            type="submit"
            variant="secondary"
            disabled={!dryRunId || approveMut.isPending}
            className="min-h-[44px]"
          >
            Approve Dry-Run (Second Admin)
          </Button>
        </form>

        <form
          onSubmit={(e) => void handleExecute(e)}
          className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
        >
          <h2 className="text-base font-bold text-slate-900">
            Step 3: Execute Retention Purge
          </h2>
          {!rep.execute_enabled && (
            <p className="text-xs font-semibold text-amber-800">
              Disabled by feature flag pending legal review of retention periods.
            </p>
          )}
          <input
            type="text"
            required
            placeholder="Confirmation token from DRY_RUN"
            value={confirmToken}
            onChange={(e) => setConfirmToken(e.target.value)}
            disabled={!rep.execute_enabled}
            className="min-h-[44px] w-full rounded-lg border border-slate-300 px-3 font-mono text-xs disabled:bg-slate-100"
          />
          <input
            type="text"
            required
            placeholder="Type: CONFIRM PERMANENT RETENTION DELETE"
            value={confirmPhrase}
            onChange={(e) => setConfirmPhrase(e.target.value)}
            disabled={!rep.execute_enabled}
            className="min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm disabled:bg-slate-100"
          />
          <input
            type="text"
            required
            minLength={10}
            placeholder="Written business/compliance reason (>= 10 chars)"
            value={execReason}
            onChange={(e) => setExecReason(e.target.value)}
            disabled={!rep.execute_enabled}
            className="min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm disabled:bg-slate-100"
          />
          <label className="flex min-h-[44px] items-center gap-2 text-xs text-slate-700">
            <input
              type="checkbox"
              checked={backupConfirmed}
              onChange={(e) => setBackupConfirmed(e.target.checked)}
              disabled={!rep.execute_enabled}
              className="h-4 w-4"
            />
            I confirm a verified recent database & object-storage backup exists.
          </label>
          <Button
            type="submit"
            disabled={!rep.execute_enabled || runMut.isPending}
            className="min-h-[44px]"
          >
            <Trash2 className="h-4 w-4" aria-hidden="true" />
            Execute Retention
          </Button>
        </form>
      </div>

      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-bold text-slate-900">Retention Run History</h2>
        {rep.runs.length === 0 ? (
          <p className="mt-2 text-sm text-slate-500">No retention runs recorded yet.</p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="min-w-full text-left text-xs text-slate-700">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500">
                  <th className="py-2 pr-3">ID</th>
                  <th className="py-2 pr-3">Mode</th>
                  <th className="py-2 pr-3">Started</th>
                  <th className="py-2 pr-3">Second Admin</th>
                  <th className="py-2">Counts</th>
                </tr>
              </thead>
              <tbody>
                {rep.runs.map((r) => (
                  <tr key={r.id} className="border-b border-slate-100">
                    <td className="py-2 pr-3 font-mono font-semibold">#{r.id}</td>
                    <td className="py-2 pr-3">
                      <StatusChip
                        label={r.mode}
                        tone={r.mode === "EXECUTE" ? "warning" : "info"}
                      />
                    </td>
                    <td className="py-2 pr-3">
                      {new Date(r.started_at).toLocaleString()}
                    </td>
                    <td className="py-2 pr-3">
                      {r.approved_by_second_admin
                        ? `Admin #${r.approved_by_second_admin}`
                        : "—"}
                    </td>
                    <td className="py-2 font-mono">{JSON.stringify(r.counts)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
