import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";

export type ExperienceStatus = "DRAFT" | "SUBMITTED";
export type SkillSource = "AI" | "MANUAL";
export type SkillStatus = "DECLARED" | "CONFIRMED" | "REMOVED";
export type ConsentType = "DATA" | "MEDIA" | "GPS" | "AI" | "RESEARCH";
export type DocumentType =
  | "CERTIFICATE"
  | "EMPLOYER_LETTER"
  | "WORK_SAMPLE"
  | "ID_DOC"
  | "OTHER";

export interface WorkerProfile {
  id: number;
  user_id: number;
  trade: string | null;
  years_experience: number | null;
  location: string | null;
  dob: string | null;
  gender: string | null;
  preferred_language: string;
  completion_percentage: number;
  missing_items: string[];
  created_at: string;
  updated_at: string;
}

export interface WorkerProfileUpdatePayload {
  trade?: string | null;
  years_experience?: number | null;
  location?: string | null;
  dob?: string | null;
  gender?: string | null;
  preferred_language?: string | null;
}

export interface WorkExperience {
  id: number;
  worker_id: number;
  trade: string | null;
  role_title: string | null;
  employer_name: string | null;
  years_experience: number | null;
  daily_activities: string | null;
  original_description: string;
  status: ExperienceStatus;
  created_at: string;
  updated_at: string;
}

export interface WorkExperienceCreatePayload {
  trade?: string | null;
  role_title?: string | null;
  employer_name?: string | null;
  years_experience?: number | null;
  daily_activities?: string | null;
  original_description: string;
  status: ExperienceStatus;
}

export interface WorkExperienceUpdatePayload {
  trade?: string | null;
  role_title?: string | null;
  employer_name?: string | null;
  years_experience?: number | null;
  daily_activities?: string | null;
  status?: ExperienceStatus;
}

export interface WorkerDocument {
  id: number;
  worker_id: number;
  doc_type: string;
  original_filename: string;
  storage_key: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  created_at: string;
}

export interface WorkerSkill {
  id: number;
  worker_id: number;
  skill_name: string;
  source: SkillSource;
  confidence: number | null;
  status: SkillStatus;
  created_at: string;
  updated_at: string;
}

export interface WorkerSkillUpsertItem {
  id?: number | null;
  skill_name: string;
  source: SkillSource;
  confidence?: number | null;
  status: SkillStatus;
}

export interface ConsentRecord {
  id: number;
  user_id: number;
  consent_type: ConsentType;
  version: string;
  granted: boolean;
  ip: string | null;
  device: string | null;
  created_at: string;
}

export interface ConsentsOverview {
  current: Partial<Record<ConsentType, ConsentRecord>>;
  history: ConsentRecord[];
}

export interface DeletionRequest {
  id: number;
  worker_id: number;
  user_id: number;
  reason: string | null;
  status: string;
  requested_at: string;
  resolved_at: string | null;
}

export interface ExtractSkillsResponse {
  extraction_id: number;
  detected_language: string;
  model_name: string;
  model_version: string;
  used_fallback: boolean;
  input_reference: string;
  skills: Array<{
    name: string;
    confidence: number;
    source_span: string;
  }>;
  created_at: string;
}

export interface AITaskStatus {
  task_id: string;
  task_type: string;
  status: "PENDING" | "PROCESSING" | "COMPLETED" | "FAILED";
  language_hint: string | null;
  result: {
    text: string;
    language: string;
    segments: Array<{ start: number; end: number; text: string }>;
  } | null;
  error_message: string | null;
  model_name: string | null;
  model_version: string | null;
  created_at: string;
  updated_at: string;
}

export const workerKeys = {
  profile: ["worker", "profile"] as const,
  consents: ["worker", "consents"] as const,
  experiences: ["worker", "experiences"] as const,
  documents: ["worker", "documents"] as const,
  skills: ["worker", "skills"] as const,
  qualificationMatches: ["worker", "qualificationMatches"] as const,
  qualificationChoice: ["worker", "qualificationChoice"] as const,
  qualificationDetail: (id: number) => ["worker", "qualificationDetail", id] as const,
  assessments: ["worker", "assessments"] as const,
  notifications: ["worker", "notifications"] as const,
};

export interface WorkerAssessmentTask {
  id: number;
  nos_id: number;
  nos_code: string;
  title: string;
  sort_order: number;
}

export interface WorkerAssessment {
  id: number;
  status: string;
  mode: "ONLINE" | "OFFLINE" | "HYBRID";
  scheduled_at: string | null;
  duration_minutes: number;
  venue: string | null;
  instructions: string | null;
  qualification_code: string;
  qualification_title: string;
  qualification_version: string;
  is_illustrative: boolean;
  assessor_display_name: string | null;
  approval_status_label?: string | null;
  tasks: WorkerAssessmentTask[];
  updated_at: string;
}

