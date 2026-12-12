import axios from "axios";

import { useAuthStore } from "../auth/store";
import { hasIndexedDb } from "../evidence/db";
import { createClientUuid, getOrCreateDeviceId } from "../evidence/device";
import { evidenceUploadManager } from "../evidence/uploadQueue";
import { OfflinePackagePayload, OfflinePackageResult } from "./api";
import { decryptJsonWithDek, encryptJsonWithDek } from "./crypto";
import {
  getOfflineDb,
  OfflineObservationRow,
  OfflineResultRow,
  SkillBridgeOfflineDB,
  SyncMetaRow,
} from "./offlineDb";
import {
  emitOfflineStatusChanged,
  StoredOfflineObservationEntry,
  StoredOfflineResultEntry,
} from "./offlineScoringService";
import {
  listSyncConflicts,
  pullSyncAssignment,
  pushSyncBatch,
  resolveSyncConflict,
  SyncConflictAssessorRead,
  SyncConflictResolution,
  SyncOperationIn,
  SyncPullResponse,
  SyncPushRequest,
  SyncPushResponse,
} from "./syncApi";
import { runWithExclusiveSyncLock } from "./uploadCoordinator";
import { useOfflineVaultStore } from "./useOfflineVaultStore";
import { useSyncStore } from "./useSyncStore";
import { packageRecordId, resultRecordId } from "./vaultService";

export interface SyncEngineDeps {
  db?: SkillBridgeOfflineDB;
  nowFn?: () => number;
  sleepFn?: (ms: number) => Promise<void>;
  randomFn?: () => number;
  baseRetryDelayMs?: number;
  maxNetworkRetries?: number;
  pushFn?: (payload: SyncPushRequest) => Promise<SyncPushResponse>;
  pullFn?: (
    assignmentId: number,
    ifNoneMatch?: string | null,
  ) => Promise<
    | { notModified: true; etag: string }
    | { notModified: false; data: SyncPullResponse }
  >;
  listConflictsFn?: (params?: {
    assignmentId?: number;
    status?: "OPEN" | "RESOLVED";
  }) => Promise<SyncConflictAssessorRead[]>;
  resolveConflictFn?: (
    conflictId: number,
    payload: { resolution: SyncConflictResolution; note?: string | null },
  ) => Promise<{
    conflict: SyncConflictAssessorRead;
    server_version_after: number | null;
    correction_id: number | null;
    replayed: boolean;
  }>;
  resumeEvidenceFn?: () => void;
  getAccessToken?: () => string | null;
  getVaultState?: () => {
    activeUserId: number | null;
    status: "UNCONFIGURED" | "LOCKED" | "UNLOCKED";
    dek: CryptoKey | null;
  };
  isNavigatorOnline?: () => boolean;
}

export interface RunSyncResult {
  ran: boolean;
  reason?:
    | "LOCK_HELD"
    | "OFFLINE"
    | "PAUSED_AUTH"
    | "PAUSED_LOCKED"
    | "RATE_LIMITED"
    | "COMPLETED"
    | "ERROR";
  appliedCount: number;
  conflictCount: number;
  rejectedCount: number;
  duplicateCount: number;
  lastError?: string | null;
}

function getDb(deps?: SyncEngineDeps): SkillBridgeOfflineDB {
  return deps?.db ?? getOfflineDb();
}

function getNow(deps?: SyncEngineDeps): number {
  return deps?.nowFn ? deps.nowFn() : Date.now();
}

function defaultSleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function extractHttpStatus(err: unknown): number | null {
  if (axios.isAxiosError(err)) {
    return err.response?.status ?? null;
  }
  if (typeof err === "object" && err !== null) {
    const maybeStatus = (err as { status?: unknown; response?: { status?: unknown } })
      .response?.status ?? (err as { status?: unknown }).status;
    if (typeof maybeStatus === "number") return maybeStatus;
  }
  return null;
}

