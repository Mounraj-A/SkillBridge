import Dexie from "dexie";

import {
  clearAllItemsForUser,
  getEvidenceDb,
  hasIndexedDb,
  SkillBridgeEvidenceDB,
} from "../evidence/db";
import { migrateLegacyQueueItemsForUser } from "../evidence/encryptedMediaStore";
import { createClientUuid, getOrCreateDeviceId } from "../evidence/device";
import { getStorageQuotaInfo, requestPersistentStorage, StorageQuotaInfo } from "../evidence/quota";
import { EvidenceUploadManager, evidenceUploadManager } from "../evidence/uploadQueue";
import { OfflinePackagePayload, OfflinePackageResult } from "./api";
import {
  base64ToBytes,
  bytesToBase64,
  calibratePbkdf2Iterations,
  createVerifierEnvelope,
  decryptJsonWithDek,
  deriveKek,
  encryptJsonWithDek,
  generateDek,
  MAX_PIN_ATTEMPTS,
  randomSalt,
  unwrapDekWithKek,
  validatePassphrase,
  verifyDekVerifier,
  wrapDekWithKek,
} from "./crypto";
import {
  deleteOfflineDatabase,
  getOfflineDb,
  OfflinePackageRow,
  SkillBridgeOfflineDB,
  VaultMetaRow,
} from "./offlineDb";
import {
  broadcastOfflineControl,
  subscribeOfflineControl,
} from "./uploadCoordinator";
import { useOfflineVaultStore } from "./useOfflineVaultStore";

export interface VaultServiceDeps {
  db?: SkillBridgeOfflineDB;
  evidenceDb?: SkillBridgeEvidenceDB;
  uploadManager?: EvidenceUploadManager;
  nowFn?: () => number;
  targetPbkdf2Ms?: number;
}

export interface OfflinePackageSummary {
  assignmentId: number;
  packageVersion: string;
  etag: string;
  downloadedAt: number;
  expiresAt: number;
  byteSize: number;
  assignment: OfflinePackagePayload["assignment"];
  tasksCount: number;
  criteriaCount: number;
  resultsCount: number;
}

export interface StoredOfflineResultDecrypted {
  score: string | number | null;
  outcome: string | null;
  observation: string | null;
  isBorderline: boolean;
  needsMoreEvidence: boolean;
}

function getDb(deps?: VaultServiceDeps): SkillBridgeOfflineDB {
  return deps?.db ?? getOfflineDb();
}

function getEvDb(deps?: VaultServiceDeps): SkillBridgeEvidenceDB {
  return deps?.evidenceDb ?? getEvidenceDb();
}

function getUploadMgr(deps?: VaultServiceDeps): EvidenceUploadManager {
  return deps?.uploadManager ?? evidenceUploadManager;
}

function getNow(deps?: VaultServiceDeps): number {
  return deps?.nowFn ? deps.nowFn() : Date.now();
}

export function packageRecordId(ownerUserId: number, assignmentId: number): string {
  return `${ownerUserId}:${assignmentId}`;
}

export function resultRecordId(
  ownerUserId: number,
  assignmentId: number,
  criterionId: number,
): string {
  return `${ownerUserId}:${assignmentId}:${criterionId}`;
}

export function estimatePackageByteSize(pkg: OfflinePackagePayload): number {
  const json = JSON.stringify(pkg);
  return new TextEncoder().encode(json).byteLength;
}

