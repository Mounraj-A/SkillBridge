import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";
import { AssessmentAssignment } from "../admin/api";
import { QualificationChoiceStatus, QualificationMatchItem } from "../worker/api";

export interface AssessorDashboardMetrics {
  assigned: number;
  pending: number;
  scheduled: number;
  in_progress: number;
  completed: number;
  reassessment_requested: number;
  unread_notifications: number;
  pending_evidence_verification: number;
  pending_evidence_verification_available: boolean;
  pending_evidence_verification_note: string;
}

export interface AssessorCandidateSummary {
  assignment_id: number;
  worker_id: number;
  worker_name: string;
  worker_trade: string | null;
  worker_location: string | null;
  qualification_id: number;
  qualification_code: string;
  qualification_title: string;
  qualification_version: string;
  is_illustrative: boolean;
  status: string;
  choice_status: QualificationChoiceStatus | null;
  mode: "ONLINE" | "OFFLINE" | "HYBRID";
  scheduled_at: string | null;
  duration_minutes: number;
  venue: string | null;
  version: number;
  updated_at: string;
}

export interface AssessorCandidatePage {
  items: AssessorCandidateSummary[];
  total: number;
  page: number;
  page_size: number;
}

export interface AssessorCandidateProfile {
  worker_id: number;
  worker_name: string;
  trade: string | null;
  years_experience: number | null;
  location: string | null;
  preferred_language: string;
  profile_completion_percentage: number;
}

