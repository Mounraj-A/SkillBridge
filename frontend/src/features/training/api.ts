import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";

export type TrainingMode = "CLASSROOM" | "ONLINE" | "BLENDED" | "ON_THE_JOB";
export type TrainingPlanStatus = "DRAFT" | "APPROVED" | "SUPERSEDED";
export type RecommendationDecision = "PENDING" | "APPROVED" | "REJECTED";

function unwrapData<T>(payload: ApiEnvelope<T>): T {
  if (payload.data === null || payload.data === undefined) {
    throw new Error("Missing response payload.");
  }
  return payload.data;
}

export interface TrainingProvider {
  id: number;
  name: string;
  contact_email: string | null;
  location: string;
  region: string;
  website: string | null;
  active: boolean;
  is_illustrative: boolean;
  created_at: string;
  updated_at: string;
}

export interface TrainingModule {
  id: number;
  code: string;
  revision: number;
  is_latest: boolean;
  title: string;
  description: string;
  duration_hours: string | number;
  mode: TrainingMode;
  languages: string[];
  provider_id: number;
  provider_name: string;
  provider_location: string;
  provider_active: boolean;
  location: string;
  prerequisites_text: string | null;
  prerequisite_module_codes: string[];
  seats_available: number | null;
  next_start_date: string | null;
  availability_note: string | null;
  resource_url: string | null;
  active: boolean;
  is_illustrative: boolean;
  referenced_by_plan: boolean;
  created_at: string;
  updated_at: string;
}

