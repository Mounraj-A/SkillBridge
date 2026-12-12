export type EvidenceType = "VIDEO" | "PHOTO" | "AUDIO" | "DOC";

export type VideoQualityPreset = "LOW_BANDWIDTH" | "STANDARD";

export type QueueStatus =
  | "QUEUED"
  | "HASHING"
  | "UPLOADING"
  | "PROCESSING"
  | "PENDING_VERIFICATION"
  | "UPLOAD_FAILED"
  | "PROCESSING_FAILED"
  | "BLOCKED"
  | "CANCELLED";

export interface GeoCoordinates {
  lat: number;
  lng: number;
  accuracy_m?: number | null;
}

export interface EvidenceRead {
  id: number;
  assignment_id: number;
  worker_id: number;
  task_id: number;
  criterion_id: number;
  type: EvidenceType;
  original_filename: string;
  sha256: string;
  size_bytes: number;
  duration_sec: number | null;
  mime: string;
  captured_at: string;
  captured_by: number;
  device_id: string;
  geo: GeoCoordinates | null;
  status: string;
  version: number;
  supersedes_id: number | null;
  failure_reason: string | null;
  probe: Record<string, unknown> | null;
  quality_flags: string[] | null;
  processing_log: Array<Record<string, unknown>> | null;
  processing_attempts: number;
  processing_error: string | null;
  processed_at: string | null;
  scan_status: string | null;
  has_playback: boolean;
  thumbnail_count: number;
  is_superseded: boolean;
  created_at: string;
}

export interface CriterionEvidenceCompleteness {
  criterion_id: number;
  criterion_code: string;
  criterion_description: string;
  nos_code: string;
  mandatory: boolean;
  evidence_count: number;
  verified_count?: number;
  uploading_count: number;
  has_evidence: boolean;
  has_verified_evidence?: boolean;
  status_counts: Record<string, number>;
}

export interface EvidenceCompletenessResponse {
  assignment_id: number;
  qualification_version_id: number;
  media_consent_granted: boolean;
  gps_consent_granted: boolean;
  criteria_with_evidence: number;
  criteria_with_verified_evidence?: number;
  total_criteria: number;
  completeness_ratio: number;
  verified_completeness_ratio?: number;
  criteria: CriterionEvidenceCompleteness[];
}

export interface UploadSessionRead {
  session_id: string;
  evidence_id: number;
  status: string;
  chunk_size: number;
  total_parts: number;
  received_parts: number[];
  missing_parts: number[];
  expires_at: string;
}

export interface UploadInitResponse {
  session: UploadSessionRead;
  evidence: EvidenceRead;
  geo_ignored_no_gps_consent: boolean;
  warnings: string[];
}

export interface PartUploadResponse {
  session_id: string;
  part_number: number;
  size_bytes: number;
  sha256: string;
  received_parts: number[];
  missing_parts: number[];
}

export interface UploadCompleteResponse {
  session: UploadSessionRead;
  evidence: EvidenceRead;
}

export interface EvidenceStreamUrlResponse {
  evidence_id: number;
  url: string;
  expires_in_seconds: number;
  mime: string;
  disposition: string;
}

export interface SSETicketResponse {
  ticket: string;
  expires_in_seconds: number;
}

export interface EvidenceStatusEventPayload {
  evidence_id: number;
  assignment_id: number;
  status: string;
  reason_code: string | null;
}

export type VerificationDecision = "VERIFIED" | "REJECTED" | "ADDITIONAL_EVIDENCE_REQUIRED";

export interface EvidenceVerificationRead {
  id: number;
  evidence_id: number;
  verifier_id: number;
  verifier_name: string | null;
  decision: VerificationDecision | string;
  comment: string | null;
  decided_after_submission: boolean;
  created_at: string;
}

export interface EvidenceVerifyResponse {
  evidence: EvidenceRead;
  verification: EvidenceVerificationRead;
  replayed: boolean;
}

