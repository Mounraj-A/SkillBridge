import type { ChipTone } from "../../components/StatusChip";

export function verificationStatusLabel(
  status: string,
  t: (key: string, opts?: Record<string, unknown>) => string,
): { label: string; tone: ChipTone } {
  switch (status) {
    case "VERIFIED":
      return {
        label: t("assessor.evidence.statusVerified", {
          defaultValue: "Accepted as evidence for this criterion",
        }),
        tone: "success",
      };
    case "REJECTED":
      return {
        label: t("assessor.evidence.statusRejected", { defaultValue: "Not accepted" }),
        tone: "danger",
      };
    case "ADDITIONAL_EVIDENCE_REQUIRED":
      return {
        label: t("assessor.evidence.statusAdditionalRequired", {
          defaultValue: "More evidence needed",
        }),
        tone: "warning",
      };
    case "PENDING_VERIFICATION":
      return {
        label: t("assessor.evidence.statusPendingVerification", {
          defaultValue: "Pending verification",
        }),
        tone: "info",
      };
    case "PROCESSING":
      return {
        label: t("assessor.evidence.statusProcessing", { defaultValue: "Processing" }),
        tone: "info",
      };
    case "UPLOAD_FAILED":
    case "PROCESSING_FAILED":
      return { label: status, tone: "danger" };
    case "SUPERSEDED":
      return {
        label: t("assessor.evidence.statusSuperseded", { defaultValue: "Superseded" }),
        tone: "neutral",
      };
    default:
      return { label: status, tone: "neutral" };
  }
}