export interface CompetencyMapping {
  id: number;
  module_code: string;
  module_title: string | null;
  qualification_code: string;
  nos_code: string;
  criterion_code: string | null;
  relevance_weight: number;
  note: string | null;
  active: boolean;
  needs_attention: boolean;
  attention_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface CoverageCriterionRow {
  qualification_code: string;
  qualification_title: string;
  version: string;
  nos_code: string;
  nos_title: string;
  criterion_code: string;
  criterion_description: string;
  mapped_modules: Array<{
    module_code: string;
    title: string;
    duration_hours: string;
    mode: string;
    relevance_weight: number;
  }>;
  uncovered: boolean;
}

export interface TrainingCoverageReport {
  items: CoverageCriterionRow[];
  uncovered_count: number;
  data_quality_warnings: string[];
}

export interface TrainingRecommendationRead {
  id: number;
  plan_id: number;
  module_id: number;
  module_revision: number;
  module_code: string;
  module_title: string;
  module_description: string;
  duration_hours: string | number;
  mode: TrainingMode;
  languages: string[];
  provider_id: number;
  provider_name: string;
  provider_city: string;
  provider_contact_email: string | null;
  prerequisites_text: string | null;
  prerequisite_module_codes: string[];
  availability_note: string | null;
  seats_available: number | null;
  next_start_date: string | null;
  resource_url: string | null;
  covers: Array<{
    criterion_id: number;
    criterion_code: string;
    criterion_description: string;
    nos_code: string;
    gap_status: string;
    critical: boolean;
    relevance_weight: number;
  }>;
  rank: number;
  reasons: Array<{
    code: string;
    label: string;
    detail: string;
  }>;
  decision: RecommendationDecision;
  decision_reason: string | null;
  decided_by: number | null;
  decided_at: string | null;
  alternative_of: number | null;
  is_alternative: boolean;
  is_assessor_suggested: boolean;
  is_unmapped_suggestion: boolean;
  prerequisite_of_module_codes: string[];
}

export interface TrainingPlanRead {
  id: number;
  assignment_id: number;
  assignment_status: string;
  worker_id: number;
  skill_gap_run_id: number;
  qualification_code: string;
  qualification_title: string;
  plan_number: number;
  status: TrainingPlanStatus;
  generated_by: number;
  generated_at: string;
  generated_on_ist: string;
  reviewed_by: number | null;
  reviewed_at: string | null;
  approval_comment: string | null;
  engine_version: string;
  input_fingerprint: string;
  summary: {
    total_recommended_hours?: string;
    full_programme_hours?: string | null;
    training_saved_hours?: string | null;
    primary_count?: number;
    alternative_count?: number;
    approved_count?: number;
    rejected_count?: number;
    uncovered_gaps?: Array<{
      criterion_id: number;
      criterion_code: string;
      criterion_description: string;
      nos_code: string;
      gap_status: string;
      critical: boolean;
      reason: string;
    }>;
    unavailable_modules?: Array<{
      module_id: number;
      module_code: string;
      title: string;
      reason: string;
    }>;
    data_quality_warnings?: string[];
    disclaimer?: string;
  };
  recommendations: TrainingRecommendationRead[];
  disclaimer: string;
}

export interface AssessmentTrainingPlanResponse {
  assignment_id: number;
  assignment_status: string;
  qualification_code: string;
  qualification_title: string;
  has_approved_gap_run: boolean;
  latest_plan: TrainingPlanRead | null;
  plans: Array<{
    id: number;
    assignment_id: number;
    plan_number: number;
    status: TrainingPlanStatus;
    skill_gap_run_id: number;
    generated_at: string;
    generated_on_ist: string;
    reviewed_at: string | null;
  }>;
}

export interface WorkerApprovedModule {
  recommendation_id: number;
  title: string;
  description: string;
  duration_hours: string | number;
  mode: TrainingMode;
  languages: string[];
  provider_name: string;
  provider_city: string;
  prerequisites_text: string | null;
  prerequisite_titles: string[];
  prerequisite_warnings: string[];
  availability_note: string | null;
  resource_url: string | null;
  can_enrol: boolean;
  enrol_blocked_reason: string | null;
  headline: string;
  addressed_skills: string[];
  reason: string;
}

export interface WorkerTrainingPlan {
  assignment_id: number;
  qualification_title: string;
  approved_at: string;
  message: string;
  disclaimer: string;
  total_recommended_hours: string | number;
  training_saved_hours: string | number | null;
  training_saved_is_estimate: boolean;
  modules: WorkerApprovedModule[];
  uncovered_skills: Array<{
    criterion_description: string;
    note: string;
  }>;
}

export interface Paginated<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

// --- Admin Queries & Mutations ---

export function useAdminProvidersQuery(params?: { q?: string; active?: boolean }) {
  return useQuery({
    queryKey: ["admin", "training", "providers", params ?? {}],
    queryFn: async (): Promise<Paginated<TrainingProvider>> => {
      const qs = new URLSearchParams({ page_size: "100" });
      if (params?.q) qs.set("q", params.q);
      if (params?.active !== undefined) qs.set("active", String(params.active));
      const res = await apiClient.get<ApiEnvelope<Paginated<TrainingProvider>>>(
        `/admin/training/providers?${qs.toString()}`,
      );
      return unwrapData(res.data);
    },
  });
}

export function useCreateProviderMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      name: string;
      contact_email?: string | null;
      location: string;
      region: string;
      website?: string | null;
      active?: boolean;
      is_illustrative?: boolean;
    }) => {
      const res = await apiClient.post<ApiEnvelope<TrainingProvider>>(
        "/admin/training/providers",
        payload,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "training", "providers"] });
    },
  });
}

export function useUpdateProviderMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      id: number;
      payload: Partial<{
        name: string;
        contact_email: string | null;
        location: string;
        region: string;
        website: string | null;
        active: boolean;
        is_illustrative: boolean;
      }>;
    }) => {
      const res = await apiClient.put<ApiEnvelope<TrainingProvider>>(
        `/admin/training/providers/${args.id}`,
        args.payload,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "training", "providers"] });
      void qc.invalidateQueries({ queryKey: ["admin", "training", "modules"] });
    },
  });
}

