import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";

export interface OfflinePackageRubricLevel {
  id: number;
  label: string;
  description: string;
  score_value: string | number | null;
  outcome_value: string | null;
  sort_order: number;
}

export interface OfflinePackageRubric {
  id: number;
  title: string;
  notes: string | null;
  levels: OfflinePackageRubricLevel[];
}

export interface OfflinePackageCriterion {
  id: number;
  nos_id: number;
  criterion_code: string;
  description: string;
  scoring_type: "NUMERIC" | "CATEGORICAL" | "PASS_FAIL";
  max_score: string | number | null;
  required_level: string | number | null;
  mandatory: boolean;
  safety_critical: boolean;
  allowed_outcomes: string[] | null;
  sort_order: number;
  rubric: OfflinePackageRubric | null;
}

export interface OfflinePackageTask {
  id: number;
  nos_id: number;
  nos_code: string;
  title: string;
  sort_order: number;
  criteria: OfflinePackageCriterion[];
}

export interface OfflinePackageResult {
  id: number;
  criterion_id: number;
  task_id: number;
  score: string | number | null;
  outcome: string | null;
  observation: string | null;
  is_borderline: boolean;
  needs_more_evidence: boolean;
  version: number;
  client_id: string | null;
  updated_at: string;
}

export interface OfflinePackageObservation {
  id: number;
  task_id: number;
  criterion_id: number | null;
  text: string;
  author_id: number;
  created_at: string;
}

export interface OfflinePackageAssignment {
  id: number;
  status: string;
  mode: string;
  scheduled_at: string | null;
  duration_minutes: number;
  venue: string | null;
  instructions: string | null;
  qualification_id: number;
  qualification_code: string;
  qualification_title: string;
  qualification_version_id: number;
  qualification_version: string;
  worker_display_name: string;
  worker_trade: string | null;
}

export interface OfflinePackagePayload {
  package_version: string;
  etag: string;
  generated_at: string;
  expires_at: string;
  ttl_days: number;
  assignment: OfflinePackageAssignment;
  tasks: OfflinePackageTask[];
  existing_results: OfflinePackageResult[];
  existing_observations: OfflinePackageObservation[];
}

export async function downloadOfflinePackage(
  assignmentId: number,
  ifNoneMatch?: string | null,
): Promise<{ notModified: true; etag: string } | { notModified: false; data: OfflinePackagePayload }> {
  const res = await apiClient.get<ApiEnvelope<OfflinePackagePayload>>(
    `/assessments/${assignmentId}/offline-package`,
    {
      headers: ifNoneMatch ? { "If-None-Match": ifNoneMatch } : undefined,
      validateStatus: (status) => status === 200 || status === 304,
    },
  );
  if (res.status === 304) {
    return {
      notModified: true,
      etag: (res.headers["etag"] as string | undefined) ?? ifNoneMatch ?? "",
    };
  }
  if (!res.data?.data) {
    throw new Error("Missing offline package response payload.");
  }
  return { notModified: false, data: res.data.data };
}

export async function checkOfflinePackageEtag(
  assignmentId: number,
): Promise<{ etag: string | null; expiresAt: string | null }> {
  const res = await apiClient.head(`/assessments/${assignmentId}/offline-package`);
  return {
    etag: (res.headers["etag"] as string | undefined) ?? null,
    expiresAt: (res.headers["x-package-expires-at"] as string | undefined) ?? null,
  };
}
