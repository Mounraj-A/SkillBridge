import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { AdminIntegrityFlagsAnalyticsResponse } from "../evidence/types";
import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";

// ---------------------------------------------------------------------------
// Analytics Types
// ---------------------------------------------------------------------------

export interface AnalyticsFilters {
  date_from?: string;
  date_to?: string;
  trade?: string;
  qualification_id?: number;
  region?: string;
}

export interface SuppressedBucketItem {
  key: string;
  label: string;
  count: number | null;
  distinct_persons: number | null;
  suppressed: boolean;
  suppression_reason: string | null;
  display: string;
  extra: Record<string, unknown>;
}

export interface SuppressedTableSummary {
  total: number | null;
  total_suppressed: boolean;
  items: SuppressedBucketItem[];
}

export interface FunnelStageItem {
  status: string;
  assignments_count: number | null;
  distinct_workers: number | null;
  conversion_from_previous_pct: number | null;
  median_hours_in_stage: number | null;
  suppressed: boolean;
  display: string;
}

export interface CommonGapItem {
  criterion_id: number;
  criterion_code: string;
  criterion_description: string;
  nos_code: string;
  distinct_workers: number;
  occurrences: number;
}

export interface AdminAnalyticsResponse {
  generated_at: string;
  computed_at: string;
  cache_hit: boolean;
  cache_ttl_seconds: number;
  suppression_threshold: number;
  filters: AnalyticsFilters;
  metric_definitions: Record<string, string>;
  registrations_over_time: SuppressedTableSummary;
  trade_counts: SuppressedTableSummary;
  qualification_counts: SuppressedTableSummary;
  assessment_funnel: FunnelStageItem[];
  competency_distribution: SuppressedTableSummary;
  most_common_gaps: {
    items: CommonGapItem[];
    suppressed_criteria_count: number;
  };
  training_summary: {
    plans_recommended: number | null;
    plans_suppressed: boolean;
    enrolments_active_or_started: number | null;
    enrolments_started_suppressed: boolean;
    enrolments_completed: number | null;
    enrolments_completed_suppressed: boolean;
    median_completion_days: number | null;
    median_suppressed: boolean;
    distinct_workers_recommended: number | null;
    distinct_workers_enrolled: number | null;
    distinct_workers_completed: number | null;
  };
  reassessment_count: number | null;
  reassessment_suppressed: boolean;
  reassessment_display: string;
  evidence_statistics: {
    by_type_and_status: SuppressedTableSummary;
    rejection_rate_pct: number | null;
    rejection_rate_suppressed: boolean;
    processing_failure_rate_pct: number | null;
    processing_failure_rate_suppressed: boolean;
    median_processing_seconds: number | null;
    median_processing_suppressed: boolean;
  };
  assessor_workload: {
    buckets: {
      bucket_label: string;
      assessor_count: number | null;
      suppressed: boolean;
      display: string;
    }[];
    suppressed: boolean;
    total_active_assessors: number | null;
  };
  notification_deliveries: SuppressedTableSummary;
  report_statuses: SuppressedTableSummary;
  decision_counts: SuppressedTableSummary;
  appeal_counts: SuppressedTableSummary;
}

// ---------------------------------------------------------------------------
// Audit Types
// ---------------------------------------------------------------------------

export interface AuditViewerItem {
  id: number;
  created_at: string;
  action: string;
  entity: string;
  entity_id: string | null;
  actor_id: string | null;
  actor_role: string | null;
  old_summary: Record<string, unknown>;
  new_summary: Record<string, unknown>;
  hash_prefix: string;
  prev_hash_prefix: string;
}

export interface AuditViewerPageResponse {
  items: AuditViewerItem[];
  limit: number;
  direction: "older" | "newer";
  next_cursor_id: number | null;
  has_more: boolean;
}

