import {
  CriterionScoreDraftInput,
  ValidatableCriterion,
  validateCriterionScore,
  validateObservationText,
} from "../assessments/sharedValidation";
import { getEvidenceDb, hasIndexedDb, SkillBridgeEvidenceDB } from "../evidence/db";
import { createClientUuid, getOrCreateDeviceId } from "../evidence/device";
import { decryptJsonWithDek, encryptJsonWithDek } from "./crypto";
import {
  getOfflineDb,
  OfflineObservationRow,
  OfflineResultPendingOp,
  OfflineResultRow,
  OfflineSyncState,
  SkillBridgeOfflineDB,
} from "./offlineDb";
import { useOfflineVaultStore } from "./useOfflineVaultStore";
import { resultRecordId } from "./vaultService";

export function observationRecordId(ownerUserId: number, clientId: string): string {
  return `${ownerUserId}:${clientId}`;
}

export const OFFLINE_STATUS_EVENT = "skillbridge:offline-status-changed";

export function emitOfflineStatusChanged(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(OFFLINE_STATUS_EVENT));
  }
}

export interface OfflineScoringDeps {
  db?: SkillBridgeOfflineDB;
  evidenceDb?: SkillBridgeEvidenceDB;
  nowFn?: () => number;
}

/**
 * Decrypted & indexed offline result mirrored cleanly to the server's
 * `/assessments/{id}/results` payload structure (snake_case field names
 * + client/sync tracking) so the future sync phase needs zero translation.
 */
export interface StoredOfflineResultEntry {
  criterion_id: number;
  task_id: number;
  score: number | null;
  outcome: string | null;
  observation: string | null;
  is_borderline: boolean;
  needs_more_evidence: boolean;
  client_id: string;
  device_id: string;
  base_version: number | null;
  local_version: number;
  updated_at: number;
  sync_state: OfflineSyncState;
  pending_op_type: OfflineResultPendingOp;
  last_error: string | null;
  conflict_id: number | null;
}

export interface StoredOfflineObservationEntry {
  local_id: string;
  assignment_id: number;
  task_id: number;
  criterion_id: number | null;
  text: string;
  client_id: string;
  device_id: string;
  sync_state: OfflineSyncState;
  last_error: string | null;
  conflict_id: number | null;
  created_at: number;
  updated_at: number;
}

export interface OfflinePendingSummary {
  packagesCount: number;
  pendingResultsCount: number;
  pendingObservationsCount: number;
  pendingEvidenceCount: number;
  totalPendingCount: number;
  syncingCount: number;
  conflictCount: number;
  rejectedCount: number;
  lastDownloadedAt: number | null;
  lastSyncedAt: number | null;
  earliestExpiresAt: number | null;
  hasExpiredOrExpiringSoon: boolean;
  allSyncedClean: boolean;
}

interface RawDecryptedResultPayload {
  criterion_id?: number;
  task_id?: number;
  score: string | number | null;
  outcome: string | null;
  observation: string | null;
  isBorderline?: boolean;
  needsMoreEvidence?: boolean;
  is_borderline?: boolean;
  needs_more_evidence?: boolean;
}

interface RawDecryptedObservationPayload {
  text: string;
}

function getDb(deps?: OfflineScoringDeps): SkillBridgeOfflineDB {
  return deps?.db ?? getOfflineDb();
}

function getEvDb(deps?: OfflineScoringDeps): SkillBridgeEvidenceDB {
  return deps?.evidenceDb ?? getEvidenceDb();
}

function getNow(deps?: OfflineScoringDeps): number {
  return deps?.nowFn ? deps.nowFn() : Date.now();
}

function requireUnlockedDek(userId: number): CryptoKey {
  const st = useOfflineVaultStore.getState();
  if (st.activeUserId !== userId || st.status !== "UNLOCKED" || !st.dek) {
    throw new Error("Offline vault is locked. Unlock with your passphrase first.");
  }
  return st.dek;
}

/**
 * Returns ONLY numeric `ownerUserId` keys present in `vaultMeta`.
 * Holds zero PII and zero auth tokens; used on `/offline` reload recovery.
 */
export async function listConfiguredVaultUserIds(
  deps?: OfflineScoringDeps,
): Promise<number[]> {
  if (!hasIndexedDb()) return [];
  const db = getDb(deps);
  const rows = await db.vaultMeta.toArray();
  return rows.map((r) => r.ownerUserId).sort((a, b) => a - b);
}

