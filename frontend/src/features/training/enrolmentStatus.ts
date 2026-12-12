import type { ChipTone } from "../../components/StatusChip";
import type { EnrolmentStatus, ProofReviewStatus, ProofScanStatus } from "./api";

export const ENROLMENT_STATUS_META: Record<
  EnrolmentStatus,
  { labelKey: string; tone: ChipTone }
> = {
  REQUESTED: { labelKey: "trainingEnrolment.statuses.REQUESTED", tone: "warning" },
  ENROLLED: { labelKey: "trainingEnrolment.statuses.ENROLLED", tone: "info" },
  IN_PROGRESS: { labelKey: "trainingEnrolment.statuses.IN_PROGRESS", tone: "info" },
  COMPLETION_CLAIMED: {
    labelKey: "trainingEnrolment.statuses.COMPLETION_CLAIMED",
    tone: "warning",
  },
  COMPLETED: { labelKey: "trainingEnrolment.statuses.COMPLETED", tone: "success" },
  WITHDRAWN: { labelKey: "trainingEnrolment.statuses.WITHDRAWN", tone: "neutral" },
  DECLINED: { labelKey: "trainingEnrolment.statuses.DECLINED", tone: "danger" },
};

export function proofReviewTone(status: ProofReviewStatus): ChipTone {
  switch (status) {
    case "ACCEPTED":
      return "success";
    case "REJECTED":
      return "danger";
    case "PENDING":
    default:
      return "warning";
  }
}

export function proofScanTone(status: ProofScanStatus): ChipTone {
  switch (status) {
    case "CLEAN":
      return "success";
    case "SKIPPED_DEV":
      return "info";
    case "INFECTED":
    case "SCAN_FAILED":
    default:
      return "danger";
  }
}