export async function purgeExpiredPackages(
  userId: number,
  deps?: VaultServiceDeps,
): Promise<number> {
  if (!hasIndexedDb()) return 0;
  const db = getDb(deps);
  const now = getNow(deps);
  const rows = await db.offlinePackages.where("ownerUserId").equals(userId).toArray();
  const expired = rows.filter((r) => r.expiresAt <= now);
  if (expired.length === 0) return 0;

  await db.transaction(
    "rw",
    db.offlinePackages,
    db.offlineResults,
    db.offlineObservations,
    db.offlineFlags,
    async () => {
      for (const pkg of expired) {
        await db.offlinePackages.delete(pkg.id);
        await db.offlineResults
          .where("assignmentId")
          .equals(pkg.assignmentId)
          .and((r) => r.ownerUserId === userId)
          .delete();
        await db.offlineObservations
          .where("assignmentId")
          .equals(pkg.assignmentId)
          .and((o) => o.ownerUserId === userId)
          .delete();
        await db.offlineFlags
          .where("assignmentId")
          .equals(pkg.assignmentId)
          .and((f) => f.ownerUserId === userId)
          .delete();
      }
    },
  );
  return expired.length;
}

export async function initVaultStatusForUser(
  userId: number,
  deps?: VaultServiceDeps,
): Promise<"UNCONFIGURED" | "LOCKED" | "UNLOCKED"> {
  if (!hasIndexedDb()) {
    useOfflineVaultStore.getState().setVaultState({
      activeUserId: userId,
      status: "UNCONFIGURED",
      dek: null,
    });
    return "UNCONFIGURED";
  }

  await purgeExpiredPackages(userId, deps);
  const db = getDb(deps);
  const meta = await db.vaultMeta.get(userId);
  const current = useOfflineVaultStore.getState();

  if (!meta) {
    current.setVaultState({
      activeUserId: userId,
      status: "UNCONFIGURED",
      dek: null,
      failedAttempts: 0,
      iterations: null,
    });
    return "UNCONFIGURED";
  }

  if (current.activeUserId === userId && current.status === "UNLOCKED" && current.dek) {
    return "UNLOCKED";
  }

  current.setVaultState({
    activeUserId: userId,
    status: "LOCKED",
    dek: null,
    failedAttempts: meta.failedAttempts,
    iterations: meta.iterations,
  });
  return "LOCKED";
}

export async function setupVaultAndUnlock(
  userId: number,
  passphrase: string,
  deps?: VaultServiceDeps,
): Promise<{ iterations: number; measuredMs: number }> {
  const err = validatePassphrase(passphrase);
  if (err) {
    throw new Error(err);
  }
  const db = getDb(deps);
  const salt = randomSalt(16);
  const { iterations, measuredMs } = await calibratePbkdf2Iterations(passphrase, salt, {
    targetMs: deps?.targetPbkdf2Ms,
  });
  const kek = await deriveKek(passphrase, salt, iterations);

  // Generate extractable DEK only to wrap cleanly & create non-extractable runtime handle
  const tempDek = await generateDek(true);
  const wrapped = await wrapDekWithKek(tempDek, kek, userId);
  const verifier = await createVerifierEnvelope(tempDek, userId);
  const runtimeDek = await unwrapDekWithKek(
    wrapped.wrappedDekB64,
    wrapped.wrapIvB64,
    kek,
    userId,
    false,
  );

  const now = getNow(deps);
  const meta: VaultMetaRow = {
    ownerUserId: userId,
    saltB64: bytesToBase64(salt),
    iterations,
    wrapIvB64: wrapped.wrapIvB64,
    wrappedDekB64: wrapped.wrappedDekB64,
    verifierIvB64: verifier.verifierIvB64,
    verifierCiphertextB64: verifier.verifierCiphertextB64,
    verifierHashB64: verifier.verifierHashB64,
    failedAttempts: 0,
    updatedAt: now,
  };
  await db.vaultMeta.put(meta);
  if (hasIndexedDb()) {
    await migrateLegacyQueueItemsForUser(userId, runtimeDek, getEvDb(deps)).catch(() => undefined);
  }

  useOfflineVaultStore.getState().setVaultState({
    activeUserId: userId,
    status: "UNLOCKED",
    dek: runtimeDek,
    failedAttempts: 0,
    iterations,
    lastActivityAt: now,
  });
  getUploadMgr(deps).resumeAfterVaultUnlock();
  return { iterations, measuredMs };
}

