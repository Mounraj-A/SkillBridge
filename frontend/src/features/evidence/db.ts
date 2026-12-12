import Dexie, { Table } from "dexie";

import { LocalEvidenceQueueItem, QueueStatus } from "./types";

export const COMPLETED_SERVER_STATUSES = new Set<string>([
  "PENDING_VERIFICATION",
  "VERIFIED",
  "REJECTED",
  "ADDITIONAL_EVIDENCE_REQUIRED",
  "SUPERSEDED",
]);

export function isConfirmedServerCompleted(item: Pick<LocalEvidenceQueueItem, "status" | "serverStatus">): boolean {
  if (item.serverStatus && COMPLETED_SERVER_STATUSES.has(item.serverStatus)) {
    return true;
  }
  return COMPLETED_SERVER_STATUSES.has(item.status);
}

export function isUnfinishedQueueItem(item: Pick<LocalEvidenceQueueItem, "status" | "serverStatus">): boolean {
  if (isConfirmedServerCompleted(item)) return false;
  return item.status !== "CANCELLED";
}

export function hasIndexedDb(): boolean {
  return typeof indexedDB !== "undefined";
}

function isFakeIndexedDb(): boolean {
  return (
    typeof indexedDB !== "undefined" &&
    indexedDB?.constructor?.name === "FDBFactory"
  );
}

interface SerializedFakeBlob {
  __sbFakeBlob: true;
  bytes: Uint8Array;
  type: string;
}

function isSerializedFakeBlob(val: unknown): val is SerializedFakeBlob {
  return Boolean(
    val && typeof val === "object" && (val as SerializedFakeBlob).__sbFakeBlob === true,
  );
}

async function readBlobBytesForFakeIdb(blob: Blob): Promise<Uint8Array> {
  if (typeof blob.arrayBuffer === "function") {
    return new Uint8Array(await blob.arrayBuffer());
  }
  return new Promise<Uint8Array>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
    reader.onerror = () => reject(reader.error ?? new Error("Failed reading blob"));
    reader.readAsArrayBuffer(blob);
  });
}

async function serializeForStorage(item: LocalEvidenceQueueItem): Promise<LocalEvidenceQueueItem> {
  if (!isFakeIndexedDb() || !item.blob || isSerializedFakeBlob(item.blob)) {
    return item;
  }
  const bytes = await readBlobBytesForFakeIdb(item.blob);
  const encoded: SerializedFakeBlob = {
    __sbFakeBlob: true,
    bytes,
    type: item.blob.type || item.mime,
  };
  return { ...item, blob: encoded as unknown as Blob };
}

function deserializeFromStorage(
  item: LocalEvidenceQueueItem | undefined,
): LocalEvidenceQueueItem | undefined {
  if (!item || !item.blob) return item;
  if (isSerializedFakeBlob(item.blob)) {
    const bytesCopy = new Uint8Array(item.blob.bytes);
    return {
      ...item,
      blob: new Blob([bytesCopy], { type: item.blob.type }),
    };
  }
  return item;
}

export interface EncryptedEvidenceChunkRow {
  id: string; // `${localId}:${chunkIndex}`
  localId: string;
  ownerUserId: number;
  chunkIndex: number;
  totalChunks: number;
  ivB64: string;
  ciphertext: Uint8Array;
  byteLength: number;
}

export class SkillBridgeEvidenceDB extends Dexie {
  queue!: Table<LocalEvidenceQueueItem, string>;
  encryptedChunks!: Table<EncryptedEvidenceChunkRow, string>;

  constructor(name = "skillbridge_evidence_db") {
    super(name);
    this.version(1).stores({
      queue:
        "localId, ownerUserId, assignmentId, [ownerUserId+status], [ownerUserId+assignmentId], evidenceId, createdAt",
    });
    this.version(2).stores({
      queue:
        "localId, ownerUserId, assignmentId, [ownerUserId+status], [ownerUserId+assignmentId], evidenceId, createdAt",
      encryptedChunks: "id, localId, ownerUserId, [localId+chunkIndex]",
    });
  }
}

let dbInstance: SkillBridgeEvidenceDB | null = null;

export function getEvidenceDb(): SkillBridgeEvidenceDB {
  if (!dbInstance) {
    dbInstance = new SkillBridgeEvidenceDB();
  }
  return dbInstance;
}

