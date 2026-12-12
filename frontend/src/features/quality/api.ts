import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";

import { EvidenceIntegrityFlagRead } from "../evidence/types";

function unwrapData<T>(payload: ApiEnvelope<T>): T {
  if (payload.data === null || payload.data === undefined) {
    throw new Error("Missing response payload.");
  }
  return payload.data;
}

export type StudyCondition = "BASELINE" | "SKILLBRIDGE";
export type ReviewerRole = "SECOND" | "THIRD_ADJUDICATOR";
export type ReviewerAssignmentStatus =
  | "ASSIGNED"
  | "IN_PROGRESS"
  | "SUBMITTED"
  | "VOIDED"
  | "EXCLUDED";
export type DisputeStatus = "OPEN" | "RESOLVED" | "WITHDRAWN";

export interface ReviewerAssignmentRead {
  id: number;
  assignment_id: number;
  reviewer_id: number;
  study_code: string;
  condition: StudyCondition;
  role: ReviewerRole;
  status: ReviewerAssignmentStatus;
  allocation_seed: number | null;
  due_at: string | null;
  started_at: string | null;
  submitted_at: string | null;
  excluded_at: string | null;
  void_reason: string | null;
  is_synthetic: boolean;
  created_at: string;
}

export interface ReviewerAssignmentCreateInput {
  assignment_id: number;
  reviewer_id: number;
  role: ReviewerRole;
  condition?: StudyCondition | null;
  random_allocate?: boolean;
  allocation_seed?: number | null;
  due_at?: string | null;
}

export interface ReviewerSummaryItem {
  reviewer_assignment_id: number;
  assignment_id: number;
  study_code: string;
  qualification_code: string;
  qualification_title: string;
  qualification_version: string;
  condition: StudyCondition;
  role: ReviewerRole;
  status: ReviewerAssignmentStatus;
  due_at: string | null;
  started_at: string | null;
  submitted_at: string | null;
  total_criteria: number;
  scored_criteria: number;
}

export interface BlindedRubricLevel {
  label: string;
  description: string;
  score_value: string | number | null;
  outcome_value: string | null;
  sort_order: number;
}

export interface ReviewerEvidenceSegment {
  id: number;
  criterion_id: number;
  start_sec: number;
  end_sec: number;
  label: string | null;
}

export interface ReviewerVerifiedEvidenceItem {
  id: number;
  type: "VIDEO" | "PHOTO" | "AUDIO" | "DOC";
  criterion_id: number;
  duration_sec: number | null;
  mime: string;
  playback_available: boolean;
  segments: ReviewerEvidenceSegment[];
  integrity_flags?: EvidenceIntegrityFlagRead[];
}

export interface BlindedCriterionItem {
  criterion_id: number;
  nos_id: number;
  nos_code: string;
  nos_title: string;
  criterion_code: string;
  description: string;
  scoring_type: "NUMERIC" | "CATEGORICAL" | "PASS_FAIL";
  max_score: string | number | null;
  required_level: string | number | null;
  mandatory: boolean;
  safety_critical: boolean;
  allowed_outcomes: string[] | null;
  rubric_title: string | null;
  rubric_levels: BlindedRubricLevel[] | null;
  own_score: string | number | null;
  own_outcome: string | null;
  own_note: string | null;
  own_version: number;
}

export interface BlindedChecklistResponse {
  reviewer_assignment_id: number;
  assignment_id: number;
  study_code: string;
  qualification_code: string;
  qualification_title: string;
  qualification_version: string;
  condition: StudyCondition;
  role: ReviewerRole;
  status: ReviewerAssignmentStatus;
  read_only: boolean;
  official_non_mutation_notice: string;
  baseline_information_notice: string;
  criteria: BlindedCriterionItem[];
  verified_evidence: ReviewerVerifiedEvidenceItem[];
}

export interface ReviewerPlaybackUrlRead {
  evidence_id: number;
  url: string;
  expires_in_seconds: number;
  variant: string;
  mime: string;
}

export interface AssessorReviewUpsertInput {
  score?: string | number | null;
  outcome?: string | null;
  note?: string | null;
  client_id?: string | null;
  expected_version?: number | null;
}

export interface AssessorReviewRead {
  id: number;
  reviewer_assignment_id: number;
  criterion_id: number;
  score: string | number | null;
  outcome: string | null;
  note: string | null;
  submitted: boolean;
  version: number;
  client_id: string | null;
  updated_at: string;
}

export interface SubmitReviewResponse {
  reviewer_assignment_id: number;
  status: ReviewerAssignmentStatus;
  submitted_at: string;
  read_only: boolean;
}

export interface ComparisonRaterEntry {
  rater_pseudo_code: string;
  rater_role: "ORIGINAL_ASSESSOR" | "SECOND" | "THIRD_ADJUDICATOR";
  condition: string | null;
  score: string | number | null;
  outcome: string | null;
  note: string | null;
}

export interface DisputeRead {
  id: number;
  assignment_id: number;
  criterion_id: number;
  status: DisputeStatus;
  opened_by: number;
  opened_at: string;
  resolution_note: string | null;
  resolved_by: number | null;
  resolved_at: string | null;
  final_value: Record<string, unknown> | null;
  adjudicator_review_id: number | null;
  is_synthetic: boolean;
}