export async function unlockVault(
  userId: number,
  passphrase: string,
  deps?: VaultServiceDeps,
): Promise<void> {
  const db = getDb(deps);
  const meta = await db.vaultMeta.get(userId);
  if (!meta) {
    throw new Error("No offline vault is configured on this browser. Prepare an offline package first.");
  }
  if (meta.failedAttempts >= MAX_PIN_ATTEMPTS) {
    await wipeAllOfflineData(userId, { broadcast: true }, deps);
    throw new Error("Attempt limit exceeded. Local offline store has been wiped.");
  }

  const salt = base64ToBytes(meta.saltB64);
  let verifiedDek: CryptoKey;
  try {
    const kek = await deriveKek(passphrase, salt, meta.iterations);
    verifiedDek = await unwrapDekWithKek(
      meta.wrappedDekB64,
      meta.wrapIvB64,
      kek,
      userId,
      false,
    );
    await verifyDekVerifier(verifiedDek, userId, {
      verifierIvB64: meta.verifierIvB64,
      verifierCiphertextB64: meta.verifierCiphertextB64,
      verifierHashB64: meta.verifierHashB64,
    });
  } catch {
    const nextAttempts = (meta.failedAttempts ?? 0) + 1;
    if (nextAttempts >= MAX_PIN_ATTEMPTS) {
      await wipeAllOfflineData(userId, { broadcast: true }, deps);
      throw new Error(
        `Incorrect passphrase (${nextAttempts}/${MAX_PIN_ATTEMPTS}). All offline data has been wiped.`,
      );
    }
    await db.vaultMeta.update(userId, {
      failedAttempts: nextAttempts,
      updatedAt: getNow(deps),
    });
    useOfflineVaultStore.getState().setVaultState({
      failedAttempts: nextAttempts,
      status: "LOCKED",
      dek: null,
    });
    throw new Error(
      `Incorrect passphrase. ${MAX_PIN_ATTEMPTS - nextAttempts} attempt(s) remaining before local wipe.`,
    );
  }

  await db.vaultMeta.update(userId, {
    failedAttempts: 0,
    updatedAt: getNow(deps),
  });
  await purgeExpiredPackages(userId, deps);
  if (hasIndexedDb()) {
    await migrateLegacyQueueItemsForUser(userId, verifiedDek, getEvDb(deps)).catch(() => undefined);
  }

  useOfflineVaultStore.getState().setVaultState({
    activeUserId: userId,
    status: "UNLOCKED",
    dek: verifiedDek,
    failedAttempts: 0,
    iterations: meta.iterations,
    lastActivityAt: getNow(deps),
  });
  getUploadMgr(deps).resumeAfterVaultUnlock();
}

/**
 * Re-wrap existing DEK under a newly derived KEK atomically in vaultMeta.
 * Record payloads do NOT require re-encryption.
 */
export async function changeVaultPassphrase(
  userId: number,
  currentPassphrase: string,
  newPassphrase: string,
  deps?: VaultServiceDeps,
): Promise<{ iterations: number }> {
  const err = validatePassphrase(newPassphrase);
  if (err) {
    throw new Error(err);
  }
  const db = getDb(deps);
  const meta = await db.vaultMeta.get(userId);
  if (!meta) {
    throw new Error("Offline vault is not configured yet.");
  }

  let existingExtractableDek: CryptoKey;
  try {
    const oldKek = await deriveKek(
      currentPassphrase,
      base64ToBytes(meta.saltB64),
      meta.iterations,
    );
    existingExtractableDek = await unwrapDekWithKek(
      meta.wrappedDekB64,
      meta.wrapIvB64,
      oldKek,
      userId,
      true,
    );
    await verifyDekVerifier(existingExtractableDek, userId, {
      verifierIvB64: meta.verifierIvB64,
      verifierCiphertextB64: meta.verifierCiphertextB64,
      verifierHashB64: meta.verifierHashB64,
    });
  } catch {
    throw new Error("Current passphrase is incorrect.");
  }

  const newSalt = randomSalt(16);
  const { iterations } = await calibratePbkdf2Iterations(newPassphrase, newSalt, {
    targetMs: deps?.targetPbkdf2Ms,
  });
  const newKek = await deriveKek(newPassphrase, newSalt, iterations);
  const newWrapped = await wrapDekWithKek(existingExtractableDek, newKek, userId);
  const nonExtractableRuntimeDek = await unwrapDekWithKek(
    newWrapped.wrappedDekB64,
    newWrapped.wrapIvB64,
    newKek,
    userId,
    false,
  );

  const now = getNow(deps);
  await db.vaultMeta.put({
    ...meta,
    saltB64: bytesToBase64(newSalt),
    iterations,
    wrapIvB64: newWrapped.wrapIvB64,
    wrappedDekB64: newWrapped.wrappedDekB64,
    failedAttempts: 0,
    updatedAt: now,
  });

  useOfflineVaultStore.getState().setVaultState({
    activeUserId: userId,
    status: "UNLOCKED",
    dek: nonExtractableRuntimeDek,
    failedAttempts: 0,
    iterations,
    lastActivityAt: now,
  });
  return { iterations };
}