export interface AssessorWorkExperience {
  id: number;
  trade: string | null;
  role_title: string | null;
  employer_name: string | null;
  years_experience: number | null;
  daily_activities: string | null;
  original_description: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface AssessorCandidateSkill {
  id: number;
  skill_name: string;
  source: "AI" | "MANUAL";
  confidence: number | null;
  status: "DECLARED" | "CONFIRMED";
  claimed: true;
}

export interface AssessorDocumentMeta {
  id: number;
  doc_type: string;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  created_at: string;
}

export interface AssessorDocumentSignedUrl {
  document_id: number;
  original_filename: string;
  mime_type: string;
  url: string;
  expires_in_seconds: number;
  expires_at: string;
}

export interface AssessorQualificationChoiceSummary {
  id: number;
  qualification_id: number;
  qualification_version_id: number;
  qualification_code: string;
  qualification_title: string;
  version: string;
  is_illustrative: boolean;
  status: QualificationChoiceStatus;
  note: string | null;
  assessor_review_note: string | null;
  reviewed_at: string | null;
  info_requested_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AssessorCandidateDetail {
  assignment: {
    id: number;
    worker_id: number;
    qualification_id: number;
    qualification_version_id: number;
    qualification_code: string;
    qualification_title: string;
    qualification_version: string;
    is_illustrative: boolean;
    warning: string | null;
    mode: "ONLINE" | "OFFLINE" | "HYBRID";
    scheduled_at: string | null;
    duration_minutes: number;
    venue: string | null;
    instructions: string | null;
    status: string;
    version: number;
    created_at: string;
    updated_at: string;
    tasks: Array<{
      id: number;
      nos_id: number;
      nos_code: string;
      title: string;
      sort_order: number;
    }>;
    history: Array<{
      id: number;
      from_status: string | null;
      to_status: string;
      actor_id: number;
      reason: string | null;
      at: string;
    }>;
  };
  profile: AssessorCandidateProfile;
  media_consent_granted: boolean;
  experiences: AssessorWorkExperience[];
  skills: AssessorCandidateSkill[];
  qualification_choice: AssessorQualificationChoiceSummary | null;
  latest_match_summary: {
    run_id: string | null;
    created_at: string | null;
    no_strong_match: boolean;
    disclaimer: string;
    suggestions: QualificationMatchItem[];
  } | null;
  previous_assessments: Array<{
    id: number;
    qualification_code: string;
    qualification_title: string;
    qualification_version: string;
    status: string;
    mode: "ONLINE" | "OFFLINE" | "HYBRID";
    scheduled_at: string | null;
    updated_at: string;
  }>;
  documents: AssessorDocumentMeta[];
}

export interface AssessorAvailabilitySlot {
  id: number;
  assessor_id: number;
  start_at: string;
  end_at: string;
  notes: string | null;
  created_at: string;
}

export interface QualificationReviewActionResponse {
  assignment_id: number;
  assignment_status: string;
  assignment_version: number;
  choice_status: QualificationChoiceStatus;
  assessor_review_note: string | null;
  reviewed_at: string | null;
  info_requested_at: string | null;
}

export interface AssessorFullQualificationDetail {
  id: number;
  code: string;
  title: string;
  nsqf_level: number | null;
  sector: string;
  is_illustrative: boolean;
  versions: Array<{
    id: number;
    version: string;
    status: string;
    is_active: boolean;
    packs: Array<{
      id: number;
      qp_code: string;
      title: string;
      description: string | null;
    }>;
    nos_items: Array<{
      id: number;
      nos_code: string;
      title: string;
      description: string | null;
      criteria: Array<{
        id: number;
        criterion_code: string;
        description: string;
        max_score: number;
        scoring_type: string;
      }>;
    }>;
  }>;
}

export type IdentityCheckMethod = "VISUAL" | "ID_DOCUMENT" | "OTHER";
export type ScoringType = "NUMERIC" | "CATEGORICAL" | "PASS_FAIL";

export interface AssessmentIdentityCheck {
  id: number;
  assignment_id: number;
  checked_by: number;
  method: IdentityCheckMethod;
  note: string | null;
  confirmed_at: string;
}

export interface AssessmentResult {
  id: number;
  assignment_id: number;
  criterion_id: number;
  task_id: number;
  score: number | null;
  outcome: string | null;
  observation: string | null;
  is_borderline: boolean;
  needs_more_evidence: boolean;
  entered_by: number;
  version: number;
  client_id: string | null;
  device_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface AssessorObservation {
  id: number;
  assignment_id: number;
  task_id: number;
  criterion_id: number | null;
  text: string;
  author_id: number;
  created_at: string;
}

export interface AssessmentCorrection {
  id: number;
  assignment_id: number;
  result_id: number;
  old_value: Record<string, unknown>;
  new_value: Record<string, unknown>;
  reason: string;
  requested_by: number;
  approved_by: number | null;
  status: string;
  created_at: string;
}

export interface ChecklistRubricLevel {
  id: number;
  label: string;
  score_value: number | null;
  outcome_value: string | null;
  description: string;
  sort_order: number;
}

export interface ChecklistCriterion {
  id: number;
  criterion_code: string;
  description: string;
  scoring_type: ScoringType;
  max_score: number | null;
  required_level: number | null;
  mandatory: boolean;
  safety_critical: boolean;
  allowed_outcomes: string[] | null;
  sort_order: number;
  rubric: {
    id: number;
    title: string;
    notes: string | null;
    levels: ChecklistRubricLevel[];
  } | null;
  result: AssessmentResult | null;
  observations: AssessorObservation[];
  usable_evidence_count?: number;
  verified_evidence_count?: number;
  pending_verification_count?: number;
  rejected_evidence_count?: number;
  additional_evidence_required_count?: number;
  has_usable_evidence?: boolean;
  has_verified_evidence?: boolean;
}

export interface ChecklistTask {
  id: number;
  nos_id: number;
  nos_code: string;
  title: string;
  sort_order: number;
  criteria: ChecklistCriterion[];
  task_observations: AssessorObservation[];
}

export interface MissingCriterionInfo {
  criterion_id: number;
  criterion_code: string;
  nos_code: string;
  mandatory: boolean;
  safety_critical: boolean;
  description: string;
}

export interface ChecklistProgress {
  total_criteria: number;
  entered_criteria: number;
  mandatory_total: number;
  mandatory_entered: number;
  safety_critical_total: number;
  safety_critical_entered: number;
  needs_more_evidence_count: number;
  needs_more_evidence_criteria: MissingCriterionInfo[];
  unverified_scored_criteria_count?: number;
  unverified_scored_criteria?: MissingCriterionInfo[];
  open_high_flags_count?: number;
  open_high_flags?: ScoringFlagRead[];
}

export type ScoringFlagGroup = "WORKFLOW" | "AUTOMATED";
export type ScoringFlagSeverity = "HIGH" | "MEDIUM" | "LOW";
export type ScoringFlagStatus = "OPEN" | "ACKNOWLEDGED" | "DISMISSED" | "RESOLVED";

export interface ScoringFlagRead {
  id: number;
  assignment_id: number;
  criterion_id: number | null;
  criterion_code: string | null;
  flag_type: string;
  group: ScoringFlagGroup;
  severity: ScoringFlagSeverity;
  explanation: string;
  evidence_ids: number[];
  confidence: number | null;
  input_fingerprint: string;
  engine_version: string;
  status: ScoringFlagStatus;
  resolution_reason: string | null;
  acted_by: number | null;
  acted_by_name: string | null;
  acted_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ScoringAnalysisResponse {
  assignment_id: number;
  assignment_status: string;
  engine_version: string;
  automated_status: "COMPLETED" | "CONSENT_REQUIRED";
  automated_error_code: string | null;
  automated_message: string | null;
  ai_consent_granted: boolean;
  advisory_disclaimer: string;
  workflow_flags: ScoringFlagRead[];
  automated_flags: ScoringFlagRead[];
  counts: Record<string, number>;
}

export interface ScoringFlagListResponse {
  assignment_id: number;
  ai_consent_granted: boolean;
  automated_status: "COMPLETED" | "CONSENT_REQUIRED";
  advisory_disclaimer: string;
  items: ScoringFlagRead[];
}

export interface ChecklistResponse {
  assignment_id: number;
  status: string;
  version: number;
  mode: "ONLINE" | "OFFLINE" | "HYBRID";
  scheduled_at: string | null;
  started_at: string | null;
  submitted_at: string | null;
  worker_name: string;
  qualification_id: number;
  qualification_code: string;
  qualification_title: string;
  qualification_version_id: number;
  qualification_version: string;
  is_illustrative: boolean;
  identity_check: AssessmentIdentityCheck | null;
  progress: ChecklistProgress;
  tasks: ChecklistTask[];
  corrections: AssessmentCorrection[];
}

export const assessorKeys = {
  dashboard: ["assessor", "dashboard"] as const,
  candidates: (filters: Record<string, string | number | undefined>) =>
    ["assessor", "candidates", filters] as const,
  candidateDetail: (assignmentId: number) =>
    ["assessor", "candidateDetail", assignmentId] as const,
  checklist: (assignmentId: number) => ["assessor", "checklist", assignmentId] as const,
  availability: ["assessor", "availability"] as const,
  qualDetail: (qualId: number) => ["assessor", "qualDetail", qualId] as const,
};

export async function fetchAssessorDashboard(): Promise<AssessorDashboardMetrics> {
  const res = await apiClient.get<ApiEnvelope<AssessorDashboardMetrics>>("/assessor/dashboard");
  if (!res.data.data) throw new Error("Missing assessor dashboard metrics");
  return res.data.data;
}

export async function fetchAssessorCandidates(params: {
  q?: string;
  trade?: string;
  qualification?: string;
  status?: string;
  page?: number;
  page_size?: number;
}): Promise<AssessorCandidatePage> {
  const qs = new URLSearchParams();
  if (params.q) qs.set("q", params.q);
  if (params.trade) qs.set("trade", params.trade);
  if (params.qualification) qs.set("qualification", params.qualification);
  if (params.status) qs.set("status", params.status);
  if (params.page) qs.set("page", String(params.page));
  if (params.page_size) qs.set("page_size", String(params.page_size));
  const res = await apiClient.get<ApiEnvelope<AssessorCandidatePage>>(
    `/assessor/candidates?${qs.toString()}`,
  );
  if (!res.data.data) throw new Error("Missing candidates page");
  return res.data.data;
}

export async function fetchAssessorCandidateDetail(
  assignmentId: number,
): Promise<AssessorCandidateDetail> {
  const res = await apiClient.get<ApiEnvelope<AssessorCandidateDetail>>(
    `/assessor/candidates/${assignmentId}`,
  );
  if (!res.data.data) throw new Error("Missing candidate detail");
  return res.data.data;
}

/**
 * Fetches a fresh short-lived signed URL on click. Never stored in React state or cache.
 */
export async function fetchCandidateDocumentUrl(
  assignmentId: number,
  docId: number,
): Promise<AssessorDocumentSignedUrl> {
  const res = await apiClient.get<ApiEnvelope<AssessorDocumentSignedUrl>>(
    `/assessor/candidates/${assignmentId}/documents/${docId}/url`,
  );
  if (!res.data.data) throw new Error("Missing document signed URL");
  return res.data.data;
}

export function useAssessorDashboardQuery() {
  return useQuery({
    queryKey: assessorKeys.dashboard,
    queryFn: fetchAssessorDashboard,
  });
}

export function useAssessorCandidatesQuery(params: {
  q?: string;
  trade?: string;
  qualification?: string;
  status?: string;
  page?: number;
  page_size?: number;
}) {
  return useQuery({
    queryKey: assessorKeys.candidates(params),
    queryFn: () => fetchAssessorCandidates(params),
  });
}

export function useAssessorCandidateDetailQuery(assignmentId: number) {
  return useQuery({
    queryKey: assessorKeys.candidateDetail(assignmentId),
    queryFn: () => fetchAssessorCandidateDetail(assignmentId),
    enabled: Number.isFinite(assignmentId) && assignmentId > 0,
  });
}

export function useAssessorAvailabilityQuery() {
  return useQuery({
    queryKey: assessorKeys.availability,
    queryFn: async (): Promise<AssessorAvailabilitySlot[]> => {
      const res = await apiClient.get<ApiEnvelope<AssessorAvailabilitySlot[]>>(
        "/assessor/availability",
      );
      return res.data.data ?? [];
    },
  });
}

export function useAssessorQualificationDetailQuery(qualificationId: number | null) {
  return useQuery({
    queryKey: assessorKeys.qualDetail(qualificationId ?? 0),
    queryFn: async (): Promise<AssessorFullQualificationDetail> => {
      const res = await apiClient.get<ApiEnvelope<AssessorFullQualificationDetail>>(
        `/qualifications/${qualificationId}`,
      );
      if (!res.data.data) throw new Error("Missing qualification details");
      return res.data.data;
    },
    enabled: qualificationId !== null && qualificationId > 0,
  });
}

export function useConfirmQualificationMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: { assignmentId: number; note?: string; version?: number }) => {
      const res = await apiClient.post<ApiEnvelope<QualificationReviewActionResponse>>(
        `/assessor/candidates/${payload.assignmentId}/confirm-qualification`,
        { note: payload.note, version: payload.version },
      );
      if (!res.data.data) throw new Error("Missing confirmation response");
      return res.data.data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: assessorKeys.candidateDetail(data.assignment_id) });
      void qc.invalidateQueries({ queryKey: assessorKeys.dashboard });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidates"] });
    },
  });
}

