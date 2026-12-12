import { AxiosError } from "axios";

import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";
import {
  AdminEvidenceListResponse,
  AdminRejectedMissingResponse,
  EvidenceAccessLogRead,
  EvidenceCommentRead,
  EvidenceCompletenessResponse,
  EvidenceHistoryResponse,
  EvidenceRead,
  EvidenceRetentionSettingRead,
  EvidenceSegmentRead,
  EvidenceStreamUrlResponse,
  EvidenceType,
  EvidenceVerifyResponse,
  GeoCoordinates,
  PartUploadResponse,
  SSETicketResponse,
  UploadCompleteResponse,
  UploadInitResponse,
  UploadSessionRead,
  VerificationDecision,
} from "./types";

export const API_BASE_URL: string =
  import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000/api/v1";

function unwrapEnvelope<T>(envelope: ApiEnvelope<T>): T {
  if (!envelope.success || envelope.data === null || envelope.data === undefined) {
    throw new Error(envelope.error?.message ?? "Unexpected empty API response");
  }
  return envelope.data;
}

export interface InitUploadPayload {
  assignment_id: number;
  criterion_id: number;
  task_id?: number | null;
  type: EvidenceType;
  filename: string;
  mime: string;
  size_bytes: number;
  sha256: string;
  chunk_size: number;
  total_parts: number;
  device_id: string;
  captured_at: string;
  duration_sec?: number | null;
  geo?: GeoCoordinates | null;
}

export interface ReplaceUploadPayload {
  type?: EvidenceType | null;
  filename: string;
  mime: string;
  size_bytes: number;
  sha256: string;
  chunk_size: number;
  total_parts: number;
  device_id: string;
  captured_at: string;
  duration_sec?: number | null;
  geo?: GeoCoordinates | null;
}

