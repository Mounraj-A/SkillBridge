import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";

export type RoleLiteral = "WORKER" | "ASSESSOR" | "ADMIN" | "AWARDING_REVIEWER";
export type AssessmentMode = "ONLINE" | "OFFLINE" | "HYBRID";

export interface AdminDashboardKPIs {
  total_workers: number;
  total_assessors: number;
  active_assessors: number;
  total_qualifications: number;
  active_qualifications: number;
  total_assignments: number;
  assignments_by_status: Record<string, number>;
  suppression_threshold?: number;
  evidence_verified_count?: number | null;
  evidence_verified_suppressed?: boolean;
  reports_final_count?: number | null;
  reports_final_suppressed?: boolean;
  open_appeals_count?: number | null;
  open_appeals_suppressed?: boolean;
  pending_corrections_count?: number | null;
  completed_enrolments_count?: number | null;
  completed_enrolments_suppressed?: boolean;
}

export interface AdminUser {
  id: number;
  name: string;
  email: string | null;
  mobile: string | null;
  role: RoleLiteral;
  status: string;
  language: string;
  otp_verified: boolean;
  mfa_enabled: boolean;
  created_at: string;
  worker_profile_id: number | null;
  assessor_profile_id: number | null;
  qualification_choice_code: string | null;
  qualification_choice_status: string | null;
}

export interface AssessorCredential {
  id: number;
  assessor_id: number;
  name: string;
  credential_type: string;
  issuer: string;
  valid_from: string;
  valid_until: string;
  status: "PENDING" | "VERIFIED" | "REJECTED" | "EXPIRED";
  verified_by: number | null;
  verified_at: string | null;
  created_at: string;
}

export interface AssessorAvailability {
  id: number;
  assessor_id: number;
  start_at: string;
  end_at: string;
  notes: string | null;
  created_at: string;
}

export interface AssessorProfile {
  id: number;
  user_id: number;
  user_name: string;
  user_email: string | null;
  user_mobile: string | null;
  user_status: string;
  trade_specialisations: string[];
  region: string | null;
  active: boolean;
  created_at: string;
  updated_at: string;
  credentials: AssessorCredential[];
  availability_slots: AssessorAvailability[];
}

export interface AssessmentTask {
  id: number;
  nos_id: number;
  nos_code: string;
  title: string;
  sort_order: number;
}

export interface AssessmentStatusHistory {
  id: number;
  from_status: string | null;
  to_status: string;
  actor_id: number;
  reason: string | null;
  at: string;
}

export interface AssessmentAssignment {
  id: number;
  worker_id: number;
  worker_name: string;
  assessor_id: number | null;
  assessor_name: string | null;
  qualification_id: number;
  qualification_code: string;
  qualification_title: string;
  qualification_version_id: number;
  qualification_version: string;
  is_illustrative: boolean;
  warning: string | null;
  mode: AssessmentMode;
  scheduled_at: string | null;
  duration_minutes: number;
  venue: string | null;
  status: string;
  created_by: number;
  version: number;
  created_at: string;
  updated_at: string;
  tasks: AssessmentTask[];
  history: AssessmentStatusHistory[];
}

export interface AssessorSuggestionItem {
  assessor_id: number;
  assessor_name: string;
  trade_specialisations: string[];
  region: string | null;
  location_match: boolean;
  open_assignments_count: number;
  credential_summary: string;
  reasons: string[];
}

export interface ExcludedAssessorItem {
  assessor_id: number;
  assessor_name: string;
  reasons: string[];
}

export interface AssessorSuggestionsResponse {
  assignment_id: number;
  qualification_code: string;
  qualification_title: string;
  scheduled_at: string | null;
  duration_minutes: number;
  coarse_worker_location: string | null;
  advisory_notice: string;
  eligible: AssessorSuggestionItem[];
  excluded: ExcludedAssessorItem[];
}

export const adminKeys = {
  dashboard: ["admin", "dashboard"] as const,
  users: (filters: { search?: string; role?: string; status?: string }) =>
    ["admin", "users", filters] as const,
  assessors: ["admin", "assessors"] as const,
  assessments: (status?: string) => ["admin", "assessments", status ?? "ALL"] as const,
  assessorSuggestions: (assignmentId: number) =>
    ["admin", "assessments", assignmentId, "assessor-suggestions"] as const,
};

export async function fetchAdminDashboard(): Promise<AdminDashboardKPIs> {
  const res = await apiClient.get<ApiEnvelope<AdminDashboardKPIs>>("/admin/dashboard");
  if (!res.data.data) throw new Error("Missing dashboard KPIs");
  return res.data.data;
}