export interface AuditChainVerifyResponse {
  status: "intact" | "broken";
  checked_count: number;
  range_start_id: number | null;
  range_end_id: number | null;
  next_cursor_id: number | null;
  has_more: boolean;
  broken_at_id: number | null;
  reason: string | null;
  expected_hash_prefix: string | null;
  actual_hash_prefix: string | null;
  last_verified_hash_prefix: string | null;
  external_anchoring_note: string;
}

// ---------------------------------------------------------------------------
// Corrections Types
// ---------------------------------------------------------------------------

export interface CorrectionRequestItem {
  id: number;
  subject_type: "RESULT" | "EVIDENCE_VERIFICATION" | "OTHER_VERIFIED_RECORD";
  subject_id: number;
  assignment_id: number;
  requested_by: number;
  reason: string;
  proposed_change: Record<string, unknown>;
  original_snapshot: Record<string, unknown>;
  status: string;
  decided_by: number | null;
  decided_at: string | null;
  decision_note: string | null;
  applied_at: string | null;
  applied_ref: Record<string, unknown> | null;
  expires_at: string;
  version: number;
  created_at: string;
  blocked_by_final_decision: boolean;
  apply_supported: boolean;
}

// ---------------------------------------------------------------------------
// Retention Types
// ---------------------------------------------------------------------------

export interface RetentionRunItem {
  id: number;
  started_by: number;
  mode: "DRY_RUN" | "EXECUTE";
  status: string;
  scope: Record<string, unknown>;
  counts: Record<string, unknown>;
  confirmation_token: string | null;
  token_expires_at: string | null;
  approved_by_second_admin: number | null;
  started_at: string;
  finished_at: string | null;
}

export interface RetentionReportResponse {
  execute_enabled: boolean;
  environment: string;
  allowed_environments: string[];
  max_rows_per_run: number;
  dry_run_max_age_hours: number;
  excluded_legal_review_note: string;
  supported_categories: string[];
  runs: RetentionRunItem[];
}

// ---------------------------------------------------------------------------
// Settings & AI Monitoring Types
// ---------------------------------------------------------------------------

export interface SystemSettingItem {
  key: string;
  value: string | number;
  value_type: "int" | "str";
  security_sensitive: boolean;
  hard_min: number | null;
  hard_max: number | null;
  description: string;
  updated_by: number | null;
  updated_at: string | null;
}

export interface SystemSettingsResponse {
  security_notice: string;
  settings: SystemSettingItem[];
}

export interface AIModelItem {
  id: number;
  name: string;
  kind: string;
  version: string;
  description: string;
  status: "ACTIVE" | "RETIRED";
  config_hash: string;
  registered_at: string;
  retired_at: string | null;
}

export interface AIModelsResponse {
  monitoring_only_statement: string;
  log_retention_days: number;
  models: AIModelItem[];
}

export interface AIComponentMetricItem {
  component: string;
  total_requests: number;
  ok_count: number;
  error_count: number;
  timeout_count: number;
  consent_blocked_count: number;
  p50_latency_ms: number | null;
  p95_latency_ms: number | null;
  avg_latency_ms: number | null;
}

export interface AIMetricsResponse {
  period_days: number;
  log_retention_days: number;
  monitoring_only_statement: string;
  components: AIComponentMetricItem[];
}

export interface AIEvaluationItem {
  id: number;
  model_id: number;
  model_name: string | null;
  name: string;
  dataset_label: string;
  metrics: Record<string, number>;
  is_synthetic: boolean;
  notes: string | null;
  uploaded_by: number;
  uploaded_at: string;
}

// ---------------------------------------------------------------------------
// Queries & Mutations
// ---------------------------------------------------------------------------

export function useAdminAnalyticsQuery(
  filters: AnalyticsFilters,
  forceRefreshKey = 0,
) {
  return useQuery({
    queryKey: ["admin", "analytics", filters, forceRefreshKey],
    queryFn: async () => {
      const { data } = await apiClient.get<ApiEnvelope<AdminAnalyticsResponse>>(
        "/admin/analytics",
        {
          params: {
            ...filters,
            force_refresh: forceRefreshKey > 0 ? true : undefined,
          },
        },
      );
      return data.data;
    },
  });
}

