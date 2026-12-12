import axios from "axios";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { API_BASE_URL, apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";

export type ReportStatus = "DRAFT" | "SUBMITTED" | "SUPERSEDED" | "FINAL";
export type PdfStatus = "PENDING" | "READY" | "FAILED";
export type ReportDecisionValue = "APPROVED" | "REJECTED" | "REASSESSMENT_REQUIRED";

export interface ReportDecisionRead {
  id: number;
  report_id: number;
  assignment_id: number;
  decision: ReportDecisionValue;
  comment: string | null;
  comment_for_worker: string | null;
  decided_by: number;
  decided_at: string;
  decider_role: string;
}

export interface AwardingReviewerAssignment {
  id: number;
  assignment_id: number;
  reviewer_user_id: number;
  reviewer_name: string;
  reviewer_email: string | null;
  active: boolean;
  created_at: string;
  deactivated_at: string | null;
}

export interface ReviewerEvidenceRef {
  evidence_id: number;
  evidence_type: string;
  verification_status: string;
  verified_at: string | null;
}

export interface ReviewerCriterionSnapshot {
  criterion_id: number;
  criterion_code: string;
  criterion_description: string;
  nos_id: number;
  nos_code: string;
  nos_title: string;
  scoring_type: string;
  mandatory: boolean;
  safety_critical: boolean;
  required_item: boolean;
  recorded_score: string | null;
  recorded_outcome: string | null;
  rubric_level_label: string | null;
  competency_status: string;
  reason: string | null;
  data_quality_warning: string | null;
  verified_evidence_refs: ReviewerEvidenceRef[];
}

export interface ReviewerSnapshotPayload {
  disclaimer: string;
  authority_notice: string;
  worker_display_name: string;
  worker_trade: string | null;
  qualification: {
    qualification_id: number;
    code: string;
    title: string;
    version_id: number;
    version: string;
    nsqf_level: number | null;
    is_illustrative: boolean;
  };
  assessment: {
    assignment_id: number;
    mode: string;
    venue: string | null;
    scheduled_at: string | null;
    started_at: string | null;
    submitted_at: string | null;
    assessor_display_name: string;
  };
  gap_summary: {
    gap_run_id: number;
    run_number: number;
    engine_version: string;
    approved_at: string | null;
    acknowledge_pending: boolean;
    approval_comment: string | null;
    total_criteria: number;
    demonstrated_count: number;
    partially_demonstrated_count: number;
    gap_identified_count: number;
    pending_verification_count: number;
    data_quality_warning_count: number;
  };
  criteria: ReviewerCriterionSnapshot[];
  observations: Array<{
    observation_id: number;
    task_id: number | null;
    criterion_id: number | null;
    text: string;
    created_at: string;
  }>;
  observations_truncated: boolean;
  training_recommendations: Array<{
    recommendation_id: number;
    module_code: string;
    module_revision: string;
    module_title: string;
    provider_name: string | null;
    duration_hours: string | null;
    mode: string;
    decision_reason: string | null;
  }>;
  approval_history: Array<{
    from_status?: string | null;
    to_status?: string;
    event?: string;
    reason?: string | null;
    actor_role?: string;
    at: string;
  }>;
  decision_summary: {
    decision: ReportDecisionValue;
    neutral_label: string;
    decided_at: string;
    comment?: string | null;
    comment_for_worker?: string | null;
  } | null;
}

export interface AssessmentReportSummary {
  id: number;
  assignment_id: number;
  assignment_status: string;
  version: number;
  status: ReportStatus;
  pdf_status: PdfStatus;
  failure_reason: string | null;
  content_hash: string;
  pdf_sha256: string | null;
  worker_pdf_sha256: string | null;
  template_version: string;
  engine_version: string;
  generated_at: string;
  submitted_at: string | null;
  submission_acknowledged: boolean;
  awaiting_reviewer_assignment: boolean;
  decision: ReportDecisionRead | null;
  disclaimer: string;
}

export interface AssessmentReportDetail extends AssessmentReportSummary {
  source_ids: Record<string, unknown>;
  reviewer_snapshot: ReviewerSnapshotPayload;
  assigned_reviewers: AwardingReviewerAssignment[];
}

export interface AssessmentReportsWorkspace {
  assignment_id: number;
  assignment_status: string;
  has_approved_gap_run: boolean;
  latest_report: AssessmentReportDetail | null;
  history: AssessmentReportSummary[];
}

export interface ReviewerQueueItem {
  report_id: number;
  assignment_id: number;
  assignment_status: string;
  version: number;
  report_status: ReportStatus;
  pdf_status: PdfStatus;
  worker_display_name: string;
  qualification_code: string;
  qualification_title: string;
  qualification_version: string;
  is_illustrative: boolean;
  submitted_at: string | null;
  decision: ReportDecisionRead | null;
  content_hash: string;
  disclaimer: string;
}

export interface ReportDownloadUrl {
  report_id: number;
  audience: "REVIEWER" | "WORKER";
  url: string;
  expires_in_seconds: number;
  sha256: string;
}

export interface WorkerCriterionItemSnapshot {
  criterion_description: string;
  status: string;
  status_label: string;
  is_required_item: boolean;
  worker_reason: string;
}

export interface WorkerSnapshotPayload {
  disclaimer: string;
  authority_notice: string;
  preferred_language: string;
  worker_display_name: string;
  worker_trade: string | null;
  qualification_code: string;
  qualification_title: string;
  qualification_version: string;
  is_illustrative: boolean;
  nos_groups: Array<{
    nos_title: string;
    items: WorkerCriterionItemSnapshot[];
  }>;
  training_titles: string[];
  approval_status: {
    decision: ReportDecisionValue;
    neutral_decision_label: string;
    public_decision_label: string;
    decided_at: string;
    comment_for_worker: string | null;
  } | null;
}

export interface WorkerReportItem {
  report_id: number;
  assignment_id: number;
  version: number;
  qualification_title: string;
  qualification_version: string;
  is_illustrative: boolean;
  decision: ReportDecisionValue;
  neutral_decision_label: string;
  decided_at: string;
  comment_for_worker: string | null;
  worker_snapshot: WorkerSnapshotPayload;
  pdf_ready: boolean;
  disclaimer: string;
}

export interface PublicVerifyReport {
  valid: boolean;
  report_id: number;
  version: number;
  decision_date: string;
  qualification_title: string;
  qualification_version: string;
  neutral_decision_label: string;
  content_hash: string;
  pdf_sha256: string | null;
  worker_pdf_sha256: string | null;
  expires_at: string;
  disclaimer: string;
}

export interface AdminReportRow {
  report_id: number;
  assignment_id: number;
  assignment_status: string;
  version: number;
  status: ReportStatus;
  pdf_status: PdfStatus;
  failure_reason: string | null;
  awaiting_reviewer_assignment: boolean;
  assigned_reviewer_count: number;
  content_hash: string;
  pdf_sha256: string | null;
  worker_pdf_sha256: string | null;
  generated_at: string;
  submitted_at: string | null;
  decision: ReportDecisionValue | null;
  decided_at: string | null;
  verification_token_id: number | null;
  verification_token_expires_at: string | null;
  verification_token_revoked_at: string | null;
  verification_token_use_count: number;
}

export interface AdminReviewerUser {
  id: number;
  name: string;
  email: string | null;
  mobile: string | null;
  status: string;
  mfa_enabled: boolean;
  created_at: string;
}

export const reportKeys = {
  workspace: (assignmentId: number) => ["reports", "workspace", assignmentId] as const,
  detail: (reportId: number) => ["reports", "detail", reportId] as const,
  reviewerQueue: ["reports", "reviewerQueue"] as const,
  workerReports: ["reports", "workerMe"] as const,
  adminReviewers: ["reports", "adminReviewers"] as const,
  adminList: (filters: { status?: string; pdf_status?: string }) =>
    ["reports", "adminList", filters] as const,
};

// Public unauthenticated client with NO auth headers and NO cookies.
const publicVerifyClient = axios.create({
  baseURL: API_BASE_URL,
  withCredentials: false,
  headers: { "Content-Type": "application/json" },
});

export async function verifyPublicReportToken(token: string): Promise<PublicVerifyReport> {
  const res = await publicVerifyClient.get<ApiEnvelope<PublicVerifyReport>>(
    `/verify/${encodeURIComponent(token)}`,
  );
  if (!res.data.data) throw new Error("Missing verification record");
  return res.data.data;
}

export function useAssessmentReportsWorkspaceQuery(assignmentId: number) {
  return useQuery({
    queryKey: reportKeys.workspace(assignmentId),
    enabled: assignmentId > 0,
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<AssessmentReportsWorkspace>>(
        `/reports/assessments/${assignmentId}`,
      );
      if (!res.data.data) throw new Error("Missing report workspace");
      return res.data.data;
    },
    refetchInterval: (query) => {
      const latest = query.state.data?.latest_report;
      return latest?.pdf_status === "PENDING" ? 2500 : false;
    },
  });
}