/**
 * Pause queued/in-flight uploads cleanly FIRST so state is saved to IndexedDB,
 * THEN clear the in-memory DEK and optionally broadcast LOCK across tabs.
 */
export async function lockVault(
  userId?: number | null,
  options?: { broadcast?: boolean },
  deps?: VaultServiceDeps,
): Promise<void> {
  await getUploadMgr(deps).pauseForVaultLock();

  const store = useOfflineVaultStore.getState();
  const targetUserId = userId ?? store.activeUserId;
  const nextStatus = store.status === "UNCONFIGURED" ? "UNCONFIGURED" : "LOCKED";
  store.setVaultState({
    status: nextStatus,
    dek: null,
  });

  if (options?.broadcast !== false && typeof targetUserId === "number") {
    broadcastOfflineControl({ type: "LOCK", userId: targetUserId });
  }
}

/**
 * Full wipe: pause queue, wipe every table and delete offline + evidence IndexedDBs,
 * clear in-memory DEK/state, and notify other tabs.
 */
export async function wipeAllOfflineData(
  userId?: number | null,
  options?: { broadcast?: boolean },
  deps?: VaultServiceDeps,
): Promise<void> {
  const mgr = getUploadMgr(deps);
  await mgr.pauseForVaultLock();

  const store = useOfflineVaultStore.getState();
  const targetUserId = userId ?? store.activeUserId;

  if (hasIndexedDb()) {
    const db = getDb(deps);
    try {
      await Promise.all([
        db.vaultMeta.clear(),
        db.syncMeta.clear(),
        db.offlinePackages.clear(),
        db.offlineResults.clear(),
        db.offlineObservations.clear(),
        db.offlineFlags.clear(),
      ]);
      await deleteOfflineDatabase(db);
    } catch {
      await Dexie.delete(db.name).catch(() => undefined);
    }

    const evDb = getEvDb(deps);
    try {
      if (typeof targetUserId === "number") {
        await clearAllItemsForUser(targetUserId, evDb);
      }
      const evName = evDb.name;
      evDb.close();
      await Dexie.delete(evName);
    } catch {
      // ignore if already deleted
    }
  }

  store.setVaultState({
    activeUserId: targetUserId ?? null,
    status: "UNCONFIGURED",
    dek: null,
    failedAttempts: 0,
    iterations: null,
    isAssessmentOpen: false,
  });

  if (options?.broadcast !== false && typeof targetUserId === "number") {
    broadcastOfflineControl({ type: "WIPE", userId: targetUserId });
  }
}

export async function checkQuotaForPackage(
  byteSize: number,
): Promise<{ fits: boolean; quota: StorageQuotaInfo; persisted: boolean | null }> {
  const persisted = await requestPersistentStorage();
  const quota = await getStorageQuotaInfo();
  if (quota.remainingBytes !== null && byteSize > quota.remainingBytes) {
    return { fits: false, quota, persisted };
  }
  return { fits: true, quota, persisted };
}