function toStoredResultEntry(
  row: OfflineResultRow,
  decrypted: RawDecryptedResultPayload,
): StoredOfflineResultEntry {
  const numericScore =
    decrypted.score === null || decrypted.score === undefined || decrypted.score === ""
      ? null
      : Number(decrypted.score);
  return {
    criterion_id: decrypted.criterion_id ?? row.criterionId,
    task_id: decrypted.task_id ?? row.taskId,
    score: Number.isFinite(numericScore as number) ? numericScore : null,
    outcome: decrypted.outcome ?? null,
    observation: decrypted.observation ?? null,
    is_borderline: Boolean(decrypted.is_borderline ?? decrypted.isBorderline),
    needs_more_evidence: Boolean(decrypted.needs_more_evidence ?? decrypted.needsMoreEvidence),
    client_id: row.clientId,
    device_id: row.deviceId,
    base_version: row.baseVersion,
    local_version: row.localVersion,
    updated_at: row.updatedAt,
    sync_state: row.syncState,
    pending_op_type: row.pendingOpType ?? "RESULT_UPSERT",
    last_error: row.lastError ?? null,
    conflict_id: row.conflictId ?? null,
  };
}

export async function loadOfflineResultsForAssignment(
  userId: number,
  assignmentId: number,
  deps?: OfflineScoringDeps,
): Promise<Record<number, StoredOfflineResultEntry>> {
  if (!hasIndexedDb()) return {};
  const dek = requireUnlockedDek(userId);
  const db = getDb(deps);
  const rows = await db.offlineResults
    .where("ownerUserId")
    .equals(userId)
    .and((r) => r.assignmentId === assignmentId)
    .toArray();

  const out: Record<number, StoredOfflineResultEntry> = {};
  for (const row of rows) {
    const dec = await decryptJsonWithDek<RawDecryptedResultPayload>(
      dek,
      "offlineResults",
      row.id,
      row.payload,
    );
    out[row.criterionId] = toStoredResultEntry(row, dec);
  }
  return out;
}

export async function saveOfflineCriterionResult(
  params: {
    userId: number;
    assignmentId: number;
    taskId: number;
    criterion: ValidatableCriterion;
    draft: CriterionScoreDraftInput;
    isBorderline: boolean;
    needsMoreEvidence: boolean;
  },
  deps?: OfflineScoringDeps,
): Promise<
  | { ok: true; entry: StoredOfflineResultEntry }
  | { ok: false; error: string; incomplete: boolean }
> {
  const validation = validateCriterionScore(params.criterion, params.draft);
  if (!validation.valid) {
    return {
      ok: false,
      error: validation.error,
      incomplete: validation.incomplete,
    };
  }

  const dek = requireUnlockedDek(params.userId);
  const db = getDb(deps);
  const now = getNow(deps);
  const id = resultRecordId(params.userId, params.assignmentId, params.criterion.id);
  const existing = await db.offlineResults.get(id);

  let existingDec: RawDecryptedResultPayload | null = null;
  if (existing) {
    try {
      existingDec = await decryptJsonWithDek<RawDecryptedResultPayload>(
        dek,
        "offlineResults",
        existing.id,
        existing.payload,
      );
    } catch {
      existingDec = null;
    }
  }

  const prevNumeric =
    existingDec?.score === null ||
    existingDec?.score === undefined ||
    existingDec?.score === ""
      ? null
      : Number(existingDec.score);
  const valueUnchanged =
    existingDec !== null &&
    prevNumeric === validation.score &&
    (existingDec.outcome ?? null) === validation.outcome &&
    (existingDec.observation ?? null) === validation.observation;

  const isFlagOnlyFromSynced = existing?.syncState === "SYNCED" && valueUnchanged;
  const staysFlagOnlyPending =
    existing?.syncState === "PENDING" &&
    existing.pendingOpType === "FLAGS_SET" &&
    valueUnchanged;
  const pendingOpType: OfflineResultPendingOp =
    isFlagOnlyFromSynced || staysFlagOnlyPending ? "FLAGS_SET" : "RESULT_UPSERT";

  // Reuse clientId ONLY while still local PENDING; rotate whenever leaving SYNCED/SYNCING/CONFLICT/REJECTED.
  const clientId =
    existing && existing.syncState === "PENDING" ? existing.clientId : createClientUuid();
  const deviceId = getOrCreateDeviceId();
  const baseVersion = existing?.baseVersion ?? null;
  const localVersion = (existing?.localVersion ?? 0) + 1;

  const payloadData: RawDecryptedResultPayload = {
    criterion_id: params.criterion.id,
    task_id: params.taskId,
    score: validation.score,
    outcome: validation.outcome,
    observation: validation.observation,
    is_borderline: params.isBorderline,
    needs_more_evidence: params.needsMoreEvidence,
    isBorderline: params.isBorderline,
    needsMoreEvidence: params.needsMoreEvidence,
  };

  // WebCrypto encryption MUST execute outside the Dexie transaction.
  const encryptedPayload = await encryptJsonWithDek(dek, "offlineResults", id, payloadData);

  const nextRow: OfflineResultRow = {
    id,
    ownerUserId: params.userId,
    assignmentId: params.assignmentId,
    criterionId: params.criterion.id,
    taskId: params.taskId,
    clientId,
    deviceId,
    baseVersion,
    localVersion,
    updatedAt: now,
    syncState: "PENDING",
    pendingOpType,
    lastError: null,
    conflictId: null,
    payload: encryptedPayload,
  };

  await db.transaction("rw", db.offlineResults, async () => {
    await db.offlineResults.put(nextRow);
  });

  emitOfflineStatusChanged();
  return {
    ok: true,
    entry: toStoredResultEntry(nextRow, payloadData),
  };
}