export interface WorkerNotification {
  id: number;
  notification_type: string;
  title: string;
  body: string;
  entity_type: string;
  entity_id: string;
  read_at: string | null;
  created_at: string;
}

export type MatchBand = "STRONG" | "PARTIAL" | "WEAK";
export type QualificationChoiceStatus =
  | "CHOSEN"
  | "REVIEW_REQUESTED"
  | "CONFIRMED_BY_ASSESSOR"
  | "REJECTED_BY_ASSESSOR";

export interface MatchedNOSItem {
  nos_id: number;
  nos_code: string;
  nos_title: string;
  matched_skill_id: number | null;
  matched_skill_name: string;
  matched_criterion_code: string;
  strength: number;
}

export interface UnmatchedNOSItem {
  nos_id: number;
  nos_code: string;
  nos_title: string;
  best_strength: number;
}

export interface QualificationMatchItem {
  id: number;
  run_id: string;
  qualification_id: number;
  qualification_version_id: number;
  qualification_code: string;
  qualification_title: string;
  nsqf_level: number | null;
  sector: string;
  version: string;
  is_illustrative: boolean;
  score: number;
  band: MatchBand;
  trade_hint_matched: boolean;
  matched_nos: MatchedNOSItem[];
  unmatched_nos: UnmatchedNOSItem[];
  input_skill_ids: number[];
  model_name: string;
  model_version: string;
  engine_version: string;
  explanation: string;
  created_at: string;
}

export interface QualificationMatchRunResponse {
  run_id: string | null;
  reused_cached_run: boolean;
  no_strong_match: boolean;
  message: string;
  disclaimer: string;
  suggestions: QualificationMatchItem[];
}

export interface WorkerQualificationChoice {
  id: number;
  worker_id: number;
  qualification_version_id: number;
  qualification_id: number;
  qualification_code: string;
  qualification_title: string;
  nsqf_level: number | null;
  is_illustrative: boolean;
  version: string;
  chosen_version_status: string;
  chosen_version_is_active: boolean;
  match_id: number | null;
  status: QualificationChoiceStatus;
  note: string | null;
  assessor_review_note: string | null;
  reviewed_at: string | null;
  info_requested_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkerQualificationDetail {
  id: number;
  code: string;
  title: string;
  nsqf_level: number | null;
  sector: string;
  is_illustrative: boolean;
  active_version: {
    id: number;
    version: string;
    effective_from: string | null;
    effective_to: string | null;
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
      sort_order: number;
      criteria: Array<{
        id: number;
        criterion_code: string;
        description: string;
      }>;
    }>;
  };
}

export async function fetchWorkerProfile(): Promise<WorkerProfile> {
  const res = await apiClient.get<ApiEnvelope<WorkerProfile>>("/workers/me");
  if (!res.data.data) throw new Error("Missing worker profile");
  return res.data.data;
}

export async function updateWorkerProfile(
  payload: WorkerProfileUpdatePayload,
): Promise<WorkerProfile> {
  const res = await apiClient.put<ApiEnvelope<WorkerProfile>>("/workers/me", payload);
  if (!res.data.data) throw new Error("Missing updated profile");
  return res.data.data;
}

export async function fetchConsents(): Promise<ConsentsOverview> {
  const res = await apiClient.get<ApiEnvelope<ConsentsOverview>>("/consents");
  if (!res.data.data) throw new Error("Missing consents overview");
  return res.data.data;
}

export async function postConsent(payload: {
  consent_type: ConsentType;
  version: string;
  granted: boolean;
}): Promise<ConsentRecord> {
  const res = await apiClient.post<ApiEnvelope<ConsentRecord>>("/consents", payload);
  if (!res.data.data) throw new Error("Missing consent record");
  return res.data.data;
}

export async function fetchExperiences(): Promise<WorkExperience[]> {
  const res = await apiClient.get<ApiEnvelope<WorkExperience[]>>("/workers/me/experience");
  return res.data.data ?? [];
}

export async function createExperience(
  payload: WorkExperienceCreatePayload,
): Promise<WorkExperience> {
  const res = await apiClient.post<ApiEnvelope<WorkExperience>>(
    "/workers/me/experience",
    payload,
  );
  if (!res.data.data) throw new Error("Missing created experience");
  return res.data.data;
}

export async function updateExperience(
  expId: number,
  payload: WorkExperienceUpdatePayload,
): Promise<WorkExperience> {
  const res = await apiClient.put<ApiEnvelope<WorkExperience>>(
    `/workers/me/experience/${expId}`,
    payload,
  );
  if (!res.data.data) throw new Error("Missing updated experience");
  return res.data.data;
}

