import { MapPin, ShieldAlert, ShieldCheck } from "lucide-react";
import { useTranslation } from "react-i18next";

import { StatusChip } from "../../components/StatusChip";
import { EvidenceCompletenessResponse } from "./types";

interface EvidenceCompletenessMeterProps {
  data: EvidenceCompletenessResponse;
  compact?: boolean;
}

export function EvidenceCompletenessMeter({
  data,
  compact = false,
}: EvidenceCompletenessMeterProps) {
  const { t } = useTranslation();
  const pct = Math.min(100, Math.max(0, Math.round(data.completeness_ratio * 100)));
  const verifiedCount = data.criteria_with_verified_evidence ?? 0;
  const verifiedPct = Math.min(
    100,
    Math.max(0, Math.round((data.verified_completeness_ratio ?? 0) * 100)),
  );

  return (
    <div
      data-testid="evidence-completeness-meter"
      className="rounded-xl border border-slate-200 bg-slate-50 p-3.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="space-y-0.5">
          <p className="text-xs font-bold text-slate-800">
            {t("assessor.evidence.completenessLabel", {
              covered: data.criteria_with_evidence,
              total: data.total_criteria,
              percent: pct,
            })}
          </p>
          <p className="text-[11px] font-semibold text-emerald-800">
            {t("assessor.evidence.verifiedCompletenessLabel", {
              verified: verifiedCount,
              total: data.total_criteria,
              percent: verifiedPct,
            })}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {data.media_consent_granted ? (
            <StatusChip label={t("assessor.evidence.mediaConsentOk")} tone="success" />
          ) : (
            <StatusChip label={t("assessor.evidence.mediaConsentMissing")} tone="danger" />
          )}
          {!compact && data.gps_consent_granted && (
            <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-800">
              <MapPin className="h-3 w-3" aria-hidden="true" />
              {t("assessor.evidence.gpsConsentActive")}
            </span>
          )}
        </div>
      </div>
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-label={t("assessor.evidence.completenessAria")}
        className="mt-2 h-2.5 w-full overflow-hidden rounded-full bg-slate-200"
      >
        <div
          className="h-full bg-emerald-600 transition-all"
          style={{ width: `${pct}%` }}
        />
      </div>
      {!compact && !data.media_consent_granted && (
        <div className="mt-2.5 flex items-center gap-2 text-xs font-semibold text-rose-800">
          <ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{t("assessor.evidence.consentBlockedNotice")}</span>
        </div>
      )}
      {!compact && data.media_consent_granted && (
        <div className="mt-2 flex items-center gap-1.5 text-[11px] text-slate-600">
          <ShieldCheck className="h-3.5 w-3.5 text-emerald-700" aria-hidden="true" />
          <span>{t("assessor.evidence.consentVerifiedHint")}</span>
        </div>
      )}
    </div>
  );
}