export function useAdminModulesQuery(params?: {
  q?: string;
  mode?: string;
  active?: boolean;
}) {
  return useQuery({
    queryKey: ["admin", "training", "modules", params ?? {}],
    queryFn: async (): Promise<Paginated<TrainingModule>> => {
      const qs = new URLSearchParams({ page_size: "100" });
      if (params?.q) qs.set("q", params.q);
      if (params?.mode) qs.set("mode", params.mode);
      if (params?.active !== undefined) qs.set("active", String(params.active));
      const res = await apiClient.get<ApiEnvelope<Paginated<TrainingModule>>>(
        `/admin/training/modules?${qs.toString()}`,
      );
      return unwrapData(res.data);
    },
  });
}

export function useCreateModuleMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      code: string;
      title: string;
      description: string;
      duration_hours: number;
      mode: TrainingMode;
      languages: string[];
      provider_id: number;
      location: string;
      prerequisites_text?: string | null;
      prerequisite_module_codes?: string[];
      seats_available?: number | null;
      next_start_date?: string | null;
      availability_note?: string | null;
      resource_url?: string | null;
      active?: boolean;
      is_illustrative?: boolean;
    }) => {
      const res = await apiClient.post<ApiEnvelope<TrainingModule>>(
        "/admin/training/modules",
        payload,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "training"] });
    },
  });
}

export function useUpdateModuleMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      id: number;
      payload: Record<string, unknown>;
    }) => {
      const res = await apiClient.put<ApiEnvelope<TrainingModule>>(
        `/admin/training/modules/${args.id}`,
        args.payload,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "training"] });
    },
  });
}

export function useAdminMappingsQuery(params?: {
  qualification_code?: string;
  needs_attention_only?: boolean;
}) {
  return useQuery({
    queryKey: ["admin", "training", "mappings", params ?? {}],
    queryFn: async (): Promise<Paginated<CompetencyMapping>> => {
      const qs = new URLSearchParams({ page_size: "100" });
      if (params?.qualification_code) qs.set("qualification_code", params.qualification_code);
      if (params?.needs_attention_only) qs.set("needs_attention_only", "true");
      const res = await apiClient.get<ApiEnvelope<Paginated<CompetencyMapping>>>(
        `/admin/training/mappings?${qs.toString()}`,
      );
      return unwrapData(res.data);
    },
  });
}

export function useCreateMappingMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      module_code: string;
      qualification_code: string;
      nos_code: string;
      criterion_code?: string | null;
      relevance_weight: number;
      note?: string | null;
    }) => {
      const res = await apiClient.post<ApiEnvelope<CompetencyMapping>>(
        "/admin/training/mappings",
        payload,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "training"] });
    },
  });
}

export function useUpdateMappingMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      id: number;
      payload: { relevance_weight?: number; note?: string | null; active?: boolean };
    }) => {
      const res = await apiClient.put<ApiEnvelope<CompetencyMapping>>(
        `/admin/training/mappings/${args.id}`,
        args.payload,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "training"] });
    },
  });
}

export function useAdminCoverageQuery(qualificationCode?: string) {
  return useQuery({
    queryKey: ["admin", "training", "coverage", qualificationCode ?? "ALL"],
    queryFn: async (): Promise<TrainingCoverageReport> => {
      const qs = qualificationCode
        ? `?qualification_code=${encodeURIComponent(qualificationCode)}`
        : "";
      const res = await apiClient.get<ApiEnvelope<TrainingCoverageReport>>(
        `/admin/training/coverage${qs}`,
      );
      return unwrapData(res.data);
    },
  });
}

export function useUpdateProgrammeHoursMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { qualificationId: number; full_programme_hours: number | null }) => {
      const res = await apiClient.put<
        ApiEnvelope<{
          qualification_id: number;
          code: string;
          title: string;
          full_programme_hours: string | null;
        }>
      >(`/admin/training/qualifications/${args.qualificationId}/hours`, {
        full_programme_hours: args.full_programme_hours,
      });
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "qualifications"] });
      void qc.invalidateQueries({ queryKey: ["admin", "training"] });
    },
  });
}