export interface ComparisonCriterionRow {
  criterion_id: number;
  nos_code: string;
  criterion_code: string;
  description: string;
  scoring_type: "NUMERIC" | "CATEGORICAL" | "PASS_FAIL";
  max_score: string | number | null;
  rubric_levels: BlindedRubricLevel[];
  entries: ComparisonRaterEntry[];
  differs: boolean;
  difference_summary: string | null;
  verified_evidence: ReviewerVerifiedEvidenceItem[];
  disputes: DisputeRead[];
}

export interface AssessmentComparisonResponse {
  assignment_id: number;
  study_code: string;
  qualification_code: string;
  qualification_title: string;
  qualification_version: string;
  unlocked: boolean;
  official_non_mutation_notice: string;
  metrics_before_discussion_notice: string;
  criteria: ComparisonCriterionRow[];
}

export interface MetricEstimateRead {
  metric: string;
  value: string | number | null;
  ci_low: string | number | null;
  ci_high: string | number | null;
  n_items: number;
  n_raters: number;
  method: string;
  warnings: string[];
}

export interface BucketMetricsRead {
  scoring_type: string;
  n_items: number;
  n_assessments: number;
  not_rated_by_both_count: number;
  exact_agreement_rate: string | number | null;
  mean_absolute_difference: string | number | null;
  metrics: MetricEstimateRead[];
}

export interface ConditionComparisonRead {
  scoring_type: string;
  metric_name: string;
  available: boolean;
  unavailable_reason: string | null;
  baseline_assessments: number;
  skillbridge_assessments: number;
  baseline_reviewers: number;
  skillbridge_reviewers: number;
  baseline_value: string | number | null;
  baseline_ci_low: string | number | null;
  baseline_ci_high: string | number | null;
  skillbridge_value: string | number | null;
  skillbridge_ci_low: string | number | null;
  skillbridge_ci_high: string | number | null;
  observed_difference: string | number | null;
  difference_ci_low: string | number | null;
  difference_ci_high: string | number | null;
  bootstrap_resamples_completed: number;
  warnings: string[];
}

export interface DisputedCriterionSummaryRead {
  criterion_id: number;
  criterion_code: string;
  criterion_description: string;
  scoring_type: string;
  n_items: number;
  disagreement_count: number;
  disagreement_rate: string | number;
  mean_absolute_difference: string | number | null;
}

export interface RubricAmbiguityItemRead {
  criterion_id: number;
  criterion_code: string;
  criterion_description: string;
  scoring_type: string;
  baseline_items: number;
  skillbridge_items: number;
  baseline_disagreement_rate: string | number | null;
  skillbridge_disagreement_rate: string | number | null;
  disagreement_rate_gap: string | number | null;
}

export interface AgreementTrendPoint {
  computed_at: string;
  input_fingerprint: string;
  n_items: number;
  is_synthetic: boolean;
  summary_metrics: Record<string, string | number | null>;
}

export interface QualityAnalyticsResponse {
  engine_version: string;
  input_fingerprint: string;
  cached_from_fingerprint: boolean;
  is_synthetic_included: boolean;
  synthetic_warning_banner: string | null;
  official_non_mutation_notice: string;
  baseline_information_notice: string;
  metrics_before_discussion_notice: string;
  rubric_clarity_notice: string;
  total_assessments: number;
  total_valid_items: number;
  not_rated_by_both_count: number;
  excluded_by_consent_count: number;
  consent_exclusion_dates: string[];
  bootstrap_resamples_requested: number;
  bootstrap_resamples_completed: number;
  overall_buckets: BucketMetricsRead[];
  condition_buckets: Record<string, BucketMetricsRead[]>;
  condition_comparisons: ConditionComparisonRead[];
  most_disputed_criteria: DisputedCriterionSummaryRead[];
  rubric_ambiguity: RubricAmbiguityItemRead[];
  trend: AgreementTrendPoint[];
  warnings: string[];
}

export interface AssessorPersonalQualityResponse {
  visible: boolean;
  items_count: number;
  min_required: number;
  notice: string;
  buckets: BucketMetricsRead[];
}

export interface QualityAnalyticsFilters {
  condition?: string;
  trade?: string;
  qualification_code?: string;
  date_from?: string;
  date_to?: string;
  criterion_code?: string;
  include_synthetic?: boolean;
}

// ----------------------------------------------------------------------
// Queries & Mutations
// ----------------------------------------------------------------------

export function useMyReviewerAssignments() {
  return useQuery({
    queryKey: ["assessor-quality", "reviews"],
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<ReviewerSummaryItem[]>>(
        "/assessor-quality/reviews",
      );
      return unwrapData(res.data);
    },
  });
}

export function useReviewerChecklist(raId: number | null) {
  return useQuery({
    queryKey: ["assessor-quality", "checklist", raId],
    enabled: raId !== null && raId > 0,
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<BlindedChecklistResponse>>(
        `/assessor-quality/reviews/${raId}/checklist`,
      );
      return unwrapData(res.data);
    },
  });
}