function extractErrorDetails(err: unknown): {
  status: number | null;
  code: string | null;
  message: string;
  freshConflictId: number | null;
} {
  const status = extractHttpStatus(err);
  if (axios.isAxiosError(err)) {
    const env = err.response?.data as
      | {
          error?: {
            code?: string;
            message?: string;
            details?: { fresh_conflict_id?: number };
          };
        }
      | undefined;
    return {
      status,
      code: env?.error?.code ?? null,
      message: env?.error?.message ?? err.message ?? "Sync failed.",
      freshConflictId:
        typeof env?.error?.details?.fresh_conflict_id === "number"
          ? env.error.details.fresh_conflict_id
          : null,
    };
  }
  if (typeof err === "object" && err !== null) {
    const anyErr = err as {
      message?: unknown;
      freshConflictId?: unknown;
      response?: { data?: { error?: { code?: string; message?: string; details?: { fresh_conflict_id?: number } } } };
    };
    const apiErr = anyErr.response?.data?.error;
    return {
      status,
      code: apiErr?.code ?? null,
      message:
        apiErr?.message ??
        (typeof anyErr.message === "string" ? anyErr.message : "Sync failed."),
      freshConflictId:
        typeof apiErr?.details?.fresh_conflict_id === "number"
          ? apiErr.details.fresh_conflict_id
          : typeof anyErr.freshConflictId === "number"
            ? anyErr.freshConflictId
            : null,
    };
  }
  return {
    status,
    code: null,
    message: err instanceof Error ? err.message : "Sync failed.",
    freshConflictId: null,
  };
}

export async function computeOpsFingerprint(ops: SyncOperationIn[]): Promise<string> {
  const canonical = JSON.stringify(
    ops.map((op) => ({
      client_id: op.client_id,
      op_type: op.op_type,
      criterion_id: op.criterion_id ?? null,
      task_id: op.task_id ?? null,
      base_version: op.base_version ?? null,
      score: op.score ?? null,
      outcome: op.outcome ?? null,
      observation: op.observation ?? null,
      is_borderline: Boolean(op.is_borderline),
      needs_more_evidence: Boolean(op.needs_more_evidence),
    })),
  );
  if (typeof crypto !== "undefined" && crypto.subtle) {
    const encoded = new TextEncoder().encode(canonical);
    const digest = await crypto.subtle.digest("SHA-256", encoded);
    return Array.from(new Uint8Array(digest))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  }
  return canonical;
}

async function getOrCreateSyncMeta(
  db: SkillBridgeOfflineDB,
  userId: number,
): Promise<SyncMetaRow> {
  const existing = await db.syncMeta.get(userId);
  if (existing) return existing;
  const fresh: SyncMetaRow = {
    ownerUserId: userId,
    lastSyncedAt: null,
    pendingBatches: {},
  };
  await db.syncMeta.put(fresh);
  return fresh;
}