// --- Assessor Queries & Mutations ---

export function useEligibleModulesQuery() {
  return useQuery({
    queryKey: ["assessor", "training", "eligible-modules"],
    queryFn: async (): Promise<TrainingModule[]> => {
      const res = await apiClient.get<ApiEnvelope<TrainingModule[]>>("/training/modules/eligible");
      return unwrapData(res.data);
    },
  });
}

export function useAssessmentTrainingPlanQuery(assignmentId: number) {
  return useQuery({
    queryKey: ["assessor", "training-plan", assignmentId],
    queryFn: async (): Promise<AssessmentTrainingPlanResponse> => {
      const res = await apiClient.get<ApiEnvelope<AssessmentTrainingPlanResponse>>(
        `/assessments/${assignmentId}/training-plan`,
      );
      return unwrapData(res.data);
    },
    enabled: Number.isFinite(assignmentId) && assignmentId > 0,
  });
}

export function useGenerateTrainingPlanMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (): Promise<TrainingPlanRead> => {
      const res = await apiClient.post<ApiEnvelope<TrainingPlanRead>>(
        `/training/plans/generate/${assignmentId}`,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor", "training-plan", assignmentId] });
    },
  });
}

export function useDecideRecommendationMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      recId: number;
      decision: "APPROVED" | "REJECTED";
      reason?: string;
    }): Promise<TrainingRecommendationRead> => {
      const res = await apiClient.post<ApiEnvelope<TrainingRecommendationRead>>(
        `/training/recommendations/${args.recId}/decide`,
        { decision: args.decision, reason: args.reason },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor", "training-plan", assignmentId] });
    },
  });
}

export function useSuggestAlternativeMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      planId: number;
      module_code: string;
      reason: string;
      alternative_of?: number;
      criterion_codes?: string[];
    }): Promise<TrainingRecommendationRead> => {
      const res = await apiClient.post<ApiEnvelope<TrainingRecommendationRead>>(
        `/training/plans/${args.planId}/suggest-alternative`,
        {
          module_code: args.module_code,
          reason: args.reason,
          alternative_of: args.alternative_of,
          criterion_codes: args.criterion_codes,
        },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor", "training-plan", assignmentId] });
    },
  });
}

export function useApproveTrainingPlanMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { planId: number; comment?: string }): Promise<TrainingPlanRead> => {
      const res = await apiClient.post<ApiEnvelope<TrainingPlanRead>>(
        `/training/plans/${args.planId}/approve`,
        { comment: args.comment },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor", "training-plan", assignmentId] });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidate", assignmentId] });
    },
  });
}

// --- Worker Query ---

export function useWorkerTrainingPlanQuery() {
  return useQuery({
    queryKey: ["worker", "training-plan"],
    queryFn: async (): Promise<WorkerTrainingPlan | null> => {
      const res = await apiClient.get<ApiEnvelope<WorkerTrainingPlan | null>>(
        "/workers/me/training-plan",
      );
      const val = res.data.data;
      if (!val || Array.isArray(val)) {
        return null;
      }
      return val;
    },
  });
}

// ======================================================================
// P19b Enrolment, Self-Reported Progress, Proof & Reporting Hooks
// ======================================================================

export type EnrolmentStatus =
  | "REQUESTED"
  | "ENROLLED"
  | "IN_PROGRESS"
  | "COMPLETION_CLAIMED"
  | "COMPLETED"
  | "WITHDRAWN"
  | "DECLINED";

export type ProofReviewStatus = "PENDING" | "ACCEPTED" | "REJECTED";
export type ProofScanStatus = "CLEAN" | "INFECTED" | "SKIPPED_DEV" | "SCAN_FAILED";

