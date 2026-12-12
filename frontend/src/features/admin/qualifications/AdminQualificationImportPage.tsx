import { AlertCircle, ArrowLeft, CheckCircle2, FileUp, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router-dom";

import { Button } from "../../../components/Button";
import { useToastStore } from "../../../components/toastStore";
import { mapApiError } from "../../../services/errorMapper";
import {
  ImportRowError,
  QualificationImportResponse,
  TradePackImportResponse,
  useImportQualificationMutation,
  useImportTradePackMutation,
  useTradePacksQuery,
} from "./api";

export function AdminQualificationImportPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const pushToast = useToastStore((s) => s.pushToast);
  const importMutation = useImportQualificationMutation();
  const tradePackMutation = useImportTradePackMutation();
  const tradePacksQuery = useTradePacksQuery();

  const [importMode, setImportMode] = useState<"qualification" | "tradepack">("qualification");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [dryRunResult, setDryRunResult] = useState<QualificationImportResponse | null>(null);
  const [packDryRunResult, setPackDryRunResult] = useState<TradePackImportResponse | null>(null);
  const [apiErrors, setApiErrors] = useState<ImportRowError[]>([]);
  const [fatalError, setFatalError] = useState<string | null>(null);

  const handleFileChange = (file: File | null) => {
    setSelectedFile(file);
    setDryRunResult(null);
    setPackDryRunResult(null);
    setApiErrors([]);
    setFatalError(null);
  };

  const extractRowErrorsFromAxios = (err: unknown): ImportRowError[] => {
    const maybeErr = err as { response?: { data?: { error?: { details?: { errors?: unknown } } } } };
    const list = maybeErr?.response?.data?.error?.details?.errors;
    if (!Array.isArray(list)) return [];
    return list.filter(
      (item): item is ImportRowError =>
        typeof item === "object" &&
        item !== null &&
        typeof (item as ImportRowError).row === "number" &&
        typeof (item as ImportRowError).field === "string" &&
        typeof (item as ImportRowError).message === "string",
    );
  };

  const handleDryRun = async () => {
    if (!selectedFile) return;
    setFatalError(null);
    setApiErrors([]);
    try {
      if (importMode === "tradepack") {
        const result = await tradePackMutation.mutateAsync({ file: selectedFile, dryRun: true });
        setPackDryRunResult(result);
        setApiErrors(result.errors);
      } else {
        const result = await importMutation.mutateAsync({ file: selectedFile, dryRun: true });
        setDryRunResult(result);
        setApiErrors(result.errors);
      }
    } catch (err) {
      const rowErrs = extractRowErrorsFromAxios(err);
      const mapped = mapApiError(err);
      setApiErrors(rowErrs);
      setFatalError(mapped.backendMessage || mapped.message);
      pushToast({
        variant: "error",
        title: t("admin.qualifications.importTitle"),
        message: mapped.backendMessage || mapped.message,
        traceId: mapped.traceId,
        code: mapped.code,
        status: mapped.status,
      });
    }
  };

  const handleCommitImport = async () => {
    if (!selectedFile) return;
    if (importMode === "tradepack" && !packDryRunResult?.valid) return;
    if (importMode === "qualification" && !dryRunResult?.valid) return;
    setFatalError(null);
    try {
      if (importMode === "tradepack") {
        const result = await tradePackMutation.mutateAsync({ file: selectedFile, dryRun: false });
        pushToast({
          variant: "success",
          title: t("admin.qualifications.tradePackTitle", { defaultValue: "Import Trade Pack" }),
          message: t("admin.qualifications.tradePackSuccess", {
            code: result.code ?? "",
            version: result.version ?? "",
            defaultValue: `Imported trade pack ${result.code ?? ""} v${result.version ?? ""} (DRAFT, embeddings PENDING).`,
          }),
        });
        setSelectedFile(null);
        setPackDryRunResult(null);
      } else {
        const result = await importMutation.mutateAsync({ file: selectedFile, dryRun: false });
        pushToast({
          variant: "success",
          title: t("admin.qualifications.importTitle"),
          message: t("admin.qualifications.importSuccess", {
            code: result.qualification_code ?? "",
            version: result.version ?? "",
          }),
        });
        navigate("/admin/qualifications");
      }
    } catch (err) {
      const rowErrs = extractRowErrorsFromAxios(err);
      const mapped = mapApiError(err);
      setApiErrors(rowErrs);
      setFatalError(mapped.backendMessage || mapped.message);
      pushToast({
        variant: "error",
        title: t("admin.qualifications.importTitle"),
        message: mapped.backendMessage || mapped.message,
        traceId: mapped.traceId,
        code: mapped.code,
        status: mapped.status,
      });
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <Link
          to="/admin/qualifications"
          className="inline-flex min-h-[40px] items-center gap-1.5 text-sm font-semibold text-brand-700 hover:underline"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          <span>{t("admin.qualifications.backToList")}</span>
        </Link>
      </div>

      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <FileUp className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("admin.qualifications.importTitle")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("admin.qualifications.importSubtitle")}</p>
        <p className="mt-2 text-xs text-slate-500">{t("admin.qualifications.importLimits")}</p>

        <div className="mt-4 flex flex-wrap gap-2" role="tablist" aria-label="Import mode">
          <Button
            type="button"
            role="tab"
            aria-selected={importMode === "qualification"}
            variant={importMode === "qualification" ? "primary" : "secondary"}
            onClick={() => {
              setImportMode("qualification");
              handleFileChange(null);
            }}
          >
            {t("admin.qualifications.singleQualModeBtn", {
              defaultValue: "Qualification Only (JSON / CSV)",
            })}
          </Button>
          <Button
            type="button"
            role="tab"
            aria-selected={importMode === "tradepack"}
            variant={importMode === "tradepack" ? "primary" : "secondary"}
            onClick={() => {
              setImportMode("tradepack");
              handleFileChange(null);
            }}
          >
            {t("admin.qualifications.tradePackModeBtn", {
              defaultValue: "Trade Pack Bundle (.json)",
            })}
          </Button>
        </div>

        <div className="mt-5 space-y-4">
          <div>
            <label
              htmlFor="qualification-import-file"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("admin.qualifications.chooseImportFile")}
            </label>
            <input
              id="qualification-import-file"
              type="file"
              accept={importMode === "tradepack" ? ".json" : ".json,.csv"}
              onChange={(e) => handleFileChange(e.target.files?.[0] ?? null)}
              className="block w-full rounded-xl border border-slate-300 bg-slate-50 p-3 text-sm"
            />
          </div>

          <div className="flex flex-wrap gap-3">
            <Button
              type="button"
              variant="secondary"
              disabled={!selectedFile || importMutation.isPending || tradePackMutation.isPending}
              onClick={() => void handleDryRun()}
            >
              <ShieldCheck className="h-4 w-4" aria-hidden="true" />
              <span>{t("admin.qualifications.dryRunBtn")}</span>
            </Button>

            <Button
              type="button"
              variant="primary"
              disabled={
                !selectedFile ||
                (importMode === "tradepack" ? !packDryRunResult?.valid : !dryRunResult?.valid) ||
                importMutation.isPending ||
                tradePackMutation.isPending
              }
              onClick={() => void handleCommitImport()}
            >
              <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
              <span>{t("admin.qualifications.commitImportBtn")}</span>
            </Button>
          </div>
        </div>
      </section>

      {/* Dry-run & Validation Report */}
      {(dryRunResult || packDryRunResult || apiErrors.length > 0 || fatalError) && (
        <section
          aria-live="polite"
          className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
        >
          <h2 className="text-lg font-bold text-slate-900">
            {t("admin.qualifications.validationReportTitle")}
          </h2>

          {fatalError && (
            <div
              role="alert"
              className="mt-3 flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-900"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{fatalError}</span>
            </div>
          )}

          {dryRunResult?.valid && (
            <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-950">
              <p className="font-bold">{t("admin.qualifications.dryRunPassed")}</p>
              <p className="mt-1">
                {dryRunResult.qualification_code} — v{dryRunResult.version} (
                {dryRunResult.summary.nos ?? 0} NOS, {dryRunResult.summary.criteria ?? 0}{" "}
                {t("admin.qualifications.criteriaCount")}, {dryRunResult.summary.rubrics ?? 0}{" "}
                {t("admin.qualifications.rubricsCount")})
              </p>
            </div>
          )}

          {packDryRunResult?.valid && (
            <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-950">
              <p className="font-bold">{t("admin.qualifications.dryRunPassed")}</p>
              <p className="mt-1">
                {packDryRunResult.code} — v{packDryRunResult.version} ({packDryRunResult.trade}) ·{" "}
                {packDryRunResult.summary.nos ?? 0} NOS, {packDryRunResult.summary.criteria ?? 0}{" "}
                {t("admin.qualifications.criteriaCount")},{" "}
                {packDryRunResult.summary.skills ?? 0} taxonomy skills,{" "}
                {packDryRunResult.summary.modules ?? 0} modules
              </p>
              <p className="mt-1 text-xs text-emerald-900">
                SHA-256: <span className="font-mono">{packDryRunResult.content_sha256}</span>
              </p>
            </div>
          )}

          {apiErrors.length > 0 && (
            <div className="mt-4">
              <p className="mb-2 text-sm font-semibold text-red-800">
                {t("admin.qualifications.rowErrorsFound", { count: apiErrors.length })}
              </p>
              <div className="overflow-x-auto rounded-xl border border-red-200">
                <table className="min-w-full divide-y divide-red-200 text-left text-sm">
                  <thead className="bg-red-50 text-xs font-bold uppercase text-red-900">
                    <tr>
                      <th className="px-4 py-2.5">{t("admin.qualifications.colRow")}</th>
                      <th className="px-4 py-2.5">{t("admin.qualifications.colField")}</th>
                      <th className="px-4 py-2.5">{t("admin.qualifications.colMessage")}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-red-100 bg-white text-slate-800">
                    {apiErrors.map((err, idx) => (
                      <tr key={`${err.row}-${err.field}-${idx}`}>
                        <td className="px-4 py-2 font-mono font-semibold">{err.row}</td>
                        <td className="px-4 py-2 font-mono">{err.field}</td>
                        <td className="px-4 py-2">{err.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>
      )}

      {tradePacksQuery.data && tradePacksQuery.data.length > 0 && (
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h2 className="text-lg font-bold text-slate-900">
            {t("admin.qualifications.importedPacksTitle", {
              defaultValue: "Imported Trade Packs",
            })}
          </h2>
          <div className="mt-3 overflow-x-auto">
            <table className="min-w-full text-left text-xs text-slate-700">
              <thead>
                <tr className="border-b border-slate-200 text-slate-600">
                  <th className="py-2 pr-3">Code / Version</th>
                  <th className="py-2 pr-3">Trade</th>
                  <th className="py-2 pr-3">Taxonomy</th>
                  <th className="py-2">Canonical SHA-256</th>
                </tr>
              </thead>
              <tbody>
                {tradePacksQuery.data.map((tp) => (
                  <tr key={tp.id} className="border-b border-slate-100">
                    <td className="py-2 pr-3 font-semibold text-slate-900">
                      {tp.code} v{tp.version} {tp.is_illustrative ? "(ILLUSTRATIVE)" : ""}
                    </td>
                    <td className="py-2 pr-3 font-mono">{tp.trade}</td>
                    <td className="py-2 pr-3">{tp.taxonomy_version ?? "—"}</td>
                    <td className="py-2 font-mono text-[11px]">{tp.content_sha256.slice(0, 16)}…</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
