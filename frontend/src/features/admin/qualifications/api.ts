import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "../../../services/apiClient";
import { ApiEnvelope } from "../../../services/errorMapper";

export type VersionStatus = "DRAFT" | "ACTIVE" | "RETIRED";
export type EmbeddingStatus = "PENDING" | "DONE" | "FAILED";
export type ScoringType = "NUMERIC" | "CATEGORICAL" | "PASS_FAIL";

export interface RubricLevel {
  id: number;
  label: string;
  score_value: number | null;
  outcome_value: string | null;
  description: string;
  sort_order: number;
}

export interface Rubric {
  id: number;
  title: string;
  notes: string | null;
  levels: RubricLevel[];
}

export interface PerformanceCriterion {
  id: number;
  criterion_code: string;
  description: string;
  max_score: number | null;
  required_level: number | null;
  mandatory: boolean;
  safety_critical: boolean;
  scoring_type: ScoringType;
  allowed_outcomes: string[] | null;
  has_embedding: boolean;
  sort_order: number;
  rubric: Rubric | null;
}

export interface QualificationNOS {
  id: number;
  nos_code: string;
  qp_id: number | null;
  title: string;
  description: string | null;
  sort_order: number;
  criteria: PerformanceCriterion[];
}

export interface QualificationPack {
  id: number;
  qp_code: string;
  title: string;
  description: string | null;
}

export interface QualificationVersionSummary {
  id: number;
  qualification_id: number;
  version: string;
  status: VersionStatus;
  is_active: boolean;
  effective_from: string | null;
  effective_to: string | null;
  retired_at: string | null;
  embedding_status: EmbeddingStatus;
  embedding_model: string | null;
  embedding_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface QualificationVersionDetail extends QualificationVersionSummary {
  packs: QualificationPack[];
  nos_items: QualificationNOS[];
}

export interface QualificationSummary {
  id: number;
  code: string;
  title: string;
  nsqf_level: number | null;
  sector: string;
  full_programme_hours?: string | number | null;
  status: string;
  is_illustrative: boolean;
  created_at: string;
  updated_at: string;
  versions: QualificationVersionSummary[];
}

export interface QualificationDetail {
  id: number;
  code: string;
  title: string;
  nsqf_level: number | null;
  sector: string;
  full_programme_hours?: string | number | null;
  status: string;
  is_illustrative: boolean;
  created_at: string;
  updated_at: string;
  versions: QualificationVersionDetail[];
}

export interface ImportRowError {
  row: number;
  field: string;
  message: string;
}

export interface QualificationImportResponse {
  dry_run: boolean;
  valid: boolean;
  format: "json" | "csv";
  qualification_code: string | null;
  version: string | null;
  version_id: number | null;
  version_status: VersionStatus | null;
  embedding_status: EmbeddingStatus | null;
  summary: Record<string, number>;
  errors: ImportRowError[];
}

export interface EmbeddingStatusRead {
  version_id: number;
  qualification_id: number;
  version: string;
  status: VersionStatus;
  embedding_status: EmbeddingStatus;
  embedding_model: string | null;
  embedding_error: string | null;
  total_criteria: number;
  embedded_criteria: number;
}

export interface TradePackImportResponse {
  dry_run: boolean;
  valid: boolean;
  idempotent_replay: boolean;
  code: string | null;
  version: string | null;
  trade: string | null;
  content_sha256: string | null;
  trade_pack_id: number | null;
  qualification_id: number | null;
  qualification_version_id: number | null;
  version_status: VersionStatus | null;
  embedding_status: EmbeddingStatus | null;
  taxonomy_id: number | null;
  taxonomy_version: string | null;
  summary: Record<string, number>;
  errors: ImportRowError[];
}

export interface TradePackRead {
  id: number;
  code: string;
  version: string;
  title: string;
  trade: string;
  sector: string;
  nsqf_level: number | null;
  status: string;
  qualification_version_id: number | null;
  taxonomy_id: number | null;
  taxonomy_version: string | null;
  is_illustrative: boolean;
  source_filename: string | null;
  content_sha256: string;
  summary_json: Record<string, number>;
  imported_by: number;
  created_at: string;
}

export async function fetchAdminQualifications(): Promise<QualificationSummary[]> {
  const res = await apiClient.get<ApiEnvelope<QualificationSummary[]>>("/qualifications");
  return res.data.data ?? [];
}

export async function fetchAdminQualificationDetail(
  qualificationId: number,
): Promise<QualificationDetail> {
  const res = await apiClient.get<ApiEnvelope<QualificationDetail>>(
    `/qualifications/${qualificationId}`,
  );
  if (!res.data.data) throw new Error("Qualification not found");
  return res.data.data;
}

export async function importQualificationFile(params: {
  file: File;
  dryRun: boolean;
}): Promise<QualificationImportResponse> {
  const formData = new FormData();
  formData.append("file", params.file);
  const res = await apiClient.post<ApiEnvelope<QualificationImportResponse>>(
    `/qualifications/import?dry_run=${params.dryRun ? "true" : "false"}`,
    formData,
    { headers: { "Content-Type": "multipart/form-data" } },
  );
  if (!res.data.data) throw new Error("Empty import response");
  return res.data.data;
}

export async function activateQualificationVersion(params: {
  qualificationId: number;
  versionId: number;
}): Promise<QualificationVersionDetail> {
  const res = await apiClient.post<ApiEnvelope<QualificationVersionDetail>>(
    `/qualifications/${params.qualificationId}/versions/${params.versionId}/activate`,
  );
  if (!res.data.data) throw new Error("Empty activation response");
  return res.data.data;
}

export async function retireQualificationVersion(params: {
  qualificationId: number;
  versionId: number;
}): Promise<QualificationVersionDetail> {
  const res = await apiClient.post<ApiEnvelope<QualificationVersionDetail>>(
    `/qualifications/${params.qualificationId}/versions/${params.versionId}/retire`,
  );
  if (!res.data.data) throw new Error("Empty retire response");
  return res.data.data;
}

export async function retryVersionEmbeddings(params: {
  qualificationId: number;
  versionId: number;
}): Promise<EmbeddingStatusRead> {
  const res = await apiClient.post<ApiEnvelope<EmbeddingStatusRead>>(
    `/qualifications/${params.qualificationId}/versions/${params.versionId}/embeddings/retry`,
  );
  if (!res.data.data) throw new Error("Empty retry embeddings response");
  return res.data.data;
}

export function useAdminQualificationsQuery() {
  return useQuery({
    queryKey: ["admin", "qualifications"],
    queryFn: fetchAdminQualifications,
  });
}

export function useAdminQualificationDetailQuery(qualificationId: number) {
  return useQuery({
    queryKey: ["admin", "qualifications", qualificationId],
    queryFn: () => fetchAdminQualificationDetail(qualificationId),
    enabled: Number.isFinite(qualificationId) && qualificationId > 0,
  });
}

export function useImportQualificationMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: importQualificationFile,
    onSuccess: (_data, vars) => {
      if (!vars.dryRun) {
        void qc.invalidateQueries({ queryKey: ["admin", "qualifications"] });
      }
    },
  });
}