export interface TrainingProofWorker {
  id: number;
  enrolment_id: number;
  original_filename: string;
  mime: string;
  size_bytes: number;
  sha256: string;
  scan_status: ProofScanStatus;
  uploaded_at: string;
  review_status: ProofReviewStatus;
  reviewed_at: string | null;
  review_comment: string | null;
}

export interface TrainingProofReviewer extends TrainingProofWorker {
  uploaded_by: number;
  reviewed_by: number | null;
}

export interface TrainingEnrolmentEvent {
  id: number;
  from_status: string | null;
  to_status: string;
  actor_id?: number;
  role: string;
  reason: string | null;
  confirmed_without_proof: boolean;
  at: string;
}

export interface WorkerEnrolment {
  id: number;
  plan_recommendation_id: number;
  module_title: string;
  module_description: string;
  duration_hours: string | number;
  mode: TrainingMode;
  provider_name: string;
  provider_city: string;
  status: EnrolmentStatus;
  reported_progress_percent: number | null;
  progress_is_self_reported: boolean;
  confirmed_without_proof: boolean;
  provider_reference_text: string | null;
  note: string | null;
  decision_reason: string | null;
  claim_valid: boolean;
  enrolled_at: string | null;
  started_at: string | null;
  completion_claimed_at: string | null;
  completed_at: string | null;
  confirmed_at: string | null;
  prerequisite_warnings: string[];
  prerequisite_overridden: boolean;
  version: number;
  created_at: string;
  updated_at: string;
  proofs: TrainingProofWorker[];
  events: TrainingEnrolmentEvent[];
}

export interface ReviewerEnrolment {
  id: number;
  worker_id: number;
  worker_name: string;
  assignment_id: number;
  plan_id: number;
  plan_recommendation_id: number;
  module_id: number;
  module_code: string;
  module_revision: number;
  module_title: string;
  provider_id: number;
  provider_name: string;
  status: EnrolmentStatus;
  reported_progress_percent: number | null;
  enrolled_at: string | null;
  started_at: string | null;
  completion_claimed_at: string | null;
  completed_at: string | null;
  confirmed_by: number | null;
  confirmed_at: string | null;
  confirmed_without_proof: boolean;
  provider_reference_text: string | null;
  note: string | null;
  decision_reason: string | null;
  unmet_prerequisite_codes: string[];
  unmet_prerequisite_titles: string[];
  prerequisite_overridden: boolean;
  prerequisite_override_reason: string | null;
  claim_valid: boolean;
  can_confirm_with_proof: boolean;
  version: number;
  created_at: string;
  updated_at: string;
  proofs: TrainingProofReviewer[];
  events: TrainingEnrolmentEvent[];
}

export interface TrainingProofUrl {
  proof_id: number;
  enrolment_id: number;
  url: string;
  expires_in_seconds: number;
  original_filename: string;
  mime: string;
  disposition: string;
}

export interface ReassessmentHint {
  id: number;
  notification_type: string;
  title: string;
  body: string;
  entity_type: string;
  entity_id: string;
  read_at: string | null;
  created_at: string;
}

export interface TrainingCompletionReportRow {
  module_code: string;
  module_title: string;
  provider_id: number;
  provider_name: string;
  provider_city: string;
  total_enrolments: number;
  requested_count: number;
  enrolled_count: number;
  in_progress_count: number;
  completion_claimed_count: number;
  completed_count: number;
  withdrawn_count: number;
  declined_count: number;
  confirmed_without_proof_count: number;
  duration_sample_count: number;
  excluded_duration_count: number;
  avg_completion_hours: string | number | null;
  median_completion_hours: string | number | null;
}

export interface TrainingCompletionReport {
  items: TrainingCompletionReportRow[];
  total: number;
  page: number;
  page_size: number;
  overall_completed_count: number;
  overall_confirmed_without_proof_count: number;
  overall_duration_sample_count: number;
  overall_excluded_duration_count: number;
  overall_avg_completion_hours: string | number | null;
  overall_median_completion_hours: string | number | null;
}