export interface EvidenceSegmentRead {
  id: number;
  evidence_id: number;
  criterion_id: number;
  criterion_code: string | null;
  criterion_description: string | null;
  is_primary_criterion: boolean;
  start_sec: number;
  end_sec: number;
  label: string | null;
  range_unverified: boolean;
  created_by: number;
  created_by_name: string | null;
  created_at: string;
  deleted_at: string | null;
  deleted_by: number | null;
}

export interface EvidenceCommentRead {
  id: number;
  evidence_id: number;
  author_id: number;
  author_name: string | null;
  at_sec: number | null;
  body: string;
  created_at: string;
}

export interface EvidenceIntegrityFlagRead {
  id: number;
  evidence_id: number;
  assignment_id: number;
  flag_type: string;
  severity: "ADVISORY";
  headline: string;
  explanation: string;
  innocent_causes_note: string;
  thresholds_json: Record<string, unknown>;
  details_json: Record<string, unknown>;
  created_at: string;
}

export interface AdminIntegrityFlagAggregateItem {
  flag_type: string;
  label: string;
  count: number | null;
  suppressed: boolean;
  suppression_reason: string | null;
  suppression_display: string | null;
}

export interface AdminIntegrityFlagsAnalyticsResponse {
  small_cell_threshold: number;
  innocent_causes_note: string;
  total_flags: number | null;
  total_suppressed: boolean;
  items: AdminIntegrityFlagAggregateItem[];
}

export interface EvidenceHistoryResponse {
  evidence: EvidenceRead;
  possible_duplicate: boolean;
  verifications: EvidenceVerificationRead[];
  segments: EvidenceSegmentRead[];
  comments: EvidenceCommentRead[];
  integrity_flags?: EvidenceIntegrityFlagRead[];
}

export interface EvidenceAccessLogRead {
  id: number;
  evidence_id: number;
  actor_id: number;
  action: string;
  ip: string | null;
  device: string | null;
  accessed_at: string;
}

export interface AdminEvidenceListItem {
  evidence: EvidenceRead;
  worker_name: string;
  assessor_id: number | null;
  assessor_name: string | null;
  assignment_status: string;
  qualification_code: string;
  criterion_code: string;
  possible_duplicate: boolean;
  latest_verification: EvidenceVerificationRead | null;
}

export interface AdminEvidenceListResponse {
  items: AdminEvidenceListItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface AdminRejectedMissingItem {
  assignment_id: number;
  assignment_status: string;
  worker_id: number;
  worker_name: string;
  assessor_name: string | null;
  qualification_code: string;
  criterion_id: number;
  criterion_code: string;
  criterion_description: string;
  mandatory: boolean;
  safety_critical: boolean;
  missing_usable_evidence: boolean;
  rejected_count: number;
  additional_evidence_required_count: number;
  latest_rejection_comment: string | null;
}

export interface AdminRejectedMissingResponse {
  items: AdminRejectedMissingItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface EvidenceRetentionSettingRead {
  id: number;
  evidence_type: EvidenceType;
  retention_days: number;
  notes: string | null;
  updated_by: number | null;
  updated_at: string;
}

export interface LocalEvidenceQueueItem {
  localId: string;
  ownerUserId: number;
  assignmentId: number;
  taskId: number | null;
  criterionId: number;
  criterionCode: string;
  taskTitle: string;
  type: EvidenceType;
  filename: string;
  mime: string;
  sizeBytes: number;
  durationSec: number | null;
  deviceId: string;
  capturedAt: string;
  geo: GeoCoordinates | null;
  replaceEvidenceId: number | null;
  blob: Blob | null;
  encryptedAtRest?: boolean;
  encryptedChunkSize?: number | null;
  encryptedTotalChunks?: number | null;
  sha256: string | null;
  hashProgress: number;
  sessionId: string | null;
  evidenceId: number | null;
  serverChunkSize: number | null;
  totalParts: number | null;
  partsDone: number[];
  status: QueueStatus;
  serverStatus: string | null;
  paused: boolean;
  attemptCount: number;
  nextRetryAt: number | null;
  lastError: string | null;
  failureReason: string | null;
  createdAt: number;
  updatedAt: number;
}