export function useGenerateReportMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const res = await apiClient.post<ApiEnvelope<AssessmentReportDetail>>(
        `/reports/assessments/${assignmentId}/generate`,
      );
      if (!res.data.data) throw new Error("Missing generated report");
      return res.data.data;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: reportKeys.workspace(assignmentId) });
    },
  });
}

export function useRetryReportPdfMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (reportId: number) => {
      const res = await apiClient.post<ApiEnvelope<AssessmentReportDetail>>(
        `/reports/${reportId}/retry-pdf`,
      );
      if (!res.data.data) throw new Error("Missing retried report");
      return res.data.data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: reportKeys.workspace(assignmentId) });
      void qc.invalidateQueries({ queryKey: reportKeys.detail(data.id) });
      void qc.invalidateQueries({ queryKey: ["reports", "adminList"] });
    },
  });
}

export function useSubmitReportMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: { reportId: number; acknowledge: boolean; expectedVersion: number }) => {
      const res = await apiClient.post<ApiEnvelope<AssessmentReportDetail>>(
        `/reports/${payload.reportId}/submit`,
        { acknowledge: payload.acknowledge, expected_version: payload.expectedVersion },
      );
      if (!res.data.data) throw new Error("Missing submitted report");
      return res.data.data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: reportKeys.workspace(assignmentId) });
      void qc.invalidateQueries({ queryKey: reportKeys.detail(data.id) });
    },
  });
}