export function useWorkerEnrolmentsQuery(enabled = true) {
  return useQuery({
    queryKey: ["worker", "training", "enrolments"],
    enabled,
    queryFn: async (): Promise<WorkerEnrolment[]> => {
      const res = await apiClient.get<ApiEnvelope<WorkerEnrolment[]>>(
        "/workers/me/training/enrolments",
      );
      if (!res?.data) {
        return [];
      }
      return Array.isArray(res.data.data) ? res.data.data : [];
    },
  });
}

export function useWorkerEnrolMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { recommendation_id: number; note?: string }) => {
      const res = await apiClient.post<ApiEnvelope<WorkerEnrolment>>(
        "/workers/me/training/enrolments",
        args,
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["worker", "training", "enrolments"] });
      void qc.invalidateQueries({ queryKey: ["worker", "training-plan"] });
    },
  });
}

export function useStartWorkerEnrolmentMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { enrolmentId: number; version?: number }) => {
      const res = await apiClient.post<ApiEnvelope<WorkerEnrolment>>(
        `/workers/me/training/enrolments/${args.enrolmentId}/start`,
        { version: args.version },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["worker", "training", "enrolments"] });
    },
  });
}

export function useUpdateWorkerProgressMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      enrolmentId: number;
      version: number;
      reported_progress_percent?: number | null;
      note?: string | null;
      provider_reference_text?: string | null;
    }) => {
      const res = await apiClient.patch<ApiEnvelope<WorkerEnrolment>>(
        `/workers/me/training/enrolments/${args.enrolmentId}/progress`,
        {
          version: args.version,
          reported_progress_percent: args.reported_progress_percent,
          note: args.note,
          provider_reference_text: args.provider_reference_text,
        },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["worker", "training", "enrolments"] });
    },
  });
}

export function useWithdrawWorkerEnrolmentMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { enrolmentId: number; version?: number; note?: string }) => {
      const res = await apiClient.post<ApiEnvelope<WorkerEnrolment>>(
        `/workers/me/training/enrolments/${args.enrolmentId}/withdraw`,
        { version: args.version, note: args.note },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["worker", "training", "enrolments"] });
    },
  });
}

export function useUploadWorkerProofMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { enrolmentId: number; file: File }) => {
      const fd = new FormData();
      fd.append("file", args.file);
      const res = await apiClient.post<ApiEnvelope<TrainingProofWorker>>(
        `/workers/me/training/enrolments/${args.enrolmentId}/proofs`,
        fd,
        { headers: { "Content-Type": "multipart/form-data" } },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["worker", "training", "enrolments"] });
    },
  });
}

export function useClaimCompletionMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      enrolmentId: number;
      version?: number;
      provider_reference_text?: string;
      note?: string;
    }) => {
      const res = await apiClient.post<ApiEnvelope<WorkerEnrolment>>(
        `/workers/me/training/enrolments/${args.enrolmentId}/claim-completion`,
        {
          version: args.version,
          provider_reference_text: args.provider_reference_text,
          note: args.note,
        },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["worker", "training", "enrolments"] });
    },
  });
}

export function useReviewerEnrolmentsQuery(params?: {
  status?: string;
  worker_id?: number;
  page?: number;
  page_size?: number;
}) {
  return useQuery({
    queryKey: ["reviewer", "training", "enrolments", params ?? {}],
    queryFn: async (): Promise<Paginated<ReviewerEnrolment>> => {
      const qs = new URLSearchParams({
        page: String(params?.page ?? 1),
        page_size: String(params?.page_size ?? 50),
      });
      if (params?.status) qs.set("status", params.status);
      if (params?.worker_id) qs.set("worker_id", String(params.worker_id));
      const res = await apiClient.get<ApiEnvelope<Paginated<ReviewerEnrolment>>>(
        `/training/enrolments?${qs.toString()}`,
      );
      return unwrapData(res.data);
    },
  });
}