function getUnlockedDekForUser(userId: number): CryptoKey {
  const s = useOfflineVaultStore.getState();
  if (s.activeUserId !== userId || s.status !== "UNLOCKED" || !s.dek) {
    throw new Error("Offline vault is locked. Unlock with your passphrase to access offline data.");
  }
  return s.dek;
}

export async function saveOfflinePackage(
  userId: number,
  pkg: OfflinePackagePayload,
  deps?: VaultServiceDeps,
): Promise<{ row: OfflinePackageRow; quotaWarning: boolean }> {
  const dek = getUnlockedDekForUser(userId);
  const byteSize = estimatePackageByteSize(pkg);
  const quotaCheck = await checkQuotaForPackage(byteSize);
  if (!quotaCheck.fits) {
    throw new Error(
      `Not enough local storage remaining to download this assessment package (${byteSize} bytes required, ${quotaCheck.quota.remainingBytes} bytes available).`,
    );
  }

  const db = getDb(deps);
  const id = packageRecordId(userId, pkg.assignment.id);
  const now = getNow(deps);
  const expiresAt = Date.parse(pkg.expires_at) || now + pkg.ttl_days * 24 * 60 * 60 * 1000;
  const encryptedPayload = await encryptJsonWithDek(dek, "offlinePackages", id, pkg);

  const row: OfflinePackageRow = {
    id,
    ownerUserId: userId,
    assignmentId: pkg.assignment.id,
    packageVersion: pkg.package_version,
    etag: pkg.etag,
    downloadedAt: now,
    expiresAt,
    byteSize,
    payload: encryptedPayload,
  };

  const deviceId = getOrCreateDeviceId();
  const preEncryptedResults = await Promise.all(
    (pkg.existing_results as OfflinePackageResult[]).map(async (r) => {
      const resId = resultRecordId(userId, pkg.assignment.id, r.criterion_id);
      const resPayload: StoredOfflineResultDecrypted = {
        score: r.score,
        outcome: r.outcome,
        observation: r.observation,
        isBorderline: r.is_borderline,
        needsMoreEvidence: r.needs_more_evidence,
      };
      const encRes = await encryptJsonWithDek(dek, "offlineResults", resId, resPayload);
      return {
        id: resId,
        ownerUserId: userId,
        assignmentId: pkg.assignment.id,
        criterionId: r.criterion_id,
        taskId: r.task_id,
        clientId: r.client_id ?? createClientUuid(),
        deviceId,
        baseVersion: r.version,
        localVersion: r.version,
        updatedAt: Date.parse(r.updated_at) || now,
        syncState: "SYNCED" as const,
        payload: encRes,
      };
    }),
  );

  await db.transaction("rw", db.offlinePackages, db.offlineResults, async () => {
    await db.offlinePackages.put(row);
    for (const nextRes of preEncryptedResults) {
      const existingLocal = await db.offlineResults.get(nextRes.id);
      if (existingLocal && existingLocal.syncState !== "SYNCED") {
        continue;
      }
      await db.offlineResults.put(nextRes);
    }
  });

  return { row, quotaWarning: quotaCheck.quota.isLow };
}

export async function listOfflinePackageSummaries(
  userId: number,
  deps?: VaultServiceDeps,
): Promise<OfflinePackageSummary[]> {
  if (!hasIndexedDb()) return [];
  await purgeExpiredPackages(userId, deps);
  const dek = getUnlockedDekForUser(userId);
  const db = getDb(deps);
  const rows = await db.offlinePackages.where("ownerUserId").equals(userId).toArray();

  const summaries: OfflinePackageSummary[] = [];
  for (const row of rows) {
    const pkg = await decryptJsonWithDek<OfflinePackagePayload>(
      dek,
      "offlinePackages",
      row.id,
      row.payload,
    );
    const criteriaCount = pkg.tasks.reduce((sum, t) => sum + t.criteria.length, 0);
    summaries.push({
      assignmentId: row.assignmentId,
      packageVersion: row.packageVersion,
      etag: row.etag,
      downloadedAt: row.downloadedAt,
      expiresAt: row.expiresAt,
      byteSize: row.byteSize,
      assignment: pkg.assignment,
      tasksCount: pkg.tasks.length,
      criteriaCount,
      resultsCount: pkg.existing_results.length,
    });
  }
  return summaries.sort((a, b) => b.downloadedAt - a.downloadedAt);
}