export function useAdminIntegrityFlagsAnalyticsQuery() {
  return useQuery({
    queryKey: ["admin", "analytics", "integrity-flags"],
    queryFn: async () => {
      const { data } = await apiClient.get<ApiEnvelope<AdminIntegrityFlagsAnalyticsResponse>>(
        "/admin/analytics/integrity-flags",
      );
      return data.data;
    },
  });
}

export async function downloadAnalyticsExport(
  filters: AnalyticsFilters,
  format: "csv" | "json",
  section = "all",
) {
  const res = await apiClient.get<Blob>("/admin/analytics/export", {
    params: { ...filters, format, section },
    responseType: "blob",
  });
  const blobUrl = URL.createObjectURL(res.data);
  const link = document.createElement("a");
  link.href = blobUrl;
  link.download = `skillbridge-analytics.${format}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(blobUrl);
}

export function useAuditLogsQuery(params: {
  action?: string;
  entity?: string;
  actor_role?: string;
  entity_id?: string;
  date_from?: string;
  date_to?: string;
  cursor_id?: number;
  direction?: "older" | "newer";
  limit?: number;
}) {
  return useQuery({
    queryKey: ["admin", "audit", params],
    queryFn: async () => {
      const { data } = await apiClient.get<ApiEnvelope<AuditViewerPageResponse>>(
        "/admin/audit",
        { params },
      );
      return data.data;
    },
  });
}

export async function downloadAuditExport(
  params: {
    action?: string;
    entity?: string;
    actor_role?: string;
    entity_id?: string;
    date_from?: string;
    date_to?: string;
  },
  format: "csv" | "json",
) {
  const res = await apiClient.get<Blob>("/admin/audit/export", {
    params: { ...params, format },
    responseType: "blob",
  });
  const blobUrl = URL.createObjectURL(res.data);
  const link = document.createElement("a");
  link.href = blobUrl;
  link.download = `skillbridge-audit.${format}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(blobUrl);
}

export function useVerifyAuditChainMutation() {
  return useMutation({
    mutationFn: async (body: {
      from_id?: number;
      to_id?: number;
      batch_size?: number;
    }) => {
      const { data } = await apiClient.post<ApiEnvelope<AuditChainVerifyResponse>>(
        "/admin/audit/verify-chain",
        body,
      );
      return data.data;
    },
  });
}

export function useCorrectionRequestsQuery(filters: {
  status?: string;
  subject_type?: string;
}) {
  return useQuery({
    queryKey: ["corrections", filters],
    queryFn: async () => {
      const { data } = await apiClient.get<ApiEnvelope<CorrectionRequestItem[]>>(
        "/corrections",
        { params: filters },
      );
      return data.data;
    },
  });
}

export function useDecideCorrectionMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (vars: {
      id: number;
      decision: "APPROVED" | "REJECTED";
      decision_note?: string;
      version: number;
    }) => {
      const { data } = await apiClient.post<ApiEnvelope<CorrectionRequestItem>>(
        `/corrections/${vars.id}/decide`,
        {
          decision: vars.decision,
          decision_note: vars.decision_note,
          version: vars.version,
        },
      );
      return data.data;
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["corrections"] }),
  });
}

export function useApplyCorrectionMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (vars: { id: number; version?: number }) => {
      const { data } = await apiClient.post<ApiEnvelope<CorrectionRequestItem>>(
        `/corrections/${vars.id}/apply`,
        { version: vars.version },
      );
      return data.data;
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["corrections"] }),
  });
}

export function useWithdrawCorrectionMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (id: number) => {
      const { data } = await apiClient.post<ApiEnvelope<CorrectionRequestItem>>(
        `/corrections/${id}/withdraw`,
      );
      return data.data;
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["corrections"] }),
  });
}