export function useFlagMismatchMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: { assignmentId: number; reason: string; version?: number }) => {
      const res = await apiClient.post<ApiEnvelope<QualificationReviewActionResponse>>(
        `/assessor/candidates/${payload.assignmentId}/flag-mismatch`,
        { reason: payload.reason, version: payload.version },
      );
      if (!res.data.data) throw new Error("Missing mismatch response");
      return res.data.data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: assessorKeys.candidateDetail(data.assignment_id) });
      void qc.invalidateQueries({ queryKey: assessorKeys.dashboard });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidates"] });
    },
  });
}

export function useRequestMoreInfoMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: { assignmentId: number; message: string; version?: number }) => {
      const res = await apiClient.post<ApiEnvelope<QualificationReviewActionResponse>>(
        `/assessor/candidates/${payload.assignmentId}/request-more-info`,
        { message: payload.message, version: payload.version },
      );
      if (!res.data.data) throw new Error("Missing request-more-info response");
      return res.data.data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: assessorKeys.candidateDetail(data.assignment_id) });
      void qc.invalidateQueries({ queryKey: assessorKeys.dashboard });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidates"] });
    },
  });
}

export function useAssessorScheduleMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      assignmentId: number;
      scheduled_at: string;
      duration_minutes: number;
      mode?: "ONLINE" | "OFFLINE" | "HYBRID";
      venue?: string;
      instructions?: string;
      reason?: string;
      version?: number;
    }) => {
      const { assignmentId, ...body } = payload;
      const res = await apiClient.put<ApiEnvelope<AssessmentAssignment>>(
        `/assessor/candidates/${assignmentId}/schedule`,
        body,
      );
      if (!res.data.data) throw new Error("Missing scheduled assignment");
      return res.data.data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: assessorKeys.candidateDetail(data.id) });
      void qc.invalidateQueries({ queryKey: assessorKeys.dashboard });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidates"] });
    },
  });
}