export async function readOfflinePackage(
  userId: number,
  assignmentId: number,
  deps?: VaultServiceDeps,
): Promise<OfflinePackagePayload | null> {
  if (!hasIndexedDb()) return null;
  await purgeExpiredPackages(userId, deps);
  const dek = getUnlockedDekForUser(userId);
  const db = getDb(deps);
  const id = packageRecordId(userId, assignmentId);
  const row = await db.offlinePackages.get(id);
  if (!row) return null;
  return decryptJsonWithDek<OfflinePackagePayload>(
    dek,
    "offlinePackages",
    id,
    row.payload,
  );
}

export function attachVaultLifecycleListeners(options: {
  userId: number;
  inactivityTimeoutMs: number;
  deps?: VaultServiceDeps;
}): () => void {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return () => undefined;
  }

  let timerId: number | null = null;
  const resetTimer = () => {
    const st = useOfflineVaultStore.getState();
    st.touchActivity(getNow(options.deps));
    if (timerId !== null) {
      window.clearTimeout(timerId);
    }
    if (st.status !== "UNLOCKED") return;
    timerId = window.setTimeout(() => {
      const current = useOfflineVaultStore.getState();
      if (current.status === "UNLOCKED" && current.activeUserId === options.userId) {
        void lockVault(options.userId, { broadcast: true }, options.deps);
      }
    }, options.inactivityTimeoutMs);
  };

  const onVisChange = () => {
    if (document.visibilityState === "hidden") {
      const current = useOfflineVaultStore.getState();
      if (current.status === "UNLOCKED" && current.activeUserId === options.userId) {
        void lockVault(options.userId, { broadcast: true }, options.deps);
      }
    }
  };

  const onPageHide = () => {
    const current = useOfflineVaultStore.getState();
    if (current.status === "UNLOCKED" && current.activeUserId === options.userId) {
      void lockVault(options.userId, { broadcast: true }, options.deps);
    }
  };

  const unsubVaultStore = useOfflineVaultStore.subscribe((state, prev) => {
    if (state.status === "UNLOCKED" && prev.status !== "UNLOCKED") {
      resetTimer();
    } else if (state.status !== "UNLOCKED" && timerId !== null) {
      window.clearTimeout(timerId);
      timerId = null;
    }
  });

  const unsubBroadcast = subscribeOfflineControl((msg) => {
    if (msg.userId !== options.userId) return;
    if (msg.type === "LOCK") {
      void lockVault(msg.userId, { broadcast: false }, options.deps);
    } else if (msg.type === "WIPE") {
      void wipeAllOfflineData(msg.userId, { broadcast: false }, options.deps);
    }
  });

  const activityEvents: Array<keyof WindowEventMap> = [
    "mousemove",
    "keydown",
    "pointerdown",
    "touchstart",
  ];
  for (const ev of activityEvents) {
    window.addEventListener(ev, resetTimer, { passive: true });
  }
  document.addEventListener("visibilitychange", onVisChange);
  window.addEventListener("pagehide", onPageHide);
  resetTimer();

  return () => {
    if (timerId !== null) window.clearTimeout(timerId);
    unsubVaultStore();
    unsubBroadcast();
    for (const ev of activityEvents) {
      window.removeEventListener(ev, resetTimer);
    }
    document.removeEventListener("visibilitychange", onVisChange);
    window.removeEventListener("pagehide", onPageHide);
  };
}
