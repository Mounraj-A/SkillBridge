import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";
import { OfflinePackageObservation, OfflinePackageResult } from "./api";

export type SyncOpType = "RESULT_UPSERT" | "OBSERVATION_APPEND" | "FLAGS_SET";
export type SyncOpOutcome = "APPLIED" | "DUPLICATE" | "CONFLICT" | "REJECTED";
export type SyncBatchStatus = "RECEIVED" | "APPLIED" | "PARTIAL" | "REJECTED";
export type SyncConflictResolution =
  | "KEEP_SERVER"
  | "APPLY_LOCAL_AS_NEW"
  | "CORRECTION_REQUESTED"
  | "DISCARDED";

export interface SyncOperationIn {
  client_id: string;
  op_type: SyncOpType;
  criterion_id?: number | null;
  task_id?: number | null;
  base_version?: number | null;
  score?: string | number | null;
  outcome?: string | null;
  observation?: string | null;
  is_borderline?: boolean;
  needs_more_evidence?: boolean;
  client_timestamp?: string | null;
}

export interface SyncPushRequest {
  client_batch_id: string;
  assignment_id: number;
  device_id: string;
  operations: SyncOperationIn[];
}

export interface SyncOperationResultRead {
  client_id: string;
  op_type: SyncOpType;
  outcome: SyncOpOutcome;
  reason_code: string | null;
  message: string | null;
  server_version_after: number | null;
  conflict_id: number | null;
}

export interface SyncPushResponse {
  batch_id: number;
  client_batch_id: string;
  assignment_id: number;
  status: SyncBatchStatus;
  counts: {
    applied: number;
    conflicts: number;
    rejected: number;
    duplicates: number;
  };
  results: SyncOperationResultRead[];
}

export interface SyncPullResponse {
  assignment_id: number;
  status: string;
  assignment_version: number;
  etag: string;
  results: OfflinePackageResult[];
  observations: OfflinePackageObservation[];
}

export interface SyncConflictAssessorRead {
  id: number;
  assignment_id: number;
  criterion_id: number | null;
  task_id: number | null;
  criterion_code: string | null;
  criterion_description: string | null;
  assignment_status: string;
  op_type: SyncOpType;
  client_id: string;
  reason_code: string;
  server_snapshot: Record<string, unknown>;
  client_snapshot: Record<string, unknown>;
  status: "OPEN" | "RESOLVED";
  resolution: SyncConflictResolution | null;
  resolved_by: number | null;
  resolved_at: string | null;
  resolution_note: string | null;
  correction_allowed: boolean;
  correction_blocked_reason: string | null;
  created_at: string;
}

export interface SyncConflictResolveResponse {
  conflict: SyncConflictAssessorRead;
  server_version_after: number | null;
  correction_id: number | null;
  replayed: boolean;
}

export async function pushSyncBatch(payload: SyncPushRequest): Promise<SyncPushResponse> {
  const res = await apiClient.post<ApiEnvelope<SyncPushResponse>>("/sync/push", payload);
  if (!res.data?.data) {
    throw new Error("Missing sync push response payload.");
  }
  return res.data.data;
}

export async function pullSyncAssignment(
  assignmentId: number,
  ifNoneMatch?: string | null,
): Promise<
  | { notModified: true; etag: string }
  | { notModified: false; data: SyncPullResponse }
> {
  const res = await apiClient.get<ApiEnvelope<SyncPullResponse>>(
    `/sync/pull/${assignmentId}`,
    {
      headers: ifNoneMatch ? { "If-None-Match": ifNoneMatch } : undefined,
      validateStatus: (status) => status === 200 || status === 304,
    },
  );
  if (res.status === 304) {
    return {
      notModified: true,
      etag: (res.headers["etag"] as string | undefined) ?? ifNoneMatch ?? "",
    };
  }
  if (!res.data?.data) {
    throw new Error("Missing sync pull response payload.");
  }
  return { notModified: false, data: res.data.data };
}

export async function listSyncConflicts(params?: {
  assignmentId?: number;
  status?: "OPEN" | "RESOLVED";
}): Promise<SyncConflictAssessorRead[]> {
  const res = await apiClient.get<ApiEnvelope<SyncConflictAssessorRead[]>>(
    "/sync/conflicts",
    {
      params: {
        ...(params?.assignmentId ? { assignment_id: params.assignmentId } : {}),
        ...(params?.status ? { status: params.status } : {}),
      },
    },
  );
  if (!res.data?.data) {
    throw new Error("Missing sync conflicts response payload.");
  }
  return res.data.data;
}

export async function resolveSyncConflict(
  conflictId: number,
  payload: { resolution: SyncConflictResolution; note?: string | null },
): Promise<SyncConflictResolveResponse> {
  const res = await apiClient.post<ApiEnvelope<SyncConflictResolveResponse>>(
    `/sync/conflicts/${conflictId}/resolve`,
    payload,
  );
  if (!res.data?.data) {
    throw new Error("Missing sync conflict resolution response payload.");
  }
  return res.data.data;
}