export async function fetchAssessmentChecklist(assignmentId: number): Promise<ChecklistResponse> {
  const res = await apiClient.get<ApiEnvelope<ChecklistResponse>>(
    `/assessments/${assignmentId}/checklist`,
  );
  if (!res.data.data) throw new Error("Missing checklist payload");
  return res.data.data;
}

export function useChecklistQuery(assignmentId: number) {
  return useQuery({
    queryKey: assessorKeys.checklist(assignmentId),
    queryFn: () => fetchAssessmentChecklist(assignmentId),
    enabled: Number.isFinite(assignmentId) && assignmentId > 0,
  });
}

export function useStartAssessmentMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      assignmentId: number;
      method: IdentityCheckMethod;
      note?: string;
    }) => {
      const res = await apiClient.post<ApiEnvelope<ChecklistResponse>>(
        `/assessments/${payload.assignmentId}/start`,
        { method: payload.method, note: payload.note },
      );
      if (!res.data.data) throw new Error("Missing started checklist payload");
      return res.data.data;
    },
    onSuccess: (data) => {
      qc.setQueryData(assessorKeys.checklist(data.assignment_id), data);
      void qc.invalidateQueries({ queryKey: assessorKeys.candidateDetail(data.assignment_id) });
      void qc.invalidateQueries({ queryKey: assessorKeys.dashboard });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidates"] });
    },
  });
}

