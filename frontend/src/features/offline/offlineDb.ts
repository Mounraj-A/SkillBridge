import Dexie, { Table } from "dexie";

import { EncryptedEnvelope } from "./crypto";

export type OfflineSyncState =
  | "PENDING"
  | "SYNCING"
  | "SYNCED"
  | "CONFLICT"
  | "REJECTED";

export type OfflineResultPendingOp = "RESULT_UPSERT" | "FLAGS_SET";

export interface VaultMetaRow {
  ownerUserId: number;
  saltB64: string;
  iterations: number;
  wrapIvB64: string;
  wrappedDekB64: string;
  verifierIvB64: string;
  verifierCiphertextB64: string;
  verifierHashB64: string;
  failedAttempts: number;
  updatedAt: number;
}

export interface SyncMetaRow {
  ownerUserId: number;
  lastSyncedAt: number | null;
  pendingBatches: Record<
    string,
    {
      clientBatchId: string;
      opsFingerprint: string;
    }
  >;
}

/**
 * Only non-sensitive index/sync metadata appears unencrypted on OfflinePackageRow.
 * worker_display_name, worker_trade, instructions, tasks, criteria, rubrics, and
 * existing results live strictly inside the AES-GCM `payload` ciphertext.
 */
export interface OfflinePackageRow {
  id: string; // `${ownerUserId}:${assignmentId}`
  ownerUserId: number;
  assignmentId: number;
  packageVersion: string;
  etag: string;
  downloadedAt: number;
  expiresAt: number;
  byteSize: number;
  payload: EncryptedEnvelope;
}

export interface OfflineResultRow {
  id: string; // `${ownerUserId}:${assignmentId}:${criterionId}`
  ownerUserId: number;
  assignmentId: number;
  criterionId: number;
  taskId: number;
  clientId: string;
  deviceId: string;
  baseVersion: number | null;
  localVersion: number;
  updatedAt: number;
  syncState: OfflineSyncState;
  pendingOpType?: OfflineResultPendingOp;
  lastError?: string | null;
  conflictId?: number | null;
  payload: EncryptedEnvelope;
}

export interface OfflineObservationRow {
  localId: string;
  ownerUserId: number;
  assignmentId: number;
  taskId: number;
  criterionId: number | null;
  clientId: string;
  deviceId: string;
  syncState: OfflineSyncState;
  lastError?: string | null;
  conflictId?: number | null;
  createdAt: number;
  updatedAt: number;
  payload: EncryptedEnvelope;
}

export interface OfflineFlagRow {
  id: string; // `${ownerUserId}:${assignmentId}:${criterionId}`
  ownerUserId: number;
  assignmentId: number;
  criterionId: number;
  updatedAt: number;
  payload: EncryptedEnvelope;
}

export class SkillBridgeOfflineDB extends Dexie {
  vaultMeta!: Table<VaultMetaRow, number>;
  syncMeta!: Table<SyncMetaRow, number>;
  offlinePackages!: Table<OfflinePackageRow, string>;
  offlineResults!: Table<OfflineResultRow, string>;
  offlineObservations!: Table<OfflineObservationRow, string>;
  offlineFlags!: Table<OfflineFlagRow, string>;

  constructor(name = "skillbridge_offline_db") {
    super(name);
    this.version(1).stores({
      vaultMeta: "ownerUserId",
      offlinePackages: "id, ownerUserId, assignmentId, expiresAt, etag, downloadedAt",
      offlineResults:
        "id, ownerUserId, assignmentId, criterionId, syncState, updatedAt, clientId",
      offlineObservations: "localId, ownerUserId, assignmentId, syncState, createdAt",
      offlineFlags: "id, ownerUserId, assignmentId",
    });
    this.version(2).stores({
      vaultMeta: "ownerUserId",
      syncMeta: "ownerUserId",
      offlinePackages: "id, ownerUserId, assignmentId, expiresAt, etag, downloadedAt",
      offlineResults:
        "id, ownerUserId, assignmentId, criterionId, syncState, updatedAt, clientId",
      offlineObservations: "localId, ownerUserId, assignmentId, syncState, createdAt",
      offlineFlags: "id, ownerUserId, assignmentId",
    });
  }
}

let offlineDbInstance: SkillBridgeOfflineDB | null = null;
let offlineDbName = "skillbridge_offline_db";

export function getOfflineDb(): SkillBridgeOfflineDB {
  if (!offlineDbInstance) {
    offlineDbInstance = new SkillBridgeOfflineDB(offlineDbName);
  }
  return offlineDbInstance;
}

export async function resetOfflineDbForTests(name?: string): Promise<void> {
  if (offlineDbInstance) {
    offlineDbInstance.close();
    offlineDbInstance = null;
  }
  if (name) {
    offlineDbName = name;
    offlineDbInstance = new SkillBridgeOfflineDB(name);
  } else {
    offlineDbName = "skillbridge_offline_db";
  }
}

export async function deleteOfflineDatabase(
  db: SkillBridgeOfflineDB = getOfflineDb(),
): Promise<void> {
  const dbName = db.name;
  db.close();
  if (db === offlineDbInstance) {
    offlineDbInstance = null;
  }
  await Dexie.delete(dbName);
}