export async function loadOfflineObservationsForAssignment(
  userId: number,
  assignmentId: number,
  deps?: OfflineScoringDeps,
): Promise<StoredOfflineObservationEntry[]> {
  if (!hasIndexedDb()) return [];
  const dek = requireUnlockedDek(userId);
  const db = getDb(deps);
  const rows = await db.offlineObservations
    .where("ownerUserId")
    .equals(userId)
    .and((r) => r.assignmentId === assignmentId)
    .toArray();

  const entries: StoredOfflineObservationEntry[] = [];
  for (const row of rows) {
    const dec = await decryptJsonWithDek<RawDecryptedObservationPayload>(
      dek,
      "offlineObservations",
      row.localId,
      row.payload,
    );
    entries.push({
      local_id: row.localId,
      assignment_id: row.assignmentId,
      task_id: row.taskId,
      criterion_id: row.criterionId,
      text: dec.text,
      client_id: row.clientId,
      device_id: row.deviceId,
      sync_state: row.syncState,
      last_error: row.lastError ?? null,
      conflict_id: row.conflictId ?? null,
      created_at: row.createdAt,
      updated_at: row.updatedAt,
    });
  }
  return entries.sort((a, b) => b.created_at - a.created_at);
}

export async function saveOfflineObservation(
  params: {
    userId: number;
    assignmentId: number;
    taskId: number;
    criterionId?: number | null;
    text: string;
  },
  deps?: OfflineScoringDeps,
): Promise<
  | { ok: true; entry: StoredOfflineObservationEntry }
  | { ok: false; error: string }
> {
  const check = validateObservationText(params.text, { required: true });
  if (!check.valid || !check.cleaned) {
    return {
      ok: false,
      error: check.valid ? "Observation text must not be blank." : check.error,
    };
  }

  const dek = requireUnlockedDek(params.userId);
  const db = getDb(deps);
  const now = getNow(deps);
  const clientId = createClientUuid();
  const deviceId = getOrCreateDeviceId();
  const localId = observationRecordId(params.userId, clientId);

  const encryptedPayload = await encryptJsonWithDek(dek, "offlineObservations", localId, {
    text: check.cleaned,
  });

  const nextRow: OfflineObservationRow = {
    localId,
    ownerUserId: params.userId,
    assignmentId: params.assignmentId,
    taskId: params.taskId,
    criterionId: params.criterionId ?? null,
    clientId,
    deviceId,
    syncState: "PENDING",
    lastError: null,
    conflictId: null,
    createdAt: now,
    updatedAt: now,
    payload: encryptedPayload,
  };

  await db.transaction("rw", db.offlineObservations, async () => {
    await db.offlineObservations.put(nextRow);
  });

  emitOfflineStatusChanged();
  return {
    ok: true,
    entry: {
      local_id: localId,
      assignment_id: params.assignmentId,
      task_id: params.taskId,
      criterion_id: params.criterionId ?? null,
      text: check.cleaned,
      client_id: clientId,
      device_id: deviceId,
      sync_state: "PENDING",
      last_error: null,
      conflict_id: null,
      created_at: now,
      updated_at: now,
    },
  };
}

