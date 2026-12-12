import { AlertCircle, CheckCircle2, FileCheck2, ShieldAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router-dom";

import { LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { mapApiError } from "../../services/errorMapper";
import { type PublicVerifyReport, verifyPublicReportToken } from "./api";

export function PublicVerifyPage() {
  const { token } = useParams<{ token: string }>();
  const { t } = useTranslation();

  const [loading, setLoading] = useState(true);
  const [record, setRecord] = useState<PublicVerifyReport | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const load = async () => {
      if (!token) {
        setErrorMsg(t("reports.verify.notFoundBody"));
        setLoading(false);
        return;
      }
      setLoading(true);
      setErrorMsg(null);
      try {
        const res = await verifyPublicReportToken(token);
        if (active) setRecord(res);
      } catch (err) {
        const mapped = mapApiError(err);
        if (active) {
          setErrorMsg(mapped.backendMessage || t("reports.verify.notFoundBody"));
        }
      } finally {
        if (active) setLoading(false);
      }
    };
    void load();
    return () => {
      active = false;
    };
  }, [token, t]);

  if (loading) {
    return (
      <main className="mx-auto max-w-2xl p-6">
        <LoadingState />
      </main>
    );
  }

  return (
    <main className="mx-auto max-w-2xl space-y-6 p-4 sm:p-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <FileCheck2 className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("reports.verify.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("reports.verify.subtitle")}</p>

        <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-950">
          <div className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <p>{t("reports.disclaimer")}</p>
          </div>
        </div>
      </section>

      {errorMsg || !record ? (
        <section className="rounded-2xl border border-rose-200 bg-rose-50 p-6 text-rose-950 shadow-sm">
          <div className="flex items-start gap-3">
            <AlertCircle className="mt-0.5 h-6 w-6 shrink-0 text-rose-700" aria-hidden="true" />
            <div>
              <h2 className="text-lg font-bold">{t("reports.verify.notFoundTitle")}</h2>
              <p className="mt-1 text-sm">{errorMsg || t("reports.verify.notFoundBody")}</p>
            </div>
          </div>
        </section>
      ) : (
        <section className="rounded-2xl border border-emerald-200 bg-white p-6 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-4">
            <div className="flex items-center gap-2 text-emerald-800">
              <CheckCircle2 className="h-6 w-6" aria-hidden="true" />
              <h2 className="text-lg font-bold">{t("reports.verify.validHeading")}</h2>
            </div>
            <StatusChip label={record.neutral_decision_label} tone="success" />
          </div>

          <dl className="mt-4 grid gap-4 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("reports.verify.reportIdLabel")}
              </dt>
              <dd className="mt-1 font-bold text-slate-900">
                #{record.report_id} (v{record.version})
              </dd>
            </div>
            <div>
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("reports.verify.decisionDateLabel")}
              </dt>
              <dd className="mt-1 font-medium text-slate-900">
                {new Date(record.decision_date).toLocaleDateString()}
              </dd>
            </div>
            <div className="sm:col-span-2">
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("reports.common.qualification")}
              </dt>
              <dd className="mt-1 font-medium text-slate-900">
                {record.qualification_title} (v{record.qualification_version})
              </dd>
            </div>
            <div className="sm:col-span-2">
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("reports.common.contentHash")}
              </dt>
              <dd className="mt-1 break-all font-mono text-xs text-slate-800">
                {record.content_hash}
              </dd>
            </div>
            <div>
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("reports.verify.reviewerPdfHashLabel")}
              </dt>
              <dd className="mt-1 break-all font-mono text-xs text-slate-800">
                {record.pdf_sha256 ?? "—"}
              </dd>
            </div>
            <div>
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("reports.verify.workerPdfHashLabel")}
              </dt>
              <dd className="mt-1 break-all font-mono text-xs text-slate-800">
                {record.worker_pdf_sha256 ?? "—"}
              </dd>
            </div>
            <div>
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("reports.verify.expiresLabel")}
              </dt>
              <dd className="mt-1 text-xs text-slate-700">
                {new Date(record.expires_at).toLocaleDateString()}
              </dd>
            </div>
          </dl>

          <p className="mt-4 border-t border-slate-100 pt-3 text-xs text-slate-600">
            {record.disclaimer}
          </p>
        </section>
      )}
    </main>
  );
}
