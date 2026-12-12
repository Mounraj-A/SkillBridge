import { CheckCircle2, Download, FileSearch, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  type AuditChainVerifyResponse,
  downloadAuditExport,
  useAuditLogsQuery,
  useVerifyAuditChainMutation,
} from "./api";

export function AdminAuditPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [actionFilter, setActionFilter] = useState("");
  const [entityFilter, setEntityFilter] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [entityIdFilter, setEntityIdFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [cursorId, setCursorId] = useState<number | undefined>(undefined);
  const [direction, setDirection] = useState<"older" | "newer">("older");

  const [verifyFromId, setVerifyFromId] = useState("");
  const [verifyToId, setVerifyToId] = useState("");
  const [verifyResult, setVerifyResult] = useState<AuditChainVerifyResponse | null>(
    null,
  );

  const queryParams = {
    action: actionFilter.trim() || undefined,
    entity: entityFilter.trim() || undefined,
    actor_role: roleFilter || undefined,
    entity_id: entityIdFilter.trim() || undefined,
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
    cursor_id: cursorId,
    direction,
    limit: 25,
  };

  const query = useAuditLogsQuery(queryParams);
  const verifyMut = useVerifyAuditChainMutation();

  const handleVerify = async (fromOverride?: number) => {
    try {
      const res = await verifyMut.mutateAsync({
        from_id: fromOverride ?? (verifyFromId ? Number(verifyFromId) : undefined),
        to_id: verifyToId ? Number(verifyToId) : undefined,
        batch_size: 500,
      });
      setVerifyResult(res);
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  const handleExport = async (fmt: "csv" | "json") => {
    try {
      await downloadAuditExport(queryParams, fmt);
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  if (query.isLoading) return <LoadingState />;
  if (query.error || !query.data) {
    const mapped = query.error ? mapApiError(query.error) : null;
    return (
      <ErrorState
        message={mapped?.backendMessage || mapped?.message || t("common.errorTitle")}
        onRetry={() => void query.refetch()}
      />
    );
  }

  const page = query.data;

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <FileSearch className="h-6 w-6 text-brand-600" aria-hidden="true" />
              {t("governance.audit.title")}
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {t("governance.audit.subtitle")}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              variant="secondary"
              onClick={() => void handleExport("csv")}
              className="min-h-[44px]"
            >
              <Download className="h-4 w-4" aria-hidden="true" />
              CSV
            </Button>
            <Button
              variant="secondary"
              onClick={() => void handleExport("json")}
              className="min-h-[44px]"
            >
              <Download className="h-4 w-4" aria-hidden="true" />
              JSON
            </Button>
          </div>
        </div>

        {/* Hash Chain Verification Controls */}
        <div className="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-4">
          <div className="flex flex-wrap items-end gap-3">
            <label className="text-xs font-medium text-slate-700">
              From ID
              <input
                type="number"
                min={1}
                value={verifyFromId}
                onChange={(e) => setVerifyFromId(e.target.value)}
                placeholder="Start"
                className="mt-1 block min-h-[44px] w-28 rounded-lg border border-slate-300 bg-white px-3 text-sm"
              />
            </label>
            <label className="text-xs font-medium text-slate-700">
              To ID
              <input
                type="number"
                min={1}
                value={verifyToId}
                onChange={(e) => setVerifyToId(e.target.value)}
                placeholder="Latest"
                className="mt-1 block min-h-[44px] w-28 rounded-lg border border-slate-300 bg-white px-3 text-sm"
              />
            </label>
            <Button
              onClick={() => void handleVerify()}
              disabled={verifyMut.isPending}
              className="min-h-[44px]"
            >
              {t("governance.audit.verifyChainBtn")}
            </Button>
            {verifyResult?.has_more && verifyResult.next_cursor_id && (
              <Button
                variant="secondary"
                onClick={() => void handleVerify(verifyResult.next_cursor_id ?? undefined)}
                className="min-h-[44px]"
              >
                Resume from ID {verifyResult.next_cursor_id}
              </Button>
            )}
          </div>

          {verifyResult && (
            <div
              className={`mt-3 rounded-lg border p-3 text-xs ${
                verifyResult.status === "intact"
                  ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                  : "border-rose-200 bg-rose-50 text-rose-900"
              }`}
            >
              <div className="flex items-center gap-2 font-bold">
                {verifyResult.status === "intact" ? (
                  <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <ShieldAlert className="h-4 w-4" aria-hidden="true" />
                )}
                Chain status: {verifyResult.status.toUpperCase()} ({verifyResult.checked_count}{" "}
                checked
                {verifyResult.range_start_id !== null
                  ? `, IDs ${verifyResult.range_start_id}..${verifyResult.range_end_id}`
                  : ""}
                )
              </div>
              {verifyResult.broken_at_id !== null && (
                <p className="mt-1 font-mono">
                  Broken at ID {verifyResult.broken_at_id} ({verifyResult.reason}) —
                  expected {verifyResult.expected_hash_prefix} vs actual{" "}
                  {verifyResult.actual_hash_prefix}
                </p>
              )}
              <p className="mt-1 text-slate-700">{verifyResult.external_anchoring_note}</p>
            </div>
          )}
        </div>

        {/* Filters */}
        <div className="mt-4 grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <input
            type="text"
            aria-label="Filter by action"
            placeholder="Action code"
            value={actionFilter}
            onChange={(e) => {
              setCursorId(undefined);
              setActionFilter(e.target.value);
            }}
            className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm"
          />
          <input
            type="text"
            aria-label="Filter by entity type"
            placeholder="Entity type"
            value={entityFilter}
            onChange={(e) => {
              setCursorId(undefined);
              setEntityFilter(e.target.value);
            }}
            className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm"
          />
          <select
            aria-label="Filter by actor role"
            value={roleFilter}
            onChange={(e) => {
              setCursorId(undefined);
              setRoleFilter(e.target.value);
            }}
            className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm"
          >
            <option value="">All roles</option>
            <option value="ADMIN">ADMIN</option>
            <option value="ASSESSOR">ASSESSOR</option>
            <option value="AWARDING_REVIEWER">AWARDING_REVIEWER</option>
            <option value="WORKER">WORKER</option>
          </select>
          <input
            type="text"
            aria-label="Filter by entity id"
            placeholder="Entity ID"
            value={entityIdFilter}
            onChange={(e) => {
              setCursorId(undefined);
              setEntityIdFilter(e.target.value);
            }}
            className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm"
          />
          <input
            type="date"
            aria-label="Date from"
            value={dateFrom}
            onChange={(e) => {
              setCursorId(undefined);
              setDateFrom(e.target.value);
            }}
            className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm"
          />
          <input
            type="date"
            aria-label="Date to"
            value={dateTo}
            onChange={(e) => {
              setCursorId(undefined);
              setDateTo(e.target.value);
            }}
            className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm"
          />
        </div>
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        {page.items.length === 0 ? (
          <EmptyState
            title="No matching audit events"
            description="Adjust filters or cursor position."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-left text-xs text-slate-700">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500">
                  <th className="py-2 pr-3">ID</th>
                  <th className="py-2 pr-3">Time</th>
                  <th className="py-2 pr-3">Action</th>
                  <th className="py-2 pr-3">Entity</th>
                  <th className="py-2 pr-3">Actor</th>
                  <th className="py-2 pr-3">Summary (IDs/Counts)</th>
                  <th className="py-2">Hash</th>
                </tr>
              </thead>
              <tbody>
                {page.items.map((item) => (
                  <tr key={item.id} className="border-b border-slate-100 align-top">
                    <td className="py-2 pr-3 font-mono font-semibold">{item.id}</td>
                    <td className="py-2 pr-3 whitespace-nowrap">
                      {new Date(item.created_at).toLocaleString()}
                    </td>
                    <td className="py-2 pr-3">
                      <StatusChip label={item.action} tone="info" />
                    </td>
                    <td className="py-2 pr-3 font-mono">
                      {item.entity}
                      {item.entity_id ? `#${item.entity_id}` : ""}
                    </td>
                    <td className="py-2 pr-3">
                      {item.actor_id ?? "system"}
                      {item.actor_role ? ` (${item.actor_role})` : ""}
                    </td>
                    <td className="py-2 pr-3 font-mono text-[11px] max-w-xs break-all">
                      {JSON.stringify(item.new_summary)}
                    </td>
                    <td className="py-2 font-mono text-[11px]">{item.hash_prefix}…</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="mt-4 flex flex-wrap justify-between gap-2">
          <Button
            variant="secondary"
            disabled={!cursorId}
            onClick={() => {
              setDirection("older");
              setCursorId(undefined);
            }}
            className="min-h-[44px]"
          >
            Latest Events
          </Button>
          {page.has_more && page.next_cursor_id && (
            <Button
              variant="secondary"
              onClick={() => {
                setDirection("older");
                setCursorId(page.next_cursor_id ?? undefined);
              }}
              className="min-h-[44px]"
            >
              Load Older (before ID {page.next_cursor_id})
            </Button>
          )}
        </div>
      </section>
    </div>
  );
}