export async function getAssignmentEvidenceCompleteness(
  assignmentId: number,
  signal?: AbortSignal,
): Promise<EvidenceCompletenessResponse> {
  const resp = await apiClient.get<ApiEnvelope<EvidenceCompletenessResponse>>(
    `/assessments/${assignmentId}/evidence-completeness`,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function listAssignmentEvidence(
  assignmentId: number,
  params?: { criterionId?: number; limit?: number; offset?: number; signal?: AbortSignal },
): Promise<EvidenceRead[]> {
  const resp = await apiClient.get<ApiEnvelope<EvidenceRead[]>>(
    `/assessments/${assignmentId}/evidence`,
    {
      params: {
        ...(params?.criterionId ? { criterion_id: params.criterionId } : {}),
        limit: params?.limit ?? 100,
        offset: params?.offset ?? 0,
      },
      signal: params?.signal,
    },
  );
  return unwrapEnvelope(resp.data);
}

export async function getEvidenceItem(
  evidenceId: number,
  signal?: AbortSignal,
): Promise<EvidenceRead> {
  const resp = await apiClient.get<ApiEnvelope<EvidenceRead>>(`/evidence/${evidenceId}`, {
    signal,
  });
  return unwrapEnvelope(resp.data);
}

export async function initEvidenceUpload(
  payload: InitUploadPayload,
  signal?: AbortSignal,
): Promise<UploadInitResponse> {
  const resp = await apiClient.post<ApiEnvelope<UploadInitResponse>>(
    "/evidence/uploads",
    payload,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function replaceEvidenceUpload(
  evidenceId: number,
  payload: ReplaceUploadPayload,
  signal?: AbortSignal,
): Promise<UploadInitResponse> {
  const resp = await apiClient.post<ApiEnvelope<UploadInitResponse>>(
    `/evidence/${evidenceId}/replace`,
    payload,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function getUploadSessionStatus(
  sessionId: string,
  signal?: AbortSignal,
): Promise<UploadSessionRead> {
  const resp = await apiClient.get<ApiEnvelope<UploadSessionRead>>(
    `/evidence/uploads/${sessionId}`,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function uploadEvidencePart(params: {
  sessionId: string;
  partNumber: number;
  blobSlice: Blob;
  partSha256?: string;
  signal?: AbortSignal;
}): Promise<PartUploadResponse> {
  const headers: Record<string, string> = {
    "Content-Type": "application/octet-stream",
  };
  if (params.partSha256) {
    headers["X-Part-SHA256"] = params.partSha256;
  }
  const resp = await apiClient.put<ApiEnvelope<PartUploadResponse>>(
    `/evidence/uploads/${params.sessionId}/parts/${params.partNumber}`,
    params.blobSlice,
    { headers, signal: params.signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function completeEvidenceUpload(
  sessionId: string,
  signal?: AbortSignal,
): Promise<UploadCompleteResponse> {
  const resp = await apiClient.post<ApiEnvelope<UploadCompleteResponse>>(
    `/evidence/uploads/${sessionId}/complete`,
    undefined,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function getEvidenceStreamUrl(
  evidenceId: number,
  variant: "playback" | "original" | "thumbnail" = "playback",
  index = 0,
  signal?: AbortSignal,
): Promise<EvidenceStreamUrlResponse> {
  const resp = await apiClient.get<ApiEnvelope<EvidenceStreamUrlResponse>>(
    `/evidence/${evidenceId}/stream-url`,
    { params: { variant, index }, signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function issueEvidenceSseTicket(signal?: AbortSignal): Promise<SSETicketResponse> {
  const resp = await apiClient.post<ApiEnvelope<SSETicketResponse>>(
    "/evidence/events/ticket",
    undefined,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function verifyEvidenceItem(
  evidenceId: number,
  payload: { decision: VerificationDecision; comment?: string | null },
  signal?: AbortSignal,
): Promise<EvidenceVerifyResponse> {
  const resp = await apiClient.post<ApiEnvelope<EvidenceVerifyResponse>>(
    `/evidence/${evidenceId}/verify`,
    payload,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function listEvidenceSegments(
  evidenceId: number,
  signal?: AbortSignal,
): Promise<EvidenceSegmentRead[]> {
  const resp = await apiClient.get<ApiEnvelope<EvidenceSegmentRead[]>>(
    `/evidence/${evidenceId}/segments`,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function createEvidenceSegment(
  evidenceId: number,
  payload: { criterion_id: number; start_sec: number; end_sec: number; label?: string | null },
  signal?: AbortSignal,
): Promise<EvidenceSegmentRead> {
  const resp = await apiClient.post<ApiEnvelope<EvidenceSegmentRead>>(
    `/evidence/${evidenceId}/segments`,
    payload,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function deleteEvidenceSegment(
  evidenceId: number,
  segmentId: number,
  signal?: AbortSignal,
): Promise<{ deleted: boolean; segment_id: number }> {
  const resp = await apiClient.delete<ApiEnvelope<{ deleted: boolean; segment_id: number }>>(
    `/evidence/${evidenceId}/segments/${segmentId}`,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function listEvidenceComments(
  evidenceId: number,
  signal?: AbortSignal,
): Promise<EvidenceCommentRead[]> {
  const resp = await apiClient.get<ApiEnvelope<EvidenceCommentRead[]>>(
    `/evidence/${evidenceId}/comments`,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function createEvidenceComment(
  evidenceId: number,
  payload: { at_sec?: number | null; body: string },
  signal?: AbortSignal,
): Promise<EvidenceCommentRead> {
  const resp = await apiClient.post<ApiEnvelope<EvidenceCommentRead>>(
    `/evidence/${evidenceId}/comments`,
    payload,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function getEvidenceHistory(
  evidenceId: number,
  signal?: AbortSignal,
): Promise<EvidenceHistoryResponse> {
  const resp = await apiClient.get<ApiEnvelope<EvidenceHistoryResponse>>(
    `/evidence/${evidenceId}/history`,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function getEvidenceAccessLog(
  evidenceId: number,
  signal?: AbortSignal,
): Promise<EvidenceAccessLogRead[]> {
  const resp = await apiClient.get<ApiEnvelope<EvidenceAccessLogRead[]>>(
    `/evidence/${evidenceId}/access-log`,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function listAdminEvidence(
  params?: {
    status?: string;
    type?: EvidenceType | "";
    assignment_id?: number;
    possible_duplicate?: boolean;
    limit?: number;
    offset?: number;
    signal?: AbortSignal;
  },
): Promise<AdminEvidenceListResponse> {
  const resp = await apiClient.get<ApiEnvelope<AdminEvidenceListResponse>>("/admin/evidence", {
    params: {
      ...(params?.status ? { status: params.status } : {}),
      ...(params?.type ? { type: params.type } : {}),
      ...(params?.assignment_id ? { assignment_id: params.assignment_id } : {}),
      ...(typeof params?.possible_duplicate === "boolean"
        ? { possible_duplicate: params.possible_duplicate }
        : {}),
      limit: params?.limit ?? 25,
      offset: params?.offset ?? 0,
    },
    signal: params?.signal,
  });
  return unwrapEnvelope(resp.data);
}

export async function listAdminRejectedMissing(
  params?: {
    assignment_status?: string;
    limit?: number;
    offset?: number;
    signal?: AbortSignal;
  },
): Promise<AdminRejectedMissingResponse> {
  const resp = await apiClient.get<ApiEnvelope<AdminRejectedMissingResponse>>(
    "/admin/evidence/rejected-missing",
    {
      params: {
        ...(params?.assignment_status ? { assignment_status: params.assignment_status } : {}),
        limit: params?.limit ?? 25,
        offset: params?.offset ?? 0,
      },
      signal: params?.signal,
    },
  );
  return unwrapEnvelope(resp.data);
}

export async function getAdminRetentionSettings(
  signal?: AbortSignal,
): Promise<EvidenceRetentionSettingRead[]> {
  const resp = await apiClient.get<ApiEnvelope<EvidenceRetentionSettingRead[]>>(
    "/admin/evidence/retention",
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export async function updateAdminRetentionSettings(
  payload: {
    items: Array<{ evidence_type: EvidenceType; retention_days: number; notes?: string | null }>;
    reason: string;
  },
  signal?: AbortSignal,
): Promise<EvidenceRetentionSettingRead[]> {
  const resp = await apiClient.put<ApiEnvelope<EvidenceRetentionSettingRead[]>>(
    "/admin/evidence/retention",
    payload,
    { signal },
  );
  return unwrapEnvelope(resp.data);
}

export function extractAxiosErrorInfo(err: unknown): {
  status: number | null;
  code: string | null;
  message: string;
  retryAfterMs: number | null;
  isCanceled: boolean;
} {
  if (
    err instanceof DOMException && err.name === "AbortError"
  ) {
    return { status: null, code: "ABORTED", message: err.message, retryAfterMs: null, isCanceled: true };
  }
  if (err instanceof AxiosError) {
    if (err.code === "ERR_CANCELED") {
      return { status: null, code: "ABORTED", message: "Cancelled", retryAfterMs: null, isCanceled: true };
    }
    const status = err.response?.status ?? null;
    const body = err.response?.data as ApiEnvelope<unknown> | undefined;
    const code = body?.error?.code ?? null;
    const message = body?.error?.message ?? err.message ?? "Request failed";
    let retryAfterMs: number | null = null;
    const rawRetry = err.response?.headers?.["retry-after"];
    if (typeof rawRetry === "string" && /^\d+$/.test(rawRetry.trim())) {
      retryAfterMs = Number(rawRetry.trim()) * 1000;
    }
    return { status, code, message, retryAfterMs, isCanceled: false };
  }
  return {
    status: null,
    code: null,
    message: err instanceof Error ? err.message : "Unknown error",
    retryAfterMs: null,
    isCanceled: false,
  };
}
