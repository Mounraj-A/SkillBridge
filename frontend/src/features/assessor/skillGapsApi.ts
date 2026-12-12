import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";

export type GapRunStatus = "DRAFT" | "RETURNED" | "SUPERSEDED" | "APPROVED";
export type GapCriterionStatus =
  | "DEMONSTRATED"
  | "PARTIALLY_DEMONSTRATED"
  | "GAP_IDENTIFIED"
  | "PENDING_VERIFICATION";

export interface SkillGapNosSummary {
  nos_id: number;
  nos_code: string;
  nos_title: string;
  total_criteria: number;
  demonstrated_count: number;
  partially_demonstrated_count: number;
  gap_identified_count: number;
  pending_verification_count: number;
}

export interface SkillGapCriticalItem {
  criterion_id: number;
  criterion_code: string;
  nos_code: string;
  status: GapCriterionStatus;
  is_mandatory: boolean;
  is_safety_critical: boolean;
  critical_reason: string;
}

export interface SkillGapResultItem {
  id: number;
  run_id: number;
  criterion_id: number;
  criterion_code: string;
  criterion_description: string;
  nos_id: number;
  nos_code: string;
  nos_title: string;
  scoring_type: string;
  status: GapCriterionStatus;
  is_mandatory: boolean;
  is_safety_critical: boolean;
  critical: boolean;
  critical_reason: string | null;
  data_quality_warning: string | null;
  required_level: string | number | null;
  assessed_score: string | number | null;
  assessed_outcome: string | null;
  rubric_level_label: string | null;
  verified_evidence_ids: number[];
  worker_reason_code: string;
  explanation: string;
}

export interface SkillGapRunSummary {
  total_criteria: number;
  demonstrated_count: number;
  partially_demonstrated_count: number;
  gap_identified_count: number;
  pending_verification_count: number;
  data_quality_warning_count: number;
  critical_items: SkillGapCriticalItem[];
  nos_summaries: SkillGapNosSummary[];
}

export interface SkillGapRunMeta {
  id: number;
  assignment_id: number;
  run_number: number;
  status: GapRunStatus;
  engine_version: string;
  input_fingerprint: string;
  total_criteria: number;
  demonstrated_count: number;
  partially_demonstrated_count: number;
  gap_identified_count: number;
  pending_verification_count: number;
  data_quality_warning_count: number;
  generated_at: string;
  approved_at: string | null;
  returned_at: string | null;
}

export interface SkillGapRunRead {
  id: number;
  assignment_id: number;
  assignment_status: string;
  worker_id: number;
  qualification_id: number;
  qualification_version_id: number;
  qualification_version: string | number;
  qualification_code: string;
  qualification_title: string;
  run_number: number;
  status: GapRunStatus;
  engine_version: string;
  input_fingerprint: string;
  generated_by: number;
  generated_at: string;
  approved_by: number | null;
  approved_at: string | null;
  approval_comment: string | null;
  acknowledge_pending: boolean;
  returned_by: number | null;
  returned_at: string | null;
  return_comment: string | null;
  summary: SkillGapRunSummary;
  results: SkillGapResultItem[];
  disclaimer: string;
}

export interface AssessmentSkillGapsResponse {
  assignment_id: number;
  assignment_status: string;
  qualification_code: string;
  qualification_title: string;
  qualification_version: string | number;
  latest_run: SkillGapRunRead | null;
  runs: SkillGapRunMeta[];
}

function unwrapData<T>(payload: ApiEnvelope<T>): T {
  if (payload.data === null || payload.data === undefined) {
    throw new Error("Missing response payload.");
  }
  return payload.data;
}

export async function fetchAssessmentSkillGaps(
  assignmentId: number,
): Promise<AssessmentSkillGapsResponse> {
  const res = await apiClient.get<ApiEnvelope<AssessmentSkillGapsResponse>>(
    `/assessments/${assignmentId}/skill-gaps`,
  );
  return unwrapData(res.data);
}

export async function analyzeAssignmentSkillGaps(
  assignmentId: number,
): Promise<SkillGapRunRead> {
  const res = await apiClient.post<ApiEnvelope<SkillGapRunRead>>(
    `/skill-gaps/analyze/${assignmentId}`,
  );
  return unwrapData(res.data);
}

export async function approveSkillGapRun(
  runId: number,
  payload: { acknowledge_pending: boolean; comment?: string },
): Promise<SkillGapRunRead> {
  const res = await apiClient.post<ApiEnvelope<SkillGapRunRead>>(
    `/skill-gaps/runs/${runId}/approve`,
    payload,
  );
  return unwrapData(res.data);
}

export async function returnSkillGapRun(
  runId: number,
  payload: { comment?: string },
): Promise<SkillGapRunRead> {
  const res = await apiClient.post<ApiEnvelope<SkillGapRunRead>>(
    `/skill-gaps/runs/${runId}/return`,
    payload,
  );
  return unwrapData(res.data);
}

export function useAssessmentSkillGapsQuery(assignmentId: number) {
  return useQuery({
    queryKey: ["assessor", "skill-gaps", assignmentId],
    queryFn: () => fetchAssessmentSkillGaps(assignmentId),
    enabled: Number.isFinite(assignmentId) && assignmentId > 0,
  });
}

export function useAnalyzeSkillGapsMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => analyzeAssignmentSkillGaps(assignmentId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor", "skill-gaps", assignmentId] });
      void qc.invalidateQueries({ queryKey: ["assessor", "checklist", assignmentId] });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidate", assignmentId] });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidates"] });
    },
  });
}

export function useApproveSkillGapRunMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (args: { runId: number; acknowledge_pending: boolean; comment?: string }) =>
      approveSkillGapRun(args.runId, {
        acknowledge_pending: args.acknowledge_pending,
        comment: args.comment,
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor", "skill-gaps", assignmentId] });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidate", assignmentId] });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidates"] });
    },
  });
}

export function useReturnSkillGapRunMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (args: { runId: number; comment?: string }) =>
      returnSkillGapRun(args.runId, { comment: args.comment }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor", "skill-gaps", assignmentId] });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidate", assignmentId] });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidates"] });
    },
  });
}