export function useConfirmEnrolmentMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      enrolmentId: number;
      version?: number;
      override_prerequisite_reason?: string;
      note?: string;
    }) => {
      const res = await apiClient.post<ApiEnvelope<ReviewerEnrolment>>(
        `/training/enrolments/${args.enrolmentId}/confirm`,
        {
          version: args.version,
          override_prerequisite_reason: args.override_prerequisite_reason,
          note: args.note,
        },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["reviewer", "training", "enrolments"] });
    },
  });
}

export function useDeclineEnrolmentMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { enrolmentId: number; version?: number; reason: string }) => {
      const res = await apiClient.post<ApiEnvelope<ReviewerEnrolment>>(
        `/training/enrolments/${args.enrolmentId}/decline`,
        { version: args.version, reason: args.reason },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["reviewer", "training", "enrolments"] });
    },
  });
}

export function useReviewProofMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      enrolmentId: number;
      proofId: number;
      decision: "ACCEPTED" | "REJECTED";
      comment?: string;
    }) => {
      const res = await apiClient.post<ApiEnvelope<TrainingProofReviewer>>(
        `/training/enrolments/${args.enrolmentId}/proofs/${args.proofId}/review`,
        { decision: args.decision, comment: args.comment },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["reviewer", "training", "enrolments"] });
    },
  });
}

export function useGetProofSignedUrlMutation() {
  return useMutation({
    mutationFn: async (args: { enrolmentId: number; proofId: number }) => {
      const res = await apiClient.get<ApiEnvelope<TrainingProofUrl>>(
        `/training/enrolments/${args.enrolmentId}/proofs/${args.proofId}/url`,
      );
      return unwrapData(res.data);
    },
  });
}

export function useConfirmCompletionMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { enrolmentId: number; version?: number; reason?: string }) => {
      const res = await apiClient.post<ApiEnvelope<ReviewerEnrolment>>(
        `/training/enrolments/${args.enrolmentId}/confirm-completion`,
        { version: args.version, reason: args.reason },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["reviewer", "training", "enrolments"] });
      void qc.invalidateQueries({ queryKey: ["reviewer", "training", "hints"] });
      void qc.invalidateQueries({ queryKey: ["admin", "training", "completion-report"] });
    },
  });
}

export function useRejectClaimMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { enrolmentId: number; version?: number; reason: string }) => {
      const res = await apiClient.post<ApiEnvelope<ReviewerEnrolment>>(
        `/training/enrolments/${args.enrolmentId}/reject-claim`,
        { version: args.version, reason: args.reason },
      );
      return unwrapData(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["reviewer", "training", "enrolments"] });
    },
  });
}

export function useReassessmentHintsQuery() {
  return useQuery({
    queryKey: ["reviewer", "training", "hints"],
    queryFn: async (): Promise<ReassessmentHint[]> => {
      const res = await apiClient.get<ApiEnvelope<ReassessmentHint[]>>(
        "/training/reassessment-hints",
      );
      return Array.isArray(res.data.data) ? res.data.data : [];
    },
  });
}

export function useAdminCompletionReportQuery(params?: { page?: number; page_size?: number }) {
  return useQuery({
    queryKey: ["admin", "training", "completion-report", params ?? {}],
    queryFn: async (): Promise<TrainingCompletionReport> => {
      const qs = new URLSearchParams({
        page: String(params?.page ?? 1),
        page_size: String(params?.page_size ?? 20),
      });
      const res = await apiClient.get<ApiEnvelope<TrainingCompletionReport>>(
        `/admin/training/completion-report?${qs.toString()}`,
      );
      return unwrapData(res.data);
    },
  });
}

export async function downloadAdminCompletionCsv(): Promise<void> {
  const res = await apiClient.get<Blob>("/admin/training/completion-report.csv", {
    responseType: "blob",
  });
  const blob = new Blob([res.data], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "training_completion_report.csv";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}