interface DecryptedResultPayloadShape {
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

interface DecryptedObsPayloadShape {
  text: string;
}

async function applyPullResultToLocalDb(params: {
  db: SkillBridgeOfflineDB;
  dek: CryptoKey;
  userId: number;
  pullData: SyncPullResponse;
  now: number;
}): Promise<void> {
  const { db, dek, userId, pullData, now } = params;
  const pkgId = packageRecordId(userId, pullData.assignment_id);
  const pkgRow = await db.offlinePackages.get(pkgId);

  let updatedPkgPayload: ReturnType<typeof encryptJsonWithDek> | null = null;
  if (pkgRow) {
    try {
      const decPkg = await decryptJsonWithDek<OfflinePackagePayload>(
        dek,
        "offlinePackages",
        pkgId,
        pkgRow.payload,
      );
      decPkg.assignment = {
        ...decPkg.assignment,
        status: pullData.status,
      };
      // For CANCELLED assignments, server omits results/observations; do NOT erase
      // local offlineResults/offlineObservations until conflict is resolved or wiped.
      if (pullData.status !== "CANCELLED") {
        decPkg.existing_results = pullData.results;
      }
      decPkg.etag = pullData.etag;
      updatedPkgPayload = encryptJsonWithDek(dek, "offlinePackages", pkgId, decPkg);
    } catch {
      updatedPkgPayload = null;
    }
  }

  const nextPackageEnvelope = updatedPkgPayload ? await updatedPkgPayload : null;
  const deviceId = getOrCreateDeviceId();

  // Pre-encrypt non-conflicting server results outside the Dexie rw transaction.
  const preEncryptedResults: Array<{
    server: OfflinePackageResult;
    id: string;
    envelope: Awaited<ReturnType<typeof encryptJsonWithDek>>;
  }> = [];

  for (const sr of pullData.results) {
    const id = resultRecordId(userId, pullData.assignment_id, sr.criterion_id);
    const existingLocal = await db.offlineResults.get(id);
    if (existingLocal && existingLocal.syncState !== "SYNCED") {
      // Never silently overwrite PENDING / SYNCING / CONFLICT / REJECTED local edits.
      continue;
    }
    const payload = {
      criterion_id: sr.criterion_id,
      task_id: sr.task_id,
      score: sr.score,
      outcome: sr.outcome,
      observation: sr.observation,
      is_borderline: sr.is_borderline,
      needs_more_evidence: sr.needs_more_evidence,
      isBorderline: sr.is_borderline,
      needsMoreEvidence: sr.needs_more_evidence,
    };
    const envelope = await encryptJsonWithDek(dek, "offlineResults", id, payload);
    preEncryptedResults.push({ server: sr, id, envelope });
  }

  await db.transaction(
    "rw",
    db.offlinePackages,
    db.offlineResults,
    async () => {
      if (pkgRow && nextPackageEnvelope) {
        await db.offlinePackages.put({
          ...pkgRow,
          etag: pullData.etag,
          payload: nextPackageEnvelope,
        });
      }
      for (const item of preEncryptedResults) {
        const current = await db.offlineResults.get(item.id);
        if (current && current.syncState !== "SYNCED") {
          continue;
        }
        await db.offlineResults.put({
          id: item.id,
          ownerUserId: userId,
          assignmentId: pullData.assignment_id,
          criterionId: item.server.criterion_id,
          taskId: item.server.task_id,
          clientId: item.server.client_id ?? current?.clientId ?? createClientUuid(),
          deviceId: current?.deviceId ?? deviceId,
          baseVersion: item.server.version,
          localVersion: item.server.version,
          updatedAt: Date.parse(item.server.updated_at) || now,
          syncState: "SYNCED",
          pendingOpType: "RESULT_UPSERT",
          lastError: null,
          conflictId: null,
          payload: item.envelope,
        });
      }
    },
  );
}

/**
 * Executes a single mutually-exclusive background sync pass (protected by Web Lock
 * `skillbridge_sync_loop`) across all pending operations and downloaded packages.
 */
export async function runSyncAll(
  userId: number,
  deps?: SyncEngineDeps,
): Promise<RunSyncResult> {
  let outcome: RunSyncResult = {
    ran: false,
    reason: "LOCK_HELD",
    appliedCount: 0,
    conflictCount: 0,
    rejectedCount: 0,
    duplicateCount: 0,
  };

  const lockAcquired = await runWithExclusiveSyncLock(async () => {
    const syncStore = useSyncStore.getState();
    const isOnlineNow = () =>
      deps?.isNavigatorOnline
        ? deps.isNavigatorOnline()
        : typeof navigator !== "undefined"
          ? navigator.onLine
          : true;
    if (!isOnlineNow()) {
      outcome = {
        ran: false,
        reason: "OFFLINE",
        appliedCount: 0,
        conflictCount: 0,
        rejectedCount: 0,
        duplicateCount: 0,
      };
      return;
    }

    const token = deps?.getAccessToken
      ? deps.getAccessToken()
      : useAuthStore.getState().accessToken;
    if (!token) {
      syncStore.setSyncState({
        status: "PAUSED_AUTH",
        lastError: "Sign in to sync offline changes.",
      });
      emitOfflineStatusChanged();
      outcome = {
        ran: false,
        reason: "PAUSED_AUTH",
        appliedCount: 0,
        conflictCount: 0,
        rejectedCount: 0,
        duplicateCount: 0,
      };
      return;
    }

    const vaultState = deps?.getVaultState
      ? deps.getVaultState()
      : useOfflineVaultStore.getState();
    if (
      vaultState.status !== "UNLOCKED" ||
      vaultState.activeUserId !== userId ||
      !vaultState.dek
    ) {
      syncStore.setSyncState({
        status: "PAUSED_LOCKED",
        lastError: null,
      });
      emitOfflineStatusChanged();
      outcome = {
        ran: false,
        reason: "PAUSED_LOCKED",
        appliedCount: 0,
        conflictCount: 0,
        rejectedCount: 0,
        duplicateCount: 0,
      };
      return;
    }

    if (!hasIndexedDb() && !deps?.db) {
      outcome = {
        ran: true,
        reason: "COMPLETED",
        appliedCount: 0,
        conflictCount: 0,
        rejectedCount: 0,
        duplicateCount: 0,
      };
      return;
    }

    const db = getDb(deps);
    const dek = vaultState.dek;
    const nowFn = () => getNow(deps);
    const sleepFn = deps?.sleepFn ?? defaultSleep;
    const randomFn = deps?.randomFn ?? Math.random;
    const baseDelay = deps?.baseRetryDelayMs ?? 400;
    const maxRetries = deps?.maxNetworkRetries ?? 2;
    const pushFn = deps?.pushFn ?? pushSyncBatch;
    const pullFn = deps?.pullFn ?? pullSyncAssignment;
    const listConflictsFn = deps?.listConflictsFn ?? listSyncConflicts;

    syncStore.setSyncState({ status: "SYNCING", lastError: null });
    emitOfflineStatusChanged();

    // Resume queued encrypted evidence uploads alongside structured scoring sync.
    if (deps?.resumeEvidenceFn) {
      deps.resumeEvidenceFn();
    } else {
      evidenceUploadManager.resumeAfterVaultUnlock();
    }

    const [pkgs, resultRows, obsRows] = await Promise.all([
      db.offlinePackages.where("ownerUserId").equals(userId).toArray(),
      db.offlineResults.where("ownerUserId").equals(userId).toArray(),
      db.offlineObservations.where("ownerUserId").equals(userId).toArray(),
    ]);

    const assignmentIds = Array.from(
      new Set<number>([
        ...pkgs.map((p) => p.assignmentId),
        ...resultRows.map((r) => r.assignmentId),
        ...obsRows.map((o) => o.assignmentId),
      ]),
    ).sort((a, b) => a - b);

    let appliedCount = 0;
    let conflictCount = 0;
    let rejectedCount = 0;
    let duplicateCount = 0;
    const deviceId = getOrCreateDeviceId();

    for (const assignmentId of assignmentIds) {
      const pendingResults = resultRows
        .filter(
          (r) =>
            r.assignmentId === assignmentId &&
            (r.syncState === "PENDING" || r.syncState === "SYNCING"),
        )
        .sort((a, b) => a.updatedAt - b.updatedAt);
      const pendingObs = obsRows
        .filter(
          (o) =>
            o.assignmentId === assignmentId &&
            (o.syncState === "PENDING" || o.syncState === "SYNCING"),
        )
        .sort((a, b) => a.createdAt - b.createdAt);

      if (pendingResults.length > 0 || pendingObs.length > 0) {
        const operations: SyncOperationIn[] = [];
        const resultByClientId = new Map<string, OfflineResultRow>();
        const obsByClientId = new Map<string, OfflineObservationRow>();

        for (const r of pendingResults) {
          const dec = await decryptJsonWithDek<DecryptedResultPayloadShape>(
            dek,
            "offlineResults",
            r.id,
            r.payload,
          );
          const isBorderline = Boolean(dec.is_borderline ?? dec.isBorderline);
          const needsMore = Boolean(dec.needs_more_evidence ?? dec.needsMoreEvidence);
          const opType = r.pendingOpType ?? "RESULT_UPSERT";
          resultByClientId.set(r.clientId, r);

          if (opType === "FLAGS_SET") {
            operations.push({
              client_id: r.clientId,
              op_type: "FLAGS_SET",
              criterion_id: r.criterionId,
              base_version: r.baseVersion,
              is_borderline: isBorderline,
              needs_more_evidence: needsMore,
              client_timestamp: new Date(r.updatedAt).toISOString(),
            });
          } else {
            operations.push({
              client_id: r.clientId,
              op_type: "RESULT_UPSERT",
              criterion_id: r.criterionId,
              task_id: r.taskId,
              base_version: r.baseVersion,
              score: dec.score,
              outcome: dec.outcome,
              observation: dec.observation,
              is_borderline: isBorderline,
              needs_more_evidence: needsMore,
              client_timestamp: new Date(r.updatedAt).toISOString(),
            });
          }
        }

        for (const o of pendingObs) {
          const dec = await decryptJsonWithDek<DecryptedObsPayloadShape>(
            dek,
            "offlineObservations",
            o.localId,
            o.payload,
          );
          obsByClientId.set(o.clientId, o);
          operations.push({
            client_id: o.clientId,
            op_type: "OBSERVATION_APPEND",
            task_id: o.taskId,
            criterion_id: o.criterionId,
            observation: dec.text,
            client_timestamp: new Date(o.createdAt).toISOString(),
          });
        }

        const opsFingerprint = await computeOpsFingerprint(operations);
        const syncMeta = await getOrCreateSyncMeta(db, userId);
        const existingBatch = syncMeta.pendingBatches[String(assignmentId)];
        const clientBatchId =
          existingBatch && existingBatch.opsFingerprint === opsFingerprint
            ? existingBatch.clientBatchId
            : createClientUuid();

        await db.transaction(
          "rw",
          db.syncMeta,
          db.offlineResults,
          db.offlineObservations,
          async () => {
            const latestMeta = await getOrCreateSyncMeta(db, userId);
            await db.syncMeta.put({
              ...latestMeta,
              pendingBatches: {
                ...latestMeta.pendingBatches,
                [String(assignmentId)]: { clientBatchId, opsFingerprint },
              },
            });
            for (const r of pendingResults) {
              await db.offlineResults.update(r.id, { syncState: "SYNCING" });
            }
            for (const o of pendingObs) {
              await db.offlineObservations.update(o.localId, { syncState: "SYNCING" });
            }
          },
        );
        emitOfflineStatusChanged();

        const revertPending = async () => {
          await db.transaction(
            "rw",
            db.offlineResults,
            db.offlineObservations,
            async () => {
              for (const r of pendingResults) {
                await db.offlineResults.update(r.id, { syncState: "PENDING" });
              }
              for (const o of pendingObs) {
                await db.offlineObservations.update(o.localId, { syncState: "PENDING" });
              }
            },
          );
          emitOfflineStatusChanged();
        };

        let pushResponse: SyncPushResponse | null = null;
        let attempt = 0;
        while (true) {
          try {
            pushResponse = await pushFn({
              client_batch_id: clientBatchId,
              assignment_id: assignmentId,
              device_id: deviceId,
              operations,
            });
            break;
          } catch (err) {
            const details = extractErrorDetails(err);
            if (details.status === 401) {
              await revertPending();
              syncStore.setSyncState({
                status: "PAUSED_AUTH",
                lastError: details.message || "Sign in to continue syncing.",
              });
              outcome = {
                ran: true,
                reason: "PAUSED_AUTH",
                appliedCount,
                conflictCount,
                rejectedCount,
                duplicateCount,
                lastError: details.message,
              };
              return;
            }
            if (details.status === 429) {
              await revertPending();
              syncStore.setSyncState({
                status: "RATE_LIMITED",
                lastError: details.message || "Sync rate-limited; try again shortly.",
              });
              outcome = {
                ran: true,
                reason: "RATE_LIMITED",
                appliedCount,
                conflictCount,
                rejectedCount,
                duplicateCount,
                lastError: details.message,
              };
              return;
            }
            const isTransient =
              details.status === null || details.status >= 500;
            if (isTransient && attempt < maxRetries) {
              const jitter = 0.75 + randomFn() * 0.5;
              const waitMs = Math.round(baseDelay * Math.pow(2, attempt) * jitter);
              attempt += 1;
              await sleepFn(waitMs);
              continue;
            }

            await revertPending();
            syncStore.setSyncState({
              status: "ERROR",
              lastError: details.message,
            });
            outcome = {
              ran: true,
              reason: "ERROR",
              appliedCount,
              conflictCount,
              rejectedCount,
              duplicateCount,
              lastError: details.message,
            };
            return;
          }
        }

        if (pushResponse) {
          await db.transaction(
            "rw",
            db.syncMeta,
            db.offlineResults,
            db.offlineObservations,
            async () => {
              const latestMeta = await getOrCreateSyncMeta(db, userId);
              const nextBatches = { ...latestMeta.pendingBatches };
              delete nextBatches[String(assignmentId)];
              await db.syncMeta.put({
                ...latestMeta,
                pendingBatches: nextBatches,
              });

              for (const opRes of pushResponse.results) {
                const resRow = resultByClientId.get(opRes.client_id);
                if (resRow) {
                  if (opRes.outcome === "APPLIED" || opRes.outcome === "DUPLICATE") {
                    if (opRes.outcome === "APPLIED") appliedCount += 1;
                    else duplicateCount += 1;
                    const nextVer = opRes.server_version_after ?? resRow.baseVersion;
                    await db.offlineResults.update(resRow.id, {
                      syncState: "SYNCED",
                      baseVersion: nextVer,
                      localVersion: nextVer ?? resRow.localVersion,
                      pendingOpType: "RESULT_UPSERT",
                      lastError: null,
                      conflictId: null,
                    });
                  } else if (opRes.outcome === "CONFLICT") {
                    conflictCount += 1;
                    await db.offlineResults.update(resRow.id, {
                      syncState: "CONFLICT",
                      conflictId: opRes.conflict_id ?? null,
                      lastError: opRes.message ?? opRes.reason_code ?? "Conflict detected",
                    });
                  } else {
                    rejectedCount += 1;
                    await db.offlineResults.update(resRow.id, {
                      syncState: "REJECTED",
                      conflictId: null,
                      lastError: opRes.message ?? opRes.reason_code ?? "Rejected by server",
                    });
                  }
                }

                const obsRow = obsByClientId.get(opRes.client_id);
                if (obsRow) {
                  if (opRes.outcome === "APPLIED" || opRes.outcome === "DUPLICATE") {
                    if (opRes.outcome === "APPLIED") appliedCount += 1;
                    else duplicateCount += 1;
                    await db.offlineObservations.update(obsRow.localId, {
                      syncState: "SYNCED",
                      lastError: null,
                      conflictId: null,
                    });
                  } else if (opRes.outcome === "CONFLICT") {
                    conflictCount += 1;
                    await db.offlineObservations.update(obsRow.localId, {
                      syncState: "CONFLICT",
                      conflictId: opRes.conflict_id ?? null,
                      lastError: opRes.message ?? opRes.reason_code ?? "Conflict detected",
                    });
                  } else {
                    rejectedCount += 1;
                    await db.offlineObservations.update(obsRow.localId, {
                      syncState: "REJECTED",
                      conflictId: null,
                      lastError: opRes.message ?? opRes.reason_code ?? "Rejected by server",
                    });
                  }
                }
              }
            },
          );
          emitOfflineStatusChanged();
        }
      }

      // Pull updates for downloaded packages (and reflect any server edits/status changes).
      const pkgRow = pkgs.find((p) => p.assignmentId === assignmentId);
      if (pkgRow && isOnlineNow()) {
        try {
          const pullRes = await pullFn(assignmentId, pkgRow.etag);
          if (!pullRes.notModified) {
            await applyPullResultToLocalDb({
              db,
              dek,
              userId,
              pullData: pullRes.data,
              now: nowFn(),
            });
            emitOfflineStatusChanged();
          }
        } catch (err) {
          const details = extractErrorDetails(err);
          if (details.status === 401) {
            syncStore.setSyncState({
              status: "PAUSED_AUTH",
              lastError: details.message || "Sign in to continue syncing.",
            });
            outcome = {
              ran: true,
              reason: "PAUSED_AUTH",
              appliedCount,
              conflictCount,
              rejectedCount,
              duplicateCount,
              lastError: details.message,
            };
            return;
          }
          if (details.status === 429) {
            syncStore.setSyncState({
              status: "RATE_LIMITED",
              lastError: details.message || "Sync rate-limited; try again shortly.",
            });
            outcome = {
              ran: true,
              reason: "RATE_LIMITED",
              appliedCount,
              conflictCount,
              rejectedCount,
              duplicateCount,
              lastError: details.message,
            };
            return;
          }
          // 403/404 (e.g. post-completion read window elapsed) skips pull silently without deleting local data.
        }
      }
    }

    if (!isOnlineNow()) {
      outcome = {
        ran: true,
        reason: "OFFLINE",
        appliedCount,
        conflictCount,
        rejectedCount,
        duplicateCount,
      };
      return;
    }

    let openConflictsCount = conflictCount;
    try {
      const openConflicts = await listConflictsFn({ status: "OPEN" });
      openConflictsCount = openConflicts.length;
    } catch {
      // Keep local count if conflict listing fails transiently.
    }

    const finishedAt = nowFn();
    const meta = await getOrCreateSyncMeta(db, userId);
    await db.syncMeta.put({
      ...meta,
      lastSyncedAt: finishedAt,
    });

    syncStore.setSyncState({
      status: "IDLE",
      lastSyncedAt: finishedAt,
      lastError: null,
      openConflictsCount,
    });
    emitOfflineStatusChanged();

    outcome = {
      ran: true,
      reason: "COMPLETED",
      appliedCount,
      conflictCount,
      rejectedCount,
      duplicateCount,
    };
  });

  if (!lockAcquired) {
    return {
      ran: false,
      reason: "LOCK_HELD",
      appliedCount: 0,
      conflictCount: 0,
      rejectedCount: 0,
      duplicateCount: 0,
    };
  }
  return outcome;
}

/**
 * Resolves a single sync conflict on the server and reconciles the matching local
 * encrypted IndexedDB record so counts & local state stay consistent.
 */
export async function resolveConflictAndSyncLocal(params: {
  userId: number;
  conflict: SyncConflictAssessorRead;
  resolution: SyncConflictResolution;
  note?: string | null;
  deps?: SyncEngineDeps;
}): Promise<
  | { ok: true }
  | { ok: false; freshConflictId: number | null; message: string }
> {
  const { userId, conflict, resolution, note, deps } = params;
  const resolveFn = deps?.resolveConflictFn ?? resolveSyncConflict;
  const pullFn = deps?.pullFn ?? pullSyncAssignment;
  const db = getDb(deps);
  const now = getNow(deps);

  const vaultState = deps?.getVaultState
    ? deps.getVaultState()
    : useOfflineVaultStore.getState();

  try {
    const resolved = await resolveFn(conflict.id, { resolution, note });

    if (hasIndexedDb() || deps?.db) {
      // Clear local observation draft if kept server / discarded.
      if (conflict.op_type === "OBSERVATION_APPEND") {
        const obsMatches = await db.offlineObservations
          .where("ownerUserId")
          .equals(userId)
          .and(
            (o) =>
              o.assignmentId === conflict.assignment_id &&
              (o.clientId === conflict.client_id || o.conflictId === conflict.id),
          )
          .toArray();
        for (const o of obsMatches) {
          await db.offlineObservations.delete(o.localId);
        }
      } else if (conflict.criterion_id !== null) {
        const resId = resultRecordId(userId, conflict.assignment_id, conflict.criterion_id);
        const existingLocal = await db.offlineResults.get(resId);
        if (existingLocal) {
          if (resolution === "APPLY_LOCAL_AS_NEW") {
            await db.offlineResults.update(resId, {
              syncState: "SYNCED",
              baseVersion: resolved.server_version_after ?? existingLocal.baseVersion,
              localVersion: resolved.server_version_after ?? existingLocal.localVersion,
              pendingOpType: "RESULT_UPSERT",
              conflictId: null,
              lastError: null,
            });
          } else {
            // Mark SYNCED temporarily (or delete if server had no version) then pull server snapshot.
            const serverHasVersion =
              typeof conflict.server_snapshot?.version === "number";
            if (!serverHasVersion) {
              await db.offlineResults.delete(resId);
            } else {
              await db.offlineResults.update(resId, {
                syncState: "SYNCED",
                conflictId: null,
                lastError: null,
              });
            }
          }
        }
      }

      // Refresh local package & result snapshot if vault is unlocked.
      if (vaultState.status === "UNLOCKED" && vaultState.dek) {
        try {
          const pullRes = await pullFn(conflict.assignment_id, null);
          if (!pullRes.notModified) {
            await applyPullResultToLocalDb({
              db,
              dek: vaultState.dek,
              userId,
              pullData: pullRes.data,
              now,
            });
          }
        } catch {
          // Non-fatal if pull fails (e.g. post-completion window expired); local row already reconciled.
        }
      }
      emitOfflineStatusChanged();
    }

    return { ok: true };
  } catch (err) {
    const details = extractErrorDetails(err);
    if (
      details.status === 409 &&
      details.freshConflictId !== null &&
      conflict.criterion_id !== null &&
      (hasIndexedDb() || deps?.db)
    ) {
      const resId = resultRecordId(userId, conflict.assignment_id, conflict.criterion_id);
      const existing = await db.offlineResults.get(resId);
      if (existing) {
        await db.offlineResults.update(resId, {
          syncState: "CONFLICT",
          conflictId: details.freshConflictId,
          lastError: details.message,
        });
        emitOfflineStatusChanged();
      }
    }
    return {
      ok: false,
      freshConflictId: details.freshConflictId,
      message: details.message,
    };
  }
}

export async function listRejectedLocalItems(
  userId: number,
  deps?: SyncEngineDeps,
): Promise<{
  results: Array<StoredOfflineResultEntry & { assignment_id: number }>;
  observations: StoredOfflineObservationEntry[];
}> {
  if (!hasIndexedDb() && !deps?.db) {
    return { results: [], observations: [] };
  }
  const vaultState = deps?.getVaultState
    ? deps.getVaultState()
    : useOfflineVaultStore.getState();
  if (
    vaultState.status !== "UNLOCKED" ||
    vaultState.activeUserId !== userId ||
    !vaultState.dek
  ) {
    return { results: [], observations: [] };
  }
  const db = getDb(deps);
  const dek = vaultState.dek;

  const [rRows, oRows] = await Promise.all([
    db.offlineResults
      .where("ownerUserId")
      .equals(userId)
      .and((r) => r.syncState === "REJECTED")
      .toArray(),
    db.offlineObservations
      .where("ownerUserId")
      .equals(userId)
      .and((o) => o.syncState === "REJECTED")
      .toArray(),
  ]);

  const results: Array<StoredOfflineResultEntry & { assignment_id: number }> = [];
  for (const r of rRows) {
    const dec = await decryptJsonWithDek<DecryptedResultPayloadShape>(
      dek,
      "offlineResults",
      r.id,
      r.payload,
    );
    const num =
      dec.score === null || dec.score === undefined || dec.score === ""
        ? null
        : Number(dec.score);
    results.push({
      assignment_id: r.assignmentId,
      criterion_id: r.criterionId,
      task_id: r.taskId,
      score: Number.isFinite(num as number) ? num : null,
      outcome: dec.outcome ?? null,
      observation: dec.observation ?? null,
      is_borderline: Boolean(dec.is_borderline ?? dec.isBorderline),
      needs_more_evidence: Boolean(dec.needs_more_evidence ?? dec.needsMoreEvidence),
      client_id: r.clientId,
      device_id: r.deviceId,
      base_version: r.baseVersion,
      local_version: r.localVersion,
      updated_at: r.updatedAt,
      sync_state: r.syncState,
      pending_op_type: r.pendingOpType ?? "RESULT_UPSERT",
      last_error: r.lastError ?? null,
      conflict_id: r.conflictId ?? null,
    });
  }

  const observations: StoredOfflineObservationEntry[] = [];
  for (const o of oRows) {
    const dec = await decryptJsonWithDek<DecryptedObsPayloadShape>(
      dek,
      "offlineObservations",
      o.localId,
      o.payload,
    );
    observations.push({
      local_id: o.localId,
      assignment_id: o.assignmentId,
      task_id: o.taskId,
      criterion_id: o.criterionId,
      text: dec.text,
      client_id: o.clientId,
      device_id: o.deviceId,
      sync_state: o.syncState,
      last_error: o.lastError ?? null,
      conflict_id: o.conflictId ?? null,
      created_at: o.createdAt,
      updated_at: o.updatedAt,
    });
  }

  return { results, observations };
}

export async function discardRejectedLocalItem(params: {
  userId: number;
  kind: "RESULT" | "OBSERVATION";
  assignmentId: number;
  id: string;
  deps?: SyncEngineDeps;
}): Promise<void> {
  const db = getDb(params.deps);
  if (params.kind === "OBSERVATION") {
    await db.offlineObservations.delete(params.id);
  } else {
    const criterionId = Number(params.id);
    await db.offlineResults.delete(
      resultRecordId(params.userId, params.assignmentId, criterionId),
    );
  }
  emitOfflineStatusChanged();
}