export async function resetEvidenceDbForTests(name?: string): Promise<void> {
  if (dbInstance) {
    dbInstance.close();
    dbInstance = null;
  }
  if (name) {
    dbInstance = new SkillBridgeEvidenceDB(name);
  }
}

export async function putQueueItem(
  item: LocalEvidenceQueueItem,
  db: SkillBridgeEvidenceDB = getEvidenceDb(),
): Promise<void> {
  if (!hasIndexedDb()) return;
  const prepared = await serializeForStorage(item);
  await db.queue.put(prepared);
}

export async function getQueueItem(
  localId: string,
  db: SkillBridgeEvidenceDB = getEvidenceDb(),
): Promise<LocalEvidenceQueueItem | undefined> {
  if (!hasIndexedDb()) return undefined;
  return deserializeFromStorage(await db.queue.get(localId));
}

export async function patchQueueItem(
  localId: string,
  patch: Partial<LocalEvidenceQueueItem>,
  db: SkillBridgeEvidenceDB = getEvidenceDb(),
): Promise<LocalEvidenceQueueItem | undefined> {
  if (!hasIndexedDb()) return undefined;
  let normalizedPatch = patch;
  if (isFakeIndexedDb() && patch.blob && !isSerializedFakeBlob(patch.blob)) {
    const bytes = await readBlobBytesForFakeIdb(patch.blob);
    normalizedPatch = {
      ...patch,
      blob: { __sbFakeBlob: true, bytes, type: patch.blob.type } as unknown as Blob,
    };
  }
  await db.queue.update(localId, {
    ...normalizedPatch,
    updatedAt: Date.now(),
  });
  return deserializeFromStorage(await db.queue.get(localId));
}

export async function listQueueForUser(
  ownerUserId: number,
  db: SkillBridgeEvidenceDB = getEvidenceDb(),
): Promise<LocalEvidenceQueueItem[]> {
  if (!hasIndexedDb()) return [];
  const rows = await db.queue.where("ownerUserId").equals(ownerUserId).toArray();
  return rows
    .map((r) => deserializeFromStorage(r)!)
    .sort((a, b) => b.createdAt - a.createdAt);
}

export async function countUnfinishedForUser(
  ownerUserId: number,
  db: SkillBridgeEvidenceDB = getEvidenceDb(),
): Promise<number> {
  const rows = await listQueueForUser(ownerUserId, db);
  return rows.filter(isUnfinishedQueueItem).length;
}

export async function deleteQueueItem(
  localId: string,
  db: SkillBridgeEvidenceDB = getEvidenceDb(),
): Promise<void> {
  await db.transaction("rw", db.queue, db.encryptedChunks, async () => {
    await db.encryptedChunks.where("localId").equals(localId).delete();
    await db.queue.delete(localId);
  });
}

/**
 * Shared-device cleanup: explicitly wipe all queued items (including blobs & encrypted chunks)
 * owned by ``ownerUserId``.
 */
export async function clearAllItemsForUser(
  ownerUserId: number,
  db: SkillBridgeEvidenceDB = getEvidenceDb(),
): Promise<number> {
  const rows = await listQueueForUser(ownerUserId, db);
  const ids = rows.map((r) => r.localId);
  if (ids.length === 0) return 0;
  await db.transaction("rw", db.queue, db.encryptedChunks, async () => {
    await db.encryptedChunks.where("ownerUserId").equals(ownerUserId).delete();
    await db.queue.bulkDelete(ids);
  });
  return ids.length;
}

/**
 * Delete ONLY items already confirmed as completed on the server.
 * Unfinished, paused, failed, or blocked items remain untouched in IndexedDB.
 */
export async function freeCompletedSpaceForUser(
  ownerUserId: number,
  db: SkillBridgeEvidenceDB = getEvidenceDb(),
): Promise<number> {
  const rows = await listQueueForUser(ownerUserId, db);
  const deletableIds = rows.filter(isConfirmedServerCompleted).map((r) => r.localId);
  if (deletableIds.length === 0) return 0;
  await db.transaction("rw", db.queue, db.encryptedChunks, async () => {
    await db.encryptedChunks.where("localId").anyOf(deletableIds).delete();
    await db.queue.bulkDelete(deletableIds);
  });
  return deletableIds.length;
}

export function isActiveUploadableStatus(status: QueueStatus): boolean {
  return status === "QUEUED" || status === "HASHING" || status === "UPLOADING";
}