export async function fetchAdminUsers(filters: {
  search?: string;
  role?: string;
  status?: string;
}): Promise<AdminUser[]> {
  const params = new URLSearchParams();
  if (filters.search?.trim()) params.set("search", filters.search.trim());
  if (filters.role) params.set("role", filters.role);
  if (filters.status) params.set("status", filters.status);
  const qs = params.toString();
  const res = await apiClient.get<ApiEnvelope<AdminUser[]>>(
    `/admin/users${qs ? `?${qs}` : ""}`,
  );
  return res.data.data ?? [];
}

export async function createAdminManagedUser(payload: {
  name: string;
  email?: string;
  mobile?: string;
  password: string;
  role: "ADMIN" | "ASSESSOR" | "AWARDING_REVIEWER";
  language?: "en" | "ta";
}): Promise<AdminUser> {
  const res = await apiClient.post<ApiEnvelope<AdminUser>>("/admin/users", payload);
  if (!res.data.data) throw new Error("Missing created user");
  return res.data.data;
}

export async function setAdminUserActive(params: {
  userId: number;
  active: boolean;
}): Promise<AdminUser> {
  const action = params.active ? "activate" : "deactivate";
  const res = await apiClient.post<ApiEnvelope<AdminUser>>(
    `/admin/users/${params.userId}/${action}`,
  );
  if (!res.data.data) throw new Error("Missing updated user");
  return res.data.data;
}

export async function changeAdminUserRole(params: {
  userId: number;
  role: RoleLiteral;
}): Promise<AdminUser> {
  const res = await apiClient.patch<ApiEnvelope<AdminUser>>(
    `/admin/users/${params.userId}/role`,
    { role: params.role },
  );
  if (!res.data.data) throw new Error("Missing updated user");
  return res.data.data;
}

export async function fetchAdminAssessors(): Promise<AssessorProfile[]> {
  const res = await apiClient.get<ApiEnvelope<AssessorProfile[]>>("/admin/assessors");
  return res.data.data ?? [];
}

export async function createAssessorProfile(payload: {
  user_id: number;
  trade_specialisations: string[];
  region?: string;
  active?: boolean;
}): Promise<AssessorProfile> {
  const res = await apiClient.post<ApiEnvelope<AssessorProfile>>("/admin/assessors", payload);
  if (!res.data.data) throw new Error("Missing assessor profile");
  return res.data.data;
}

export async function updateAssessorProfile(params: {
  assessorId: number;
  trade_specialisations?: string[];
  region?: string;
  active?: boolean;
}): Promise<AssessorProfile> {
  const res = await apiClient.patch<ApiEnvelope<AssessorProfile>>(
    `/admin/assessors/${params.assessorId}`,
    {
      trade_specialisations: params.trade_specialisations,
      region: params.region,
      active: params.active,
    },
  );
  if (!res.data.data) throw new Error("Missing updated assessor");
  return res.data.data;
}

export async function addAssessorCredential(params: {
  assessorId: number;
  name: string;
  credential_type: string;
  issuer: string;
  valid_from: string;
  valid_until: string;
}): Promise<AssessorCredential> {
  const { assessorId, ...body } = params;
  const res = await apiClient.post<ApiEnvelope<AssessorCredential>>(
    `/admin/assessors/${assessorId}/credentials`,
    body,
  );
  if (!res.data.data) throw new Error("Missing credential");
  return res.data.data;
}

export async function verifyAssessorCredential(params: {
  assessorId: number;
  credId: number;
  status: "VERIFIED" | "REJECTED";
}): Promise<AssessorCredential> {
  const res = await apiClient.post<ApiEnvelope<AssessorCredential>>(
    `/admin/assessors/${params.assessorId}/credentials/${params.credId}/verify`,
    { status: params.status },
  );
  if (!res.data.data) throw new Error("Missing credential verification");
  return res.data.data;
}

export async function addAssessorAvailability(params: {
  assessorId: number;
  start_at: string;
  end_at: string;
  notes?: string;
}): Promise<AssessorAvailability> {
  const { assessorId, ...body } = params;
  const res = await apiClient.post<ApiEnvelope<AssessorAvailability>>(
    `/admin/assessors/${assessorId}/availability`,
    body,
  );
  if (!res.data.data) throw new Error("Missing availability window");
  return res.data.data;
}

export async function fetchAdminAssessments(
  status?: string,
): Promise<AssessmentAssignment[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : "";
  const res = await apiClient.get<ApiEnvelope<AssessmentAssignment[]>>(`/assessments${qs}`);
  return res.data.data ?? [];
}

export async function createAssessmentAssignment(payload: {
  worker_id: number;
  mode: AssessmentMode;
  note?: string;
}): Promise<AssessmentAssignment> {
  const res = await apiClient.post<ApiEnvelope<AssessmentAssignment>>("/assessments", payload);
  if (!res.data.data) throw new Error("Missing created assessment");
  return res.data.data;
}