export async function fetchDocuments(): Promise<WorkerDocument[]> {
  const res = await apiClient.get<ApiEnvelope<WorkerDocument[]>>("/workers/me/documents");
  return res.data.data ?? [];
}

export async function uploadWorkerDocument(
  file: File,
  docType: DocumentType,
): Promise<WorkerDocument> {
  const form = new FormData();
  form.append("file", file);
  form.append("doc_type", docType);
  const res = await apiClient.post<ApiEnvelope<WorkerDocument>>(
    "/workers/me/documents",
    form,
    { headers: { "Content-Type": "multipart/form-data" } },
  );
  if (!res.data.data) throw new Error("Missing uploaded document");
  return res.data.data;
}

export async function fetchWorkerSkills(): Promise<WorkerSkill[]> {
  const res = await apiClient.get<ApiEnvelope<WorkerSkill[]>>("/workers/me/skills");
  return res.data.data ?? [];
}

export async function putWorkerSkills(
  skills: WorkerSkillUpsertItem[],
): Promise<WorkerSkill[]> {
  const res = await apiClient.put<ApiEnvelope<WorkerSkill[]>>("/workers/me/skills", {
    skills,
  });
  return res.data.data ?? [];
}

export async function exportWorkerData(): Promise<Record<string, unknown>> {
  const res = await apiClient.get<ApiEnvelope<Record<string, unknown>>>(
    "/workers/me/export",
  );
  if (!res.data.data) throw new Error("Missing export data");
  return res.data.data;
}

export async function requestWorkerDeletion(reason?: string): Promise<DeletionRequest> {
  const res = await apiClient.delete<ApiEnvelope<DeletionRequest>>("/workers/me", {
    data: reason ? { reason } : undefined,
  });
  if (!res.data.data) throw new Error("Missing deletion request");
  return res.data.data;
}

export async function extractSkillsWithAI(payload: {
  text: string;
  language?: "en" | "ta";
  input_reference?: string;
}): Promise<ExtractSkillsResponse> {
  const res = await apiClient.post<ApiEnvelope<ExtractSkillsResponse>>(
    "/ai/extract-skills",
    payload,
  );
  if (!res.data.data) throw new Error("Missing extraction output");
  return res.data.data;
}

export async function enqueueAudioTranscription(
  file: Blob,
  filename: string,
  language?: "en" | "ta" | "auto",
): Promise<{ task_id: string; status: string }> {
  const form = new FormData();
  form.append("file", file, filename);
  if (language) {
    form.append("language", language);
  }
  const res = await apiClient.post<ApiEnvelope<{ task_id: string; status: string }>>(
    "/ai/transcribe",
    form,
    { headers: { "Content-Type": "multipart/form-data" } },
  );
  if (!res.data.data) throw new Error("Missing transcription task response");
  return res.data.data;
}

export async function fetchAITaskStatus(taskId: string): Promise<AITaskStatus> {
  const res = await apiClient.get<ApiEnvelope<AITaskStatus>>(`/ai/tasks/${taskId}`);
  if (!res.data.data) throw new Error("Missing AI task status");
  return res.data.data;
}

export function useWorkerProfileQuery() {
  return useQuery({
    queryKey: workerKeys.profile,
    queryFn: fetchWorkerProfile,
  });
}

export function useConsentsQuery() {
  return useQuery({
    queryKey: workerKeys.consents,
    queryFn: fetchConsents,
  });
}

export function useExperiencesQuery() {
  return useQuery({
    queryKey: workerKeys.experiences,
    queryFn: fetchExperiences,
  });
}

export function useDocumentsQuery() {
  return useQuery({
    queryKey: workerKeys.documents,
    queryFn: fetchDocuments,
  });
}

export function useWorkerSkillsQuery() {
  return useQuery({
    queryKey: workerKeys.skills,
    queryFn: fetchWorkerSkills,
  });
}

export function useUpdateProfileMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: updateWorkerProfile,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: workerKeys.profile });
    },
  });
}

export function usePostConsentMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: postConsent,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: workerKeys.consents });
      void qc.invalidateQueries({ queryKey: workerKeys.profile });
    },
  });
}

export function useCreateExperienceMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: createExperience,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: workerKeys.experiences });
      void qc.invalidateQueries({ queryKey: workerKeys.profile });
    },
  });
}

export function useUpdateExperienceMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      expId,
      payload,
    }: {
      expId: number;
      payload: WorkExperienceUpdatePayload;
    }) => updateExperience(expId, payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: workerKeys.experiences });
      void qc.invalidateQueries({ queryKey: workerKeys.profile });
    },
  });
}

export function useUploadDocumentMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ file, docType }: { file: File; docType: DocumentType }) =>
      uploadWorkerDocument(file, docType),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: workerKeys.documents });
    },
  });
}