export function useWithdrawReportMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (reportId: number) => {
      const res = await apiClient.post<ApiEnvelope<AssessmentReportDetail>>(
        `/reports/${reportId}/withdraw`,
      );
      if (!res.data.data) throw new Error("Missing withdrawn report");
      return res.data.data;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: reportKeys.workspace(assignmentId) });
    },
  });
}

export function useReportDetailQuery(reportId: number) {
  return useQuery({
    queryKey: reportKeys.detail(reportId),
    enabled: reportId > 0,
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<AssessmentReportDetail>>(
        `/reports/${reportId}`,
      );
      if (!res.data.data) throw new Error("Missing report detail");
      return res.data.data;
    },
  });
}

export async function fetchReportDownloadUrl(
  reportId: number,
  audience: "REVIEWER" | "WORKER",
): Promise<ReportDownloadUrl> {
  const endpoint =
    audience === "WORKER"
      ? `/reports/${reportId}/download-worker`
      : `/reports/${reportId}/download`;
  const res = await apiClient.get<ApiEnvelope<ReportDownloadUrl>>(endpoint);
  if (!res.data.data) throw new Error("Missing download link");
  return res.data.data;
}

export function useReviewerQueueQuery() {
  return useQuery({
    queryKey: reportKeys.reviewerQueue,
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<ReviewerQueueItem[]>>(
        "/reports/reviewer/queue",
      );
      return res.data.data ?? [];
    },
  });
}

export function useRecordDecisionMutation(reportId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      decision: ReportDecisionValue;
      comment?: string;
      comment_for_worker?: string;
      expected_version: number;
    }) => {
      const res = await apiClient.post<ApiEnvelope<AssessmentReportDetail>>(
        `/reports/${reportId}/decision`,
        payload,
      );
      if (!res.data.data) throw new Error("Missing decision response");
      return res.data.data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: reportKeys.detail(reportId) });
      void qc.invalidateQueries({ queryKey: reportKeys.reviewerQueue });
      void qc.invalidateQueries({ queryKey: reportKeys.workspace(data.assignment_id) });
    },
  });
}

export function useWorkerReportsQuery() {
  return useQuery({
    queryKey: reportKeys.workerReports,
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<WorkerReportItem[]>>("/workers/me/reports");
      return res.data.data ?? [];
    },
  });
}

export function useAdminReviewersQuery() {
  return useQuery({
    queryKey: reportKeys.adminReviewers,
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<AdminReviewerUser[]>>(
        "/reports/admin/reviewers",
      );
      return res.data.data ?? [];
    },
  });
}

export function useAdminReportsListQuery(filters: { status?: string; pdf_status?: string }) {
  return useQuery({
    queryKey: reportKeys.adminList(filters),
    queryFn: async () => {
      const qs = new URLSearchParams();
      if (filters.status) qs.set("status_filter", filters.status);
      if (filters.pdf_status) qs.set("pdf_status", filters.pdf_status);
      const q = qs.toString();
      const res = await apiClient.get<ApiEnvelope<AdminReportRow[]>>(
        `/reports/admin/list${q ? `?${q}` : ""}`,
      );
      return res.data.data ?? [];
    },
  });
}

export function useAssignReviewerMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: { assignmentId: number; reviewerUserId: number }) => {
      const res = await apiClient.post<ApiEnvelope<AwardingReviewerAssignment>>(
        `/reports/admin/assignments/${payload.assignmentId}/reviewers`,
        { reviewer_user_id: payload.reviewerUserId },
      );
      if (!res.data.data) throw new Error("Missing reviewer assignment");
      return res.data.data;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["reports", "adminList"] });
    },
  });
}

export function useRevokeTokenMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (tokenId: number) => {
      const res = await apiClient.post<
        ApiEnvelope<{ token_id: number; report_id: number; revoked_at: string }>
      >(`/reports/admin/tokens/${tokenId}/revoke`);
      if (!res.data.data) throw new Error("Missing revoke response");
      return res.data.data;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["reports", "adminList"] });
    },
  });
}