export async function assignAssessorToAssessment(params: {
  assignmentId: number;
  assessor_id: number;
  version: number;
  reason?: string;
}): Promise<AssessmentAssignment> {
  const { assignmentId, ...body } = params;
  const res = await apiClient.post<ApiEnvelope<AssessmentAssignment>>(
    `/assessments/${assignmentId}/assign`,
    body,
  );
  if (!res.data.data) throw new Error("Missing updated assignment");
  return res.data.data;
}

export async function scheduleAssessmentAssignment(params: {
  assignmentId: number;
  scheduled_at: string;
  duration_minutes: number;
  mode?: AssessmentMode;
  venue?: string;
  version: number;
  reason?: string;
}): Promise<AssessmentAssignment> {
  const { assignmentId, ...body } = params;
  const res = await apiClient.put<ApiEnvelope<AssessmentAssignment>>(
    `/assessments/${assignmentId}/schedule`,
    body,
  );
  if (!res.data.data) throw new Error("Missing scheduled assignment");
  return res.data.data;
}

export async function cancelAssessmentAssignment(params: {
  assignmentId: number;
  reason: string;
  version: number;
}): Promise<AssessmentAssignment> {
  const { assignmentId, ...body } = params;
  const res = await apiClient.post<ApiEnvelope<AssessmentAssignment>>(
    `/assessments/${assignmentId}/cancel`,
    body,
  );
  if (!res.data.data) throw new Error("Missing cancelled assignment");
  return res.data.data;
}

export function useAdminDashboardQuery() {
  return useQuery({ queryKey: adminKeys.dashboard, queryFn: fetchAdminDashboard });
}

export function useAdminUsersQuery(filters: {
  search?: string;
  role?: string;
  status?: string;
}) {
  return useQuery({
    queryKey: adminKeys.users(filters),
    queryFn: () => fetchAdminUsers(filters),
  });
}

export function useCreateAdminUserMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: createAdminManagedUser,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "users"] });
      void qc.invalidateQueries({ queryKey: adminKeys.dashboard });
    },
  });
}

export function useSetAdminUserActiveMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: setAdminUserActive,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "users"] });
      void qc.invalidateQueries({ queryKey: adminKeys.dashboard });
    },
  });
}

export function useChangeUserRoleMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: changeAdminUserRole,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "users"] });
    },
  });
}

export function useAdminAssessorsQuery() {
  return useQuery({ queryKey: adminKeys.assessors, queryFn: fetchAdminAssessors });
}

export function useCreateAssessorMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: createAssessorProfile,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: adminKeys.assessors });
      void qc.invalidateQueries({ queryKey: ["admin", "users"] });
      void qc.invalidateQueries({ queryKey: adminKeys.dashboard });
    },
  });
}

export function useUpdateAssessorMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: updateAssessorProfile,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: adminKeys.assessors });
      void qc.invalidateQueries({ queryKey: adminKeys.dashboard });
    },
  });
}

export function useAddCredentialMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: addAssessorCredential,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: adminKeys.assessors });
    },
  });
}

export function useVerifyCredentialMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: verifyAssessorCredential,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: adminKeys.assessors });
    },
  });
}

export function useAddAvailabilityMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: addAssessorAvailability,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: adminKeys.assessors });
    },
  });
}

export function useAdminAssessmentsQuery(status?: string) {
  return useQuery({
    queryKey: adminKeys.assessments(status),
    queryFn: () => fetchAdminAssessments(status),
  });
}

export function useCreateAssessmentMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: createAssessmentAssignment,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "assessments"] });
      void qc.invalidateQueries({ queryKey: adminKeys.dashboard });
    },
  });
}

export function useAssignAssessorMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: assignAssessorToAssessment,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "assessments"] });
      void qc.invalidateQueries({ queryKey: adminKeys.dashboard });
    },
  });
}

export function useScheduleAssessmentMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: scheduleAssessmentAssignment,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "assessments"] });
      void qc.invalidateQueries({ queryKey: adminKeys.dashboard });
    },
  });
}

export async function fetchAssessorSuggestions(
  assignmentId: number,
): Promise<AssessorSuggestionsResponse> {
  const res = await apiClient.get<ApiEnvelope<AssessorSuggestionsResponse>>(
    `/assessments/${assignmentId}/assessor-suggestions`,
  );
  if (!res.data.data) throw new Error("Missing assessor suggestions");
  return res.data.data;
}

export function useAssessorSuggestionsQuery(assignmentId: number | null) {
  return useQuery({
    queryKey: adminKeys.assessorSuggestions(assignmentId ?? 0),
    queryFn: () => fetchAssessorSuggestions(assignmentId as number),
    enabled: assignmentId !== null && assignmentId > 0,
  });
}

export function useCancelAssessmentMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: cancelAssessmentAssignment,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "assessments"] });
      void qc.invalidateQueries({ queryKey: adminKeys.dashboard });
    },
  });
}