export function usePutSkillsMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: putWorkerSkills,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: workerKeys.skills });
      void qc.invalidateQueries({ queryKey: workerKeys.profile });
    },
  });
}

export async function fetchLatestQualificationMatches(): Promise<QualificationMatchRunResponse> {
  const res = await apiClient.get<ApiEnvelope<QualificationMatchRunResponse>>(
    "/qualifications/match/latest",
  );
  if (!res.data.data) throw new Error("Missing qualification match response");
  return res.data.data;
}

export async function runQualificationMatch(
  force = false,
): Promise<QualificationMatchRunResponse> {
  const res = await apiClient.post<ApiEnvelope<QualificationMatchRunResponse>>(
    `/qualifications/match?force=${force ? "true" : "false"}`,
  );
  if (!res.data.data) throw new Error("Missing qualification match run response");
  return res.data.data;
}

export async function fetchMyQualificationChoice(): Promise<WorkerQualificationChoice | null> {
  const res = await apiClient.get<ApiEnvelope<WorkerQualificationChoice | null>>(
    "/workers/me/qualification-choice",
  );
  const raw = res.data.data;
  if (!raw || typeof raw !== "object" || !("qualification_code" in raw)) {
    return null;
  }
  return raw;
}

export async function chooseQualification(payload: {
  qualification_version_id: number;
  match_id?: number | null;
  note?: string;
}): Promise<WorkerQualificationChoice> {
  const res = await apiClient.post<ApiEnvelope<WorkerQualificationChoice>>(
    "/workers/me/qualification-choice",
    payload,
  );
  if (!res.data.data) throw new Error("Missing qualification choice response");
  return res.data.data;
}

export async function requestQualificationReview(
  note?: string,
): Promise<WorkerQualificationChoice> {
  const res = await apiClient.post<ApiEnvelope<WorkerQualificationChoice>>(
    "/workers/me/qualification-choice/request-review",
    note ? { note } : undefined,
  );
  if (!res.data.data) throw new Error("Missing qualification review response");
  return res.data.data;
}

export async function fetchWorkerQualificationDetail(
  qualificationId: number,
): Promise<WorkerQualificationDetail> {
  const res = await apiClient.get<ApiEnvelope<WorkerQualificationDetail>>(
    `/qualifications/${qualificationId}`,
  );
  if (!res.data.data) throw new Error("Missing qualification details");
  return res.data.data;
}

export function useLatestQualificationMatchesQuery() {
  return useQuery({
    queryKey: workerKeys.qualificationMatches,
    queryFn: fetchLatestQualificationMatches,
  });
}

export function useRunQualificationMatchMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (force?: boolean) => runQualificationMatch(Boolean(force)),
    onSuccess: (data) => {
      qc.setQueryData(workerKeys.qualificationMatches, data);
    },
  });
}

export function useWorkerQualificationChoiceQuery() {
  return useQuery({
    queryKey: workerKeys.qualificationChoice,
    queryFn: fetchMyQualificationChoice,
  });
}

export function useChooseQualificationMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: chooseQualification,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: workerKeys.qualificationChoice });
    },
  });
}

export function useRequestQualificationReviewMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (note?: string) => requestQualificationReview(note),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: workerKeys.qualificationChoice });
    },
  });
}

export function useWorkerQualificationDetailQuery(qualificationId: number | null) {
  return useQuery({
    queryKey: workerKeys.qualificationDetail(qualificationId ?? 0),
    queryFn: () => fetchWorkerQualificationDetail(qualificationId ?? 0),
    enabled: qualificationId !== null && qualificationId > 0,
  });
}

export async function fetchMyAssessments(): Promise<WorkerAssessment[]> {
  const res = await apiClient.get<ApiEnvelope<WorkerAssessment[]>>("/workers/me/assessments");
  return Array.isArray(res.data.data) ? res.data.data : [];
}

export function useWorkerAssessmentsQuery() {
  return useQuery({
    queryKey: workerKeys.assessments,
    queryFn: fetchMyAssessments,
  });
}

export async function fetchMyNotifications(): Promise<WorkerNotification[]> {
  const res = await apiClient.get<ApiEnvelope<WorkerNotification[]>>("/workers/me/notifications");
  return Array.isArray(res.data.data) ? res.data.data : [];
}

export async function markMyNotificationRead(notificationId: number): Promise<WorkerNotification> {
  const res = await apiClient.post<ApiEnvelope<WorkerNotification>>(
    `/workers/me/notifications/${notificationId}/read`,
  );
  if (!res.data.data) throw new Error("Missing updated notification");
  return res.data.data;
}

export function useWorkerNotificationsQuery() {
  return useQuery({
    queryKey: workerKeys.notifications,
    queryFn: fetchMyNotifications,
  });
}

export function useMarkNotificationReadMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: markMyNotificationRead,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: workerKeys.notifications });
    },
  });
}