export function useUpsertResultMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      assignmentId: number;
      criterionId: number;
      score?: number | null;
      outcome?: string | null;
      observation?: string | null;
      version?: number | null;
      client_id?: string | null;
    }) => {
      const res = await apiClient.put<ApiEnvelope<AssessmentResult>>(
        `/assessments/${payload.assignmentId}/results/${payload.criterionId}`,
        {
          score: payload.score ?? null,
          outcome: payload.outcome ?? null,
          observation: payload.observation ?? null,
          version: payload.version ?? null,
          client_id: payload.client_id ?? null,
        },
      );
      if (!res.data.data) throw new Error("Missing saved result payload");
      return res.data.data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: assessorKeys.checklist(data.assignment_id) });
    },
  });
}

export function useUpdateResultFlagsMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      assignmentId: number;
      criterionId: number;
      is_borderline: boolean;
      needs_more_evidence: boolean;
      version?: number | null;
    }) => {
      const res = await apiClient.put<ApiEnvelope<AssessmentResult>>(
        `/assessments/${payload.assignmentId}/results/${payload.criterionId}/flags`,
        {
          is_borderline: payload.is_borderline,
          needs_more_evidence: payload.needs_more_evidence,
          version: payload.version ?? null,
        },
      );
      if (!res.data.data) throw new Error("Missing updated flags payload");
      return res.data.data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: assessorKeys.checklist(data.assignment_id) });
    },
  });
}