export async function fetchReviewerEvidencePlaybackUrl(
  raId: number,
  evidenceId: number,
): Promise<ReviewerPlaybackUrlRead> {
  const res = await apiClient.get<ApiEnvelope<ReviewerPlaybackUrlRead>>(
    `/assessor-quality/reviews/${raId}/evidence/${evidenceId}/url`,
    { params: { variant: "playback" } },
  );
  return unwrapData(res.data);
}

export function useSaveReviewerCriterion(raId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({
      criterionId,
      payload,
    }: {
      criterionId: number;
      payload: AssessorReviewUpsertInput;
    }) => {
      const res = await apiClient.put<ApiEnvelope<AssessorReviewRead>>(
        `/assessor-quality/reviews/${raId}/criteria/${criterionId}`,
        payload,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor-quality", "checklist", raId] });
      void qc.invalidateQueries({ queryKey: ["assessor-quality", "reviews"] });
    },
  });
}

export function useSubmitReviewerAssignment(raId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const res = await apiClient.post<ApiEnvelope<SubmitReviewResponse>>(
        `/assessor-quality/reviews/${raId}/submit`,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor-quality", "checklist", raId] });
      void qc.invalidateQueries({ queryKey: ["assessor-quality", "reviews"] });
    },
  });
}

export function useAssessmentComparison(assignmentId: number | null) {
  return useQuery({
    queryKey: ["assessor-quality", "comparison", assignmentId],
    enabled: assignmentId !== null && assignmentId > 0,
    retry: false,
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<AssessmentComparisonResponse>>(
        `/assessor-quality/assignments/${assignmentId}/comparison`,
      );
      return unwrapData(res.data);
    },
  });
}

export function useOpenQualityDispute(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      assignment_id: number;
      criterion_id: number;
      note?: string;
    }) => {
      const res = await apiClient.post<ApiEnvelope<DisputeRead>>(
        "/assessor-quality/disputes",
        payload,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor-quality", "comparison", assignmentId] });
    },
  });
}

export function useResolveQualityDispute(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({
      disputeId,
      payload,
    }: {
      disputeId: number;
      payload: {
        resolution_note: string;
        score?: string | number | null;
        outcome?: string | null;
        note?: string | null;
        adjudicator_review_id?: number | null;
      };
    }) => {
      const res = await apiClient.post<ApiEnvelope<DisputeRead>>(
        `/assessor-quality/disputes/${disputeId}/resolve`,
        payload,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor-quality", "comparison", assignmentId] });
    },
  });
}

export function useWithdrawQualityDispute(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ disputeId, reason }: { disputeId: number; reason?: string }) => {
      const res = await apiClient.post<ApiEnvelope<DisputeRead>>(
        `/assessor-quality/disputes/${disputeId}/withdraw`,
        { reason },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor-quality", "comparison", assignmentId] });
    },
  });
}

export function usePersonalQualityMetrics() {
  return useQuery({
    queryKey: ["assessor-quality", "me"],
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<AssessorPersonalQualityResponse>>(
        "/assessor-quality/me",
      );
      return unwrapData(res.data);
    },
  });
}

export function useAdminReviewerAssignments(
  assignmentId?: number | null,
  includeSynthetic = false,
) {
  return useQuery({
    queryKey: ["quality", "reviewer-assignments", assignmentId ?? null, includeSynthetic],
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<ReviewerAssignmentRead[]>>(
        "/quality/reviewer-assignments",
        {
          params: {
            assignment_id: assignmentId ?? undefined,
            include_synthetic: includeSynthetic,
          },
        },
      );
      return unwrapData(res.data);
    },
  });
}

export function useCreateReviewerAssignment() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: ReviewerAssignmentCreateInput) => {
      const res = await apiClient.post<ApiEnvelope<ReviewerAssignmentRead>>(
        "/quality/reviewer-assignments",
        payload,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["quality", "reviewer-assignments"] });
    },
  });
}

export function useQualityAnalytics(filters: QualityAnalyticsFilters) {
  return useQuery({
    queryKey: ["quality", "analytics", filters],
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<QualityAnalyticsResponse>>(
        "/quality/analytics",
        {
          params: {
            condition: filters.condition || undefined,
            trade: filters.trade || undefined,
            qualification_code: filters.qualification_code || undefined,
            date_from: filters.date_from || undefined,
            date_to: filters.date_to || undefined,
            criterion_code: filters.criterion_code || undefined,
            include_synthetic: Boolean(filters.include_synthetic),
          },
        },
      );
      return unwrapData(res.data);
    },
  });
}

export function useAnalyzeQuality() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (includeSynthetic: boolean) => {
      const res = await apiClient.post<ApiEnvelope<QualityAnalyticsResponse>>(
        "/quality/analyze",
        { include_synthetic: includeSynthetic },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["quality", "analytics"] });
    },
  });
}

export async function downloadQualityCsv(includeSynthetic = false): Promise<string> {
  const res = await apiClient.get<string>("/quality/export", {
    params: { include_synthetic: includeSynthetic },
    responseType: "text",
  });
  return res.data;
}