export function useCreateCorrectionMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      subject_type: "RESULT" | "EVIDENCE_VERIFICATION" | "OTHER_VERIFIED_RECORD";
      subject_id: number;
      assignment_id: number;
      reason: string;
      proposed_change: Record<string, unknown>;
    }) => {
      const { data } = await apiClient.post<ApiEnvelope<CorrectionRequestItem>>(
        "/corrections",
        body,
      );
      return data.data;
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["corrections"] }),
  });
}

export function useRetentionReportQuery() {
  return useQuery({
    queryKey: ["admin", "retention", "report"],
    queryFn: async () => {
      const { data } = await apiClient.get<ApiEnvelope<RetentionReportResponse>>(
        "/admin/retention/report",
      );
      return data.data;
    },
  });
}

export function useRunRetentionMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: Record<string, unknown>) => {
      const { data } = await apiClient.post<ApiEnvelope<RetentionRunItem>>(
        "/admin/retention/runs",
        body,
      );
      return data.data;
    },
    onSuccess: () =>
      void qc.invalidateQueries({ queryKey: ["admin", "retention", "report"] }),
  });
}

export function useApproveRetentionDryRunMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (vars: { runId: number; reason: string }) => {
      const { data } = await apiClient.post<ApiEnvelope<RetentionRunItem>>(
        `/admin/retention/runs/${vars.runId}/approve`,
        { reason: vars.reason },
      );
      return data.data;
    },
    onSuccess: () =>
      void qc.invalidateQueries({ queryKey: ["admin", "retention", "report"] }),
  });
}

export function useSystemSettingsQuery() {
  return useQuery({
    queryKey: ["admin", "settings"],
    queryFn: async () => {
      const { data } = await apiClient.get<ApiEnvelope<SystemSettingsResponse>>(
        "/admin/settings",
      );
      return data.data;
    },
  });
}

export function useUpdateSystemSettingMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (vars: {
      key: string;
      value: string | number;
      reason?: string;
    }) => {
      const { data } = await apiClient.put<ApiEnvelope<SystemSettingItem>>(
        `/admin/settings/${vars.key}`,
        { value: vars.value, reason: vars.reason },
      );
      return data.data;
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["admin", "settings"] }),
  });
}

export function useAiModelsQuery() {
  return useQuery({
    queryKey: ["admin", "ai", "models"],
    queryFn: async () => {
      const { data } = await apiClient.get<ApiEnvelope<AIModelsResponse>>(
        "/admin/ai/models",
      );
      return data.data;
    },
  });
}

export function useRetireAiModelMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (modelId: number) => {
      const { data } = await apiClient.post<ApiEnvelope<AIModelItem>>(
        `/admin/ai/models/${modelId}/retire`,
      );
      return data.data;
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["admin", "ai", "models"] }),
  });
}

export function useAiMetricsQuery(periodDays = 7) {
  return useQuery({
    queryKey: ["admin", "ai", "metrics", periodDays],
    queryFn: async () => {
      const { data } = await apiClient.get<ApiEnvelope<AIMetricsResponse>>(
        "/admin/ai/metrics",
        { params: { period_days: periodDays } },
      );
      return data.data;
    },
  });
}

export function useAiEvaluationsQuery() {
  return useQuery({
    queryKey: ["admin", "ai", "evaluations"],
    queryFn: async () => {
      const { data } = await apiClient.get<ApiEnvelope<AIEvaluationItem[]>>(
        "/admin/ai/evaluations",
      );
      return data.data;
    },
  });
}

export function useCreateAiEvaluationMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      model_id: number;
      name: string;
      dataset_label: string;
      metrics: Record<string, number>;
      is_synthetic: boolean;
      notes?: string;
    }) => {
      const { data } = await apiClient.post<ApiEnvelope<AIEvaluationItem>>(
        "/admin/ai/evaluations",
        body,
      );
      return data.data;
    },
    onSuccess: () =>
      void qc.invalidateQueries({ queryKey: ["admin", "ai", "evaluations"] }),
  });
}