export function useActivateVersionMutation(qualificationId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (versionId: number) =>
      activateQualificationVersion({ qualificationId, versionId }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "qualifications"] });
      void qc.invalidateQueries({ queryKey: ["admin", "qualifications", qualificationId] });
    },
  });
}

export function useRetireVersionMutation(qualificationId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (versionId: number) =>
      retireQualificationVersion({ qualificationId, versionId }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "qualifications"] });
      void qc.invalidateQueries({ queryKey: ["admin", "qualifications", qualificationId] });
    },
  });
}

export function useRetryEmbeddingsMutation(qualificationId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (versionId: number) => retryVersionEmbeddings({ qualificationId, versionId }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "qualifications"] });
      void qc.invalidateQueries({ queryKey: ["admin", "qualifications", qualificationId] });
    },
  });
}

export async function importTradePackFile(params: {
  file: File;
  dryRun: boolean;
}): Promise<TradePackImportResponse> {
  const formData = new FormData();
  formData.append("file", params.file);
  const res = await apiClient.post<ApiEnvelope<TradePackImportResponse>>(
    `/qualifications/trade-packs/import?dry_run=${params.dryRun ? "true" : "false"}`,
    formData,
    { headers: { "Content-Type": "multipart/form-data" } },
  );
  if (!res.data.data) throw new Error("Empty trade pack import response");
  return res.data.data;
}

export async function fetchTradePacks(): Promise<TradePackRead[]> {
  const res = await apiClient.get<ApiEnvelope<TradePackRead[]>>("/qualifications/trade-packs");
  return res.data.data ?? [];
}

export function useImportTradePackMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: importTradePackFile,
    onSuccess: (_data, vars) => {
      if (!vars.dryRun) {
        void qc.invalidateQueries({ queryKey: ["admin", "qualifications"] });
        void qc.invalidateQueries({ queryKey: ["admin", "trade-packs"] });
      }
    },
  });
}

export function useTradePacksQuery() {
  return useQuery({
    queryKey: ["admin", "trade-packs"],
    queryFn: fetchTradePacks,
  });
}