/**
 * Reads only non-sensitive unencrypted Dexie index fields (`syncState`,
 * `downloadedAt`, `expiresAt`, queue status). Safe when the vault is locked.
 */
export async function getOfflinePendingSummary(
  userId?: number | null,
  deps?: OfflineScoringDeps,
): Promise<OfflinePendingSummary> {
  const empty: OfflinePendingSummary = {
    packagesCount: 0,
    pendingResultsCount: 0,
    pendingObservationsCount: 0,
    pendingEvidenceCount: 0,
    totalPendingCount: 0,
    syncingCount: 0,
    conflictCount: 0,
    rejectedCount: 0,
    lastDownloadedAt: null,
    lastSyncedAt: null,
    earliestExpiresAt: null,
    hasExpiredOrExpiringSoon: false,
    allSyncedClean: false,
  };
  if (!hasIndexedDb()) return empty;

  const db = getDb(deps);
  const evDb = getEvDb(deps);
  const now = getNow(deps);

  const targetUserIds =
    typeof userId === "number" && userId > 0
      ? [userId]
      : (await db.vaultMeta.toArray()).map((m) => m.ownerUserId);

  if (targetUserIds.length === 0) return empty;

  const pkgs = await db.offlinePackages.where("ownerUserId").anyOf(targetUserIds).toArray();
  const resultRows = await db.offlineResults.where("ownerUserId").anyOf(targetUserIds).toArray();
  const obsRows = await db.offlineObservations.where("ownerUserId").anyOf(targetUserIds).toArray();
  const syncMetaRows = await db.syncMeta.where("ownerUserId").anyOf(targetUserIds).toArray();

  let pendingResultsCount = 0;
  let pendingObservationsCount = 0;
  let syncingCount = 0;
  let conflictCount = 0;
  let rejectedCount = 0;

  for (const r of resultRows) {
    if (r.syncState === "PENDING") pendingResultsCount += 1;
    else if (r.syncState === "SYNCING") syncingCount += 1;
    else if (r.syncState === "CONFLICT") conflictCount += 1;
    else if (r.syncState === "REJECTED") rejectedCount += 1;
  }
  for (const o of obsRows) {
    if (o.syncState === "PENDING") pendingObservationsCount += 1;
    else if (o.syncState === "SYNCING") syncingCount += 1;
    else if (o.syncState === "CONFLICT") conflictCount += 1;
    else if (o.syncState === "REJECTED") rejectedCount += 1;
  }

  let pendingEvidenceCount = 0;
  try {
    pendingEvidenceCount = await evDb.queue
      .where("ownerUserId")
      .anyOf(targetUserIds)
      .and((q) => q.status !== "PENDING_VERIFICATION" && q.status !== "CANCELLED")
      .count();
  } catch {
    pendingEvidenceCount = 0;
  }

  let lastDownloadedAt: number | null = null;
  let earliestExpiresAt: number | null = null;
  for (const pkg of pkgs) {
    if (lastDownloadedAt === null || pkg.downloadedAt > lastDownloadedAt) {
      lastDownloadedAt = pkg.downloadedAt;
    }
    if (earliestExpiresAt === null || pkg.expiresAt < earliestExpiresAt) {
      earliestExpiresAt = pkg.expiresAt;
    }
  }

  let lastSyncedAt: number | null = null;
  for (const sm of syncMetaRows) {
    if (sm.lastSyncedAt !== null && (lastSyncedAt === null || sm.lastSyncedAt > lastSyncedAt)) {
      lastSyncedAt = sm.lastSyncedAt;
    }
  }

  const expThresholdMs = 24 * 60 * 60 * 1000;
  const hasExpiredOrExpiringSoon =
    earliestExpiresAt !== null && earliestExpiresAt - now <= expThresholdMs;
  const totalPendingCount =
    pendingResultsCount + pendingObservationsCount + pendingEvidenceCount;
  const allSyncedClean =
    pkgs.length > 0 &&
    lastSyncedAt !== null &&
    totalPendingCount === 0 &&
    syncingCount === 0 &&
    conflictCount === 0 &&
    rejectedCount === 0;

  return {
    packagesCount: pkgs.length,
    pendingResultsCount,
    pendingObservationsCount,
    pendingEvidenceCount,
    totalPendingCount,
    syncingCount,
    conflictCount,
    rejectedCount,
    lastDownloadedAt,
    lastSyncedAt,
    earliestExpiresAt,
    hasExpiredOrExpiringSoon,
    allSyncedClean,
  };
}