export function useAddObservationMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      assignmentId: number;
      task_id: number;
      criterion_id?: number | null;
      text: string;
    }) => {
      const res = await apiClient.post<ApiEnvelope<AssessorObservation>>(
        `/assessments/${payload.assignmentId}/observations`,
        {
          task_id: payload.task_id,
          criterion_id: payload.criterion_id ?? null,
          text: payload.text,
        },
      );
      if (!res.data.data) throw new Error("Missing created observation");
      return res.data.data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: assessorKeys.checklist(data.assignment_id) });
    },
  });
}

export function useSubmitAssessmentMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: { assignmentId: number; version?: number | null }) => {
      const res = await apiClient.post<ApiEnvelope<ChecklistResponse>>(
        `/assessments/${payload.assignmentId}/submit`,
        payload.version !== undefined ? { version: payload.version } : undefined,
      );
      if (!res.data.data) throw new Error("Missing submitted checklist payload");
      return res.data.data;
    },
    onSuccess: (data) => {
      qc.setQueryData(assessorKeys.checklist(data.assignment_id), data);
      void qc.invalidateQueries({ queryKey: assessorKeys.candidateDetail(data.assignment_id) });
      void qc.invalidateQueries({ queryKey: assessorKeys.dashboard });
      void qc.invalidateQueries({ queryKey: ["assessor", "candidates"] });
    },
  });
}

export function useRequestCorrectionMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      assignmentId: number;
      criterion_id: number;
      new_score?: number | null;
      new_outcome?: string | null;
      reason: string;
    }) => {
      const res = await apiClient.post<ApiEnvelope<AssessmentCorrection>>(
        `/assessments/${payload.assignmentId}/corrections`,
        {
          criterion_id: payload.criterion_id,
          new_score: payload.new_score ?? null,
          new_outcome: payload.new_outcome ?? null,
          reason: payload.reason,
        },
      );
      if (!res.data.data) throw new Error("Missing correction request response");
      return res.data.data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: assessorKeys.checklist(data.assignment_id) });
    },
  });
}

export function useScoringFlagsQuery(assignmentId: number) {
  return useQuery({
    queryKey: ["assessor", "scoring-flags", assignmentId],
    enabled: assignmentId > 0,
    retry: false,
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<ScoringFlagListResponse>>(
        `/assessments/${assignmentId}/scoring-flags`,
      );
      if (!res.data.data) throw new Error("Missing scoring flags payload");
      return res.data.data;
    },
  });
}

export function useAnalyzeScoringMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const res = await apiClient.post<ApiEnvelope<ScoringAnalysisResponse>>(
        `/assessments/${assignmentId}/analyze-scoring`,
      );
      if (!res.data.data) throw new Error("Missing scoring analysis response");
      return res.data.data;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor", "scoring-flags", assignmentId] });
      void qc.invalidateQueries({ queryKey: assessorKeys.checklist(assignmentId) });
    },
  });
}

export function useAcknowledgeScoringFlagMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (flagId: number) => {
      const res = await apiClient.post<ApiEnvelope<ScoringFlagRead>>(
        `/scoring-flags/${flagId}/acknowledge`,
      );
      if (!res.data.data) throw new Error("Missing acknowledged scoring flag");
      return res.data.data;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor", "scoring-flags", assignmentId] });
      void qc.invalidateQueries({ queryKey: assessorKeys.checklist(assignmentId) });
    },
  });
}

export function useDismissScoringFlagMutation(assignmentId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: { flagId: number; reason: string }) => {
      const res = await apiClient.post<ApiEnvelope<ScoringFlagRead>>(
        `/scoring-flags/${payload.flagId}/dismiss`,
        { reason: payload.reason },
      );
      if (!res.data.data) throw new Error("Missing dismissed scoring flag");
      return res.data.data;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["assessor", "scoring-flags", assignmentId] });
      void qc.invalidateQueries({ queryKey: assessorKeys.checklist(assignmentId) });
    },
  });
}
