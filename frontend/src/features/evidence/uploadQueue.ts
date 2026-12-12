import {
  LOW_DATA_CHANGE_EVENT,
  getLowDataMode,
  setLowDataMode,
} from "../../components/lowDataMode";
import {
  completeEvidenceUpload,
  extractAxiosErrorInfo,
  getAssignmentEvidenceCompleteness,
  getEvidenceItem,
  getUploadSessionStatus,
  initEvidenceUpload,
  replaceEvidenceUpload,
  uploadEvidencePart,
} from "./api";
import {
  DEFAULT_LOW_BANDWIDTH_CHUNK_BYTES,
  DEFAULT_STANDARD_CHUNK_BYTES,
  MAX_CHUNK_BYTES,
  MIN_CHUNK_BYTES,
  normalizeDeclaredMime,
} from "./constants";
import {
  getEvidenceDb,
  getQueueItem,
  isConfirmedServerCompleted,
  listQueueForUser,
  patchQueueItem,
  putQueueItem,
  SkillBridgeEvidenceDB,
} from "./db";
import { createClientUuid } from "./device";
import { computeBlobSha256 } from "./hashClient";
import { hashBlobInSlices } from "./sha256Core";
import { runWithExclusiveQueueLock } from "../offline/uploadCoordinator";
import { useOfflineVaultStore, type VaultStatus } from "../offline/useOfflineVaultStore";
import {
  EncryptedChunkIntegrityError,
  hashEncryptedMediaStreamed,
  readDecryptedMediaSlice,
  storeEncryptedBlobChunks,
} from "./encryptedMediaStore";
import {
  EvidenceCompletenessResponse,
  EvidenceStatusEventPayload,
  EvidenceType,
  GeoCoordinates,
  LocalEvidenceQueueItem,
  QueueStatus,
} from "./types";

export const STANDARD_UPLOAD_CONCURRENCY = 2;
export const LOW_BANDWIDTH_UPLOAD_CONCURRENCY = 1;
const MAX_RETRYABLE_ATTEMPTS = 8;

export type HttpDisposition =
  | { kind: "AUTH_REQUIRED" }
  | { kind: "BLOCKED"; reasonCode: string; message: string }
  | { kind: "PERMANENT_FAILURE"; reasonCode: string; message: string }
  | { kind: "RATE_LIMIT"; retryAfterMs: number | null; message: string }
  | { kind: "RETRYABLE"; message: string };

export function classifyHttpFailure(
  status: number | null,
  code: string | null,
  message: string,
  retryAfterMs: number | null = null,
): HttpDisposition {
  if (status === 401) {
    return { kind: "AUTH_REQUIRED" };
  }
  if (status === 403 || status === 409) {
    return {
      kind: "BLOCKED",
      reasonCode: code ?? (status === 403 ? "FORBIDDEN" : "CONFLICT"),
      message,
    };
  }
  if (status === 413 || status === 415 || status === 422 || status === 400 || status === 404) {
    return {
      kind: "PERMANENT_FAILURE",
      reasonCode: code ?? `HTTP_${status}`,
      message,
    };
  }
  if (status === 429) {
    return {
      kind: "RATE_LIMIT",
      retryAfterMs,
      message,
    };
  }
  return {
    kind: "RETRYABLE",
    message,
  };
}

export function computeBackoffWithJitterMs(
  attempt: number,
  options?: { baseMs?: number; maxMs?: number; randomFn?: () => number },
): number {
  const baseMs = options?.baseMs ?? 1500;
  const maxMs = options?.maxMs ?? 60_000;
  const rng = options?.randomFn ?? Math.random;
  const exp = Math.min(maxMs, baseMs * 2 ** Math.max(0, attempt - 1));
  const jitter = Math.round(exp * 0.3 * rng());
  return Math.min(maxMs, exp + jitter);
}

export function choosePreferredChunkSize(sizeBytes: number, lowBandwidthMode: boolean): number {
  const desired = lowBandwidthMode
    ? DEFAULT_LOW_BANDWIDTH_CHUNK_BYTES
    : DEFAULT_STANDARD_CHUNK_BYTES;
  const minForMaxParts = Math.ceil(sizeBytes / 2048);
  const clamped = Math.max(desired, minForMaxParts, MIN_CHUNK_BYTES);
  return Math.min(MAX_CHUNK_BYTES, clamped);
}

export interface UploadQueueDeps {
  db?: SkillBridgeEvidenceDB;
  getCompleteness?: (assignmentId: number, signal?: AbortSignal) => Promise<EvidenceCompletenessResponse>;
  initUpload?: typeof initEvidenceUpload;
  replaceUpload?: typeof replaceEvidenceUpload;
  getSessionStatus?: typeof getUploadSessionStatus;
  uploadPart?: typeof uploadEvidencePart;
  completeUpload?: typeof completeEvidenceUpload;
  getEvidence?: typeof getEvidenceItem;
  hashBlob?: (blob: Blob, onProgress?: (pct: number) => void, signal?: AbortSignal) => Promise<string>;
  hashPart?: (blob: Blob) => Promise<string>;
  randomFn?: () => number;
  nowFn?: () => number;
  getVaultState?: (userId: number) => { status: VaultStatus; dek: CryptoKey | null };
  chunkEncryptSizeBytes?: number;
}

export interface EnqueueEvidenceInput {
  ownerUserId: number;
  assignmentId: number;
  taskId: number | null;
  criterionId: number;
  criterionCode: string;
  taskTitle: string;
  type: EvidenceType;
  filename: string;
  mime: string;
  durationSec: number | null;
  deviceId: string;
  capturedAt?: string;
  geo?: GeoCoordinates | null;
  replaceEvidenceId?: number | null;
  blob: Blob;
}

export class EvidenceUploadManager {
  private readonly customDb: SkillBridgeEvidenceDB | undefined;
  private readonly deps: Required<Omit<UploadQueueDeps, "db">>;
  private activeUserId: number | null = null;
  private lowBandwidthMode = getLowDataMode();
  private authPaused = false;
  private vaultLocked = false;
  private processPromise: Promise<void> | null = null;
  private processDirty = false;
  private activeControllers = new Map<string, AbortController>();
  private retryTimers = new Map<string, number>();
  private listeners = new Set<() => void>();

  constructor(deps: UploadQueueDeps = {}) {
    this.customDb = deps.db;
    if (typeof window !== "undefined") {
      window.addEventListener(LOW_DATA_CHANGE_EVENT, () => {
        const next = getLowDataMode();
        if (this.lowBandwidthMode !== next) {
          this.lowBandwidthMode = next;
          this.emitChange();
        }
      });
    }
    this.deps = {
      getCompleteness: deps.getCompleteness ?? getAssignmentEvidenceCompleteness,
      initUpload: deps.initUpload ?? initEvidenceUpload,
      replaceUpload: deps.replaceUpload ?? replaceEvidenceUpload,
      getSessionStatus: deps.getSessionStatus ?? getUploadSessionStatus,
      uploadPart: deps.uploadPart ?? uploadEvidencePart,
      completeUpload: deps.completeUpload ?? completeEvidenceUpload,
      getEvidence: deps.getEvidence ?? getEvidenceItem,
      hashBlob:
        deps.hashBlob ??
        ((blob, onProgress, signal) => computeBlobSha256(blob, { onProgress, signal })),
      hashPart: deps.hashPart ?? ((blob) => hashBlobInSlices(blob)),
      randomFn: deps.randomFn ?? Math.random,
      nowFn: deps.nowFn ?? Date.now,
      getVaultState:
        deps.getVaultState ??
        ((uid: number) => {
          const st = useOfflineVaultStore.getState();
          return st.activeUserId === uid
            ? { status: st.status, dek: st.dek }
            : { status: "UNCONFIGURED", dek: null };
        }),
      chunkEncryptSizeBytes: deps.chunkEncryptSizeBytes ?? 2 * 1024 * 1024,
    };
  }

  private get db(): SkillBridgeEvidenceDB {
    return this.customDb ?? getEvidenceDb();
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private emitChange(): void {
    for (const fn of this.listeners) {
      fn();
    }
  }

  isAuthPaused(): boolean {
    return this.authPaused;
  }

  isVaultLocked(): boolean {
    return this.vaultLocked;
  }

  async pauseForVaultLock(): Promise<void> {
    this.vaultLocked = true;
    this.clearAllRetryTimers();
    this.abortAllActive();
    if (this.processPromise) {
      try {
        await this.processPromise;
      } catch {
        // Active abort settles before state cleanup
      }
    }
    if (this.activeUserId !== null) {
      const rows = await listQueueForUser(this.activeUserId, this.db);
      for (const r of rows) {
        if (r.status === "HASHING" || r.status === "UPLOADING") {
          await patchQueueItem(
            r.localId,
            {
              status: "QUEUED",
              lastError: "Vault locked — unlock to continue.",
            },
            this.db,
          );
        }
      }
      this.emitChange();
    }
  }

  resumeAfterVaultUnlock(): void {
    this.vaultLocked = false;
    if (this.activeUserId !== null && !this.authPaused) {
      void this.resumeEligibleForUser(this.activeUserId);
    }
  }

  getLowBandwidthMode(): boolean {
    return this.lowBandwidthMode;
  }

  setLowBandwidthMode(enabled: boolean): void {
    this.lowBandwidthMode = enabled;
    setLowDataMode(enabled);
    this.emitChange();
  }

  setActiveUser(userId: number | null): void {
    const previous = this.activeUserId;
    this.activeUserId = userId;
    if (userId === null) {
      this.abortAllActive();
      this.clearAllRetryTimers();
    } else if (userId !== previous || this.authPaused) {
      this.authPaused = false;
      void this.resumeEligibleForUser(userId);
    }
    this.emitChange();
  }

  async getQueue(userId: number): Promise<LocalEvidenceQueueItem[]> {
    return listQueueForUser(userId, this.db);
  }

  async enqueue(input: EnqueueEvidenceInput): Promise<LocalEvidenceQueueItem> {
    const cleanMime =
      normalizeDeclaredMime(input.type, input.mime) ?? input.mime.split(";", 1)[0].trim().toLowerCase();
    const now = this.deps.nowFn();
    const localId = createClientUuid();
    const vault = this.deps.getVaultState(input.ownerUserId);

    if (vault.status === "LOCKED") {
      throw new Error("Offline vault is locked — unlock with your passphrase to enqueue media.");
    }

    let encryptedAtRest = false;
    let encryptedChunkSize: number | null = null;
    let encryptedTotalChunks: number | null = null;
    let plainBlob: Blob | null = input.blob;

    if (vault.status === "UNLOCKED" && vault.dek) {
      const stored = await storeEncryptedBlobChunks(
        vault.dek,
        localId,
        input.ownerUserId,
        input.blob,
        this.db,
        { chunkSizeBytes: this.deps.chunkEncryptSizeBytes },
      );
      encryptedAtRest = true;
      encryptedChunkSize = stored.chunkSizeBytes;
      encryptedTotalChunks = stored.totalChunks;
      plainBlob = null;
    }

    const item: LocalEvidenceQueueItem = {
      localId,
      ownerUserId: input.ownerUserId,
      assignmentId: input.assignmentId,
      taskId: input.taskId,
      criterionId: input.criterionId,
      criterionCode: input.criterionCode,
      taskTitle: input.taskTitle,
      type: input.type,
      filename: input.filename,
      mime: cleanMime,
      sizeBytes: input.blob.size,
      durationSec: input.durationSec,
      deviceId: input.deviceId,
      capturedAt: input.capturedAt ?? new Date(now).toISOString(),
      geo: input.geo ?? null,
      replaceEvidenceId: input.replaceEvidenceId ?? null,
      blob: plainBlob,
      encryptedAtRest,
      encryptedChunkSize,
      encryptedTotalChunks,
      sha256: null,
      hashProgress: 0,
      sessionId: null,
      evidenceId: null,
      serverChunkSize: null,
      totalParts: null,
      partsDone: [],
      status: "QUEUED",
      serverStatus: null,
      paused: false,
      attemptCount: 0,
      nextRetryAt: null,
      lastError: null,
      failureReason: null,
      createdAt: now,
      updatedAt: now,
    };
    await putQueueItem(item, this.db);
    this.emitChange();
    if (this.activeUserId === input.ownerUserId && !this.authPaused) {
      void this.processNext();
    }
    return item;
  }

  async pauseItem(localId: string): Promise<void> {
    this.clearRetryTimer(localId);
    const ctrl = this.activeControllers.get(localId);
    if (ctrl) {
      ctrl.abort();
      this.activeControllers.delete(localId);
    }
    await patchQueueItem(localId, { paused: true }, this.db);
    this.emitChange();
  }

  async resumeItem(localId: string): Promise<void> {
    this.clearRetryTimer(localId);
    const item = await getQueueItem(localId, this.db);
    if (!item) return;
    if (isConfirmedServerCompleted(item) || item.status === "CANCELLED") return;
    this.authPaused = false;
    await patchQueueItem(
      localId,
      {
        paused: false,
        nextRetryAt: null,
        lastError: null,
        status: item.status === "BLOCKED" || item.status === "PROCESSING_FAILED" ? "QUEUED" : item.status,
      },
      this.db,
    );
    this.emitChange();
    void this.processNext();
  }

  async retryItem(localId: string): Promise<void> {
    this.clearRetryTimer(localId);
    const item = await getQueueItem(localId, this.db);
    if (!item) return;
    this.authPaused = false;
    await patchQueueItem(
      localId,
      {
        paused: false,
        attemptCount: 0,
        nextRetryAt: null,
        lastError: null,
        failureReason: null,
        status: "QUEUED",
      },
      this.db,
    );
    this.emitChange();
    void this.processNext();
  }

  async cancelItem(localId: string): Promise<void> {
    this.clearRetryTimer(localId);
    const ctrl = this.activeControllers.get(localId);
    if (ctrl) {
      ctrl.abort();
      this.activeControllers.delete(localId);
    }
    await patchQueueItem(
      localId,
      { status: "CANCELLED", paused: true, nextRetryAt: null },
      this.db,
    );
    this.emitChange();
  }

  async resumeEligibleForUser(userId: number): Promise<void> {
    if (this.authPaused || this.vaultLocked) return;
    if (typeof navigator !== "undefined" && navigator.onLine === false) return;
    const rows = await listQueueForUser(userId, this.db);
    const now = this.deps.nowFn();
    for (const row of rows) {
      if (this.activeControllers.has(row.localId)) continue;
      if (
        !row.paused &&
        (row.status === "QUEUED" || row.status === "HASHING" || row.status === "UPLOADING")
      ) {
        if (row.status === "HASHING" || row.status === "UPLOADING") {
          await patchQueueItem(row.localId, { status: "QUEUED" }, this.db);
        }
        if (row.nextRetryAt && row.nextRetryAt > now) {
          this.scheduleRetry(row.localId, row.nextRetryAt - now);
        }
      }
    }
    this.emitChange();
    await this.processNext();
  }

  async applyServerStatusEvent(event: EvidenceStatusEventPayload): Promise<void> {
    if (this.activeUserId === null) return;
    const rows = await listQueueForUser(this.activeUserId, this.db);
    let touched = false;
    for (const row of rows) {
      if (row.evidenceId !== event.evidence_id) continue;
      touched = true;
      const mapped = this.mapServerStatusToQueueStatus(event.status);
      await patchQueueItem(
        row.localId,
        {
          status: mapped,
          serverStatus: event.status,
          failureReason: event.reason_code ?? row.failureReason,
          lastError:
            mapped === "UPLOAD_FAILED" || mapped === "PROCESSING_FAILED"
              ? (event.reason_code ?? row.lastError)
              : null,
        },
        this.db,
      );
    }
    if (touched) {
      this.emitChange();
    }
  }

  async pollProcessingItems(): Promise<void> {
    if (this.activeUserId === null) return;
    const rows = await listQueueForUser(this.activeUserId, this.db);
    const processingRows = rows.filter(
      (r) => r.status === "PROCESSING" && r.evidenceId !== null,
    );
    let touched = false;
    for (const row of processingRows) {
      if (!row.evidenceId) continue;
      try {
        const fresh = await this.deps.getEvidence(row.evidenceId);
        const mapped = this.mapServerStatusToQueueStatus(fresh.status);
        if (mapped !== row.status || fresh.status !== row.serverStatus) {
          touched = true;
          await patchQueueItem(
            row.localId,
            {
              status: mapped,
              serverStatus: fresh.status,
              failureReason: fresh.failure_reason,
              lastError: fresh.processing_error ?? fresh.failure_reason,
            },
            this.db,
          );
        }
      } catch {
        // Best-effort polling; retried on next tick
      }
    }
    if (touched) {
      this.emitChange();
    }
  }

  private mapServerStatusToQueueStatus(serverStatus: string): QueueStatus {
    if (serverStatus === "PENDING_VERIFICATION" || serverStatus === "VERIFIED" || serverStatus === "REJECTED" || serverStatus === "ADDITIONAL_EVIDENCE_REQUIRED" || serverStatus === "SUPERSEDED") {
      return "PENDING_VERIFICATION";
    }
    if (serverStatus === "UPLOAD_FAILED") return "UPLOAD_FAILED";
    if (serverStatus === "PROCESSING_FAILED") return "PROCESSING_FAILED";
    if (serverStatus === "UPLOADED" || serverStatus === "PROCESSING") return "PROCESSING";
    return "PROCESSING";
  }

  private clearRetryTimer(localId: string): void {
    const tid = this.retryTimers.get(localId);
    if (tid !== undefined) {
      window.clearTimeout(tid);
      this.retryTimers.delete(localId);
    }
  }

  private clearAllRetryTimers(): void {
    for (const tid of this.retryTimers.values()) {
      window.clearTimeout(tid);
    }
    this.retryTimers.clear();
  }

  private abortAllActive(): void {
    for (const ctrl of this.activeControllers.values()) {
      ctrl.abort();
    }
    this.activeControllers.clear();
  }

  private scheduleRetry(localId: string, delayMs: number): void {
    this.clearRetryTimer(localId);
    const tid = window.setTimeout(() => {
      this.retryTimers.delete(localId);
      void this.processNext();
    }, Math.max(50, delayMs));
    this.retryTimers.set(localId, tid);
  }

  async processNext(): Promise<void> {
    if (this.activeUserId === null || this.authPaused || this.vaultLocked) return;
    if (typeof navigator !== "undefined" && navigator.onLine === false) return;
    if (this.processPromise) {
      this.processDirty = true;
      return this.processPromise;
    }

    this.processPromise = (async () => {
      try {
        await runWithExclusiveQueueLock(async () => {
          do {
            this.processDirty = false;
            while (this.activeUserId !== null && !this.authPaused && !this.vaultLocked) {
              if (typeof navigator !== "undefined" && navigator.onLine === false) break;

              const now = this.deps.nowFn();
              const rows = await listQueueForUser(this.activeUserId, this.db);
              const nextItem = rows.find(
                (r) =>
                  !r.paused &&
                  (r.status === "QUEUED" || r.status === "HASHING" || r.status === "UPLOADING") &&
                  (!r.nextRetryAt || r.nextRetryAt <= now),
              );
              if (!nextItem) break;
              await this.processSingleItem(nextItem.localId);
            }
          } while (
            this.processDirty &&
            this.activeUserId !== null &&
            !this.authPaused &&
            !this.vaultLocked
          );
        });
      } finally {
        this.processPromise = null;
      }
    })();

    return this.processPromise;
  }

  async processSingleItem(localId: string): Promise<void> {
    let item = await getQueueItem(localId, this.db);
    if (!item || item.paused || item.status === "CANCELLED") return;

    let itemDek: CryptoKey | null = null;
    if (item.encryptedAtRest) {
      const vault = this.deps.getVaultState(item.ownerUserId);
      if (vault.status !== "UNLOCKED" || !vault.dek) {
        this.vaultLocked = true;
        await patchQueueItem(
          localId,
          {
            status: "QUEUED",
            lastError: "Unlock to continue.",
          },
          this.db,
        );
        this.emitChange();
        return;
      }
      itemDek = vault.dek;
    } else if (!item.blob) {
      await patchQueueItem(
        localId,
        {
          status: "UPLOAD_FAILED",
          failureReason: "MISSING_LOCAL_BLOB",
          lastError: "Local media blob is no longer available on this device.",
        },
        this.db,
      );
      this.emitChange();
      return;
    }

    const controller = new AbortController();
    this.activeControllers.set(localId, controller);

    try {
      // Step A: Re-read consent flags from completeness endpoint BEFORE every capture start / upload resume.
      const completeness = await this.deps.getCompleteness(item.assignmentId, controller.signal);
      if (!completeness.media_consent_granted) {
        await patchQueueItem(
          localId,
          {
            status: "BLOCKED",
            paused: false,
            lastError: "Worker MEDIA consent is missing or revoked. Item kept safely in queue.",
            failureReason: "MEDIA_CONSENT_REVOKED",
          },
          this.db,
        );
        this.emitChange();
        return;
      }

      // If GPS consent was revoked while queued, scrub geo locally before init.
      const effectiveGeo = completeness.gps_consent_granted ? item.geo : null;
      if (effectiveGeo !== item.geo) {
        await patchQueueItem(localId, { geo: effectiveGeo }, this.db);
      }

      // Step B: Incremental SHA-256 hash inside Web Worker (or chunk-by-chunk decrypted stream) if not yet computed.
      if (!item.sha256) {
        await patchQueueItem(localId, { status: "HASHING", hashProgress: 0 }, this.db);
        this.emitChange();
        const sha =
          item.encryptedAtRest && itemDek
            ? await hashEncryptedMediaStreamed(
                itemDek,
                item,
                this.db,
                (pct) => {
                  void patchQueueItem(localId, { hashProgress: pct }, this.db).then(() =>
                    this.emitChange(),
                  );
                },
                controller.signal,
              )
            : await this.deps.hashBlob(
                item.blob!,
                (pct) => {
                  void patchQueueItem(localId, { hashProgress: pct }, this.db).then(() =>
                    this.emitChange(),
                  );
                },
                controller.signal,
              );
        item = (await patchQueueItem(
          localId,
          { sha256: sha, hashProgress: 100 },
          this.db,
        )) ?? item;
      }

      if (controller.signal.aborted) return;

      // Step C: Initialize upload session ONCE (idempotent across retries — never create 2nd row if sessionId exists).
      let sessionId = item.sessionId;
      let chunkSize = item.serverChunkSize;
      let totalParts = item.totalParts;
      let missingParts: number[] = [];
      let receivedParts = item.partsDone ?? [];

      if (!sessionId) {
        const preferredChunk = choosePreferredChunkSize(item.sizeBytes, this.lowBandwidthMode);
        const computedParts = Math.max(1, Math.ceil(item.sizeBytes / preferredChunk));
        const commonPayload = {
          type: item.type,
          filename: item.filename,
          mime: item.mime,
          size_bytes: item.sizeBytes,
          sha256: item.sha256!,
          chunk_size: preferredChunk,
          total_parts: computedParts,
          device_id: item.deviceId,
          captured_at: item.capturedAt,
          duration_sec: item.durationSec,
          geo: effectiveGeo,
        };

        const initResp = item.replaceEvidenceId
          ? await this.deps.replaceUpload(item.replaceEvidenceId, commonPayload, controller.signal)
          : await this.deps.initUpload(
              {
                assignment_id: item.assignmentId,
                criterion_id: item.criterionId,
                task_id: item.taskId,
                ...commonPayload,
              },
              controller.signal,
            );

        sessionId = initResp.session.session_id;
        chunkSize = initResp.session.chunk_size;
        totalParts = initResp.session.total_parts;
        receivedParts = initResp.session.received_parts;
        missingParts = initResp.session.missing_parts;

        await patchQueueItem(
          localId,
          {
            sessionId,
            evidenceId: initResp.evidence.id,
            serverChunkSize: chunkSize,
            totalParts,
            partsDone: receivedParts,
            status: "UPLOADING",
            serverStatus: initResp.evidence.status,
          },
          this.db,
        );
        this.emitChange();
      } else {
        // Resuming existing session: ALWAYS inspect session-status and upload ONLY missing parts.
        const sessionStatus = await this.deps.getSessionStatus(sessionId, controller.signal);
        chunkSize = sessionStatus.chunk_size;
        totalParts = sessionStatus.total_parts;
        receivedParts = sessionStatus.received_parts;
        missingParts = sessionStatus.missing_parts;

        if (sessionStatus.status === "COMPLETED") {
          const fresh = item.evidenceId ? await this.deps.getEvidence(item.evidenceId, controller.signal) : null;
          const mapped = this.mapServerStatusToQueueStatus(fresh?.status ?? "UPLOADED");
          await patchQueueItem(
            localId,
            {
              status: mapped,
              serverStatus: fresh?.status ?? "UPLOADED",
              partsDone: receivedParts,
            },
            this.db,
          );
          this.emitChange();
          return;
        }

        await patchQueueItem(
          localId,
          {
            serverChunkSize: chunkSize,
            totalParts,
            partsDone: receivedParts,
            status: "UPLOADING",
          },
          this.db,
        );
        this.emitChange();
      }

      // Step D: Upload only missing parts using concurrency limit (2 normal / 1 low-bandwidth).
      const resolvedChunkSize = chunkSize ?? DEFAULT_STANDARD_CHUNK_BYTES;
      const concurrency = this.lowBandwidthMode
        ? LOW_BANDWIDTH_UPLOAD_CONCURRENCY
        : STANDARD_UPLOAD_CONCURRENCY;
      const doneSet = new Set<number>(receivedParts);
      const pendingParts = [...missingParts];

      const workerRun = async () => {
        while (pendingParts.length > 0 && !controller.signal.aborted) {
          const partNum = pendingParts.shift();
          if (partNum === undefined) break;
          const start = (partNum - 1) * resolvedChunkSize;
          const end = Math.min(item!.sizeBytes, start + resolvedChunkSize);
          const partBlob =
            item!.encryptedAtRest && itemDek
              ? await readDecryptedMediaSlice(itemDek, item!, start, end, this.db)
              : item!.blob!.slice(start, end);
          const partSha = await this.deps.hashPart(partBlob);
          const ack = await this.deps.uploadPart({
            sessionId: sessionId!,
            partNumber: partNum,
            blobSlice: partBlob,
            partSha256: partSha,
            signal: controller.signal,
          });
          doneSet.add(partNum);
          for (const rec of ack.received_parts) doneSet.add(rec);
          await patchQueueItem(
            localId,
            { partsDone: Array.from(doneSet).sort((a, b) => a - b) },
            this.db,
          );
          this.emitChange();
        }
      };

      await Promise.all(
        Array.from({ length: Math.min(concurrency, Math.max(1, pendingParts.length)) }, () =>
          workerRun(),
        ),
      );

      if (controller.signal.aborted) return;

      // Step E: Complete upload and verify final SHA-256 matches client hash.
      const completed = await this.deps.completeUpload(sessionId!, controller.signal);
      const expectedSha = item.sha256?.toLowerCase();
      const serverSha = completed.evidence.sha256.toLowerCase();
      if (expectedSha && expectedSha !== serverSha) {
        await patchQueueItem(
          localId,
          {
            status: "UPLOAD_FAILED",
            failureReason: "CHECKSUM_MISMATCH",
            lastError: "Server SHA-256 digest did not match local computed digest.",
          },
          this.db,
        );
        this.emitChange();
        return;
      }

      const mapped = this.mapServerStatusToQueueStatus(completed.evidence.status);
      await patchQueueItem(
        localId,
        {
          evidenceId: completed.evidence.id,
          status: mapped,
          serverStatus: completed.evidence.status,
          partsDone: completed.session.received_parts,
          attemptCount: 0,
          nextRetryAt: null,
          lastError: null,
        },
        this.db,
      );
      this.emitChange();
    } catch (err) {
      if (err instanceof EncryptedChunkIntegrityError) {
        await patchQueueItem(
          localId,
          {
            status: "UPLOAD_FAILED",
            failureReason: "ENCRYPTED_CHUNK_TAMPERED",
            lastError: err.message,
          },
          this.db,
        );
        this.emitChange();
        return;
      }
      const info = extractAxiosErrorInfo(err);
      if (info.isCanceled) {
        return;
      }
      const disposition = classifyHttpFailure(info.status, info.code, info.message, info.retryAfterMs);
      const latest = await getQueueItem(localId, this.db);
      if (!latest || latest.status === "CANCELLED" || latest.paused) {
        return;
      }

      if (disposition.kind === "AUTH_REQUIRED") {
        // 401 after apiClient's single refresh attempt: pause queue and ask user to log in, keeping data.
        this.authPaused = true;
        await patchQueueItem(
          localId,
          {
            status: "QUEUED",
            lastError: "Session expired — sign in again to resume uploads.",
          },
          this.db,
        );
        this.emitChange();
        return;
      }

      if (disposition.kind === "BLOCKED") {
        await patchQueueItem(
          localId,
          {
            status: "BLOCKED",
            failureReason: disposition.reasonCode,
            lastError: disposition.message,
          },
          this.db,
        );
        this.emitChange();
        return;
      }

      if (disposition.kind === "PERMANENT_FAILURE") {
        await patchQueueItem(
          localId,
          {
            status: "UPLOAD_FAILED",
            failureReason: disposition.reasonCode,
            lastError: disposition.message,
          },
          this.db,
        );
        this.emitChange();
        return;
      }

      const nextAttempts = (latest.attemptCount ?? 0) + 1;
      if (nextAttempts > MAX_RETRYABLE_ATTEMPTS) {
        await patchQueueItem(
          localId,
          {
            status: "QUEUED",
            paused: true,
            attemptCount: nextAttempts,
            nextRetryAt: null,
            lastError: `Paused after ${MAX_RETRYABLE_ATTEMPTS} retries: ${disposition.message}`,
          },
          this.db,
        );
        this.emitChange();
        return;
      }

      const delayMs =
        disposition.kind === "RATE_LIMIT" && disposition.retryAfterMs !== null
          ? Math.max(1000, disposition.retryAfterMs)
          : computeBackoffWithJitterMs(nextAttempts, { randomFn: this.deps.randomFn });
      const nextRetryAt = this.deps.nowFn() + delayMs;
      await patchQueueItem(
        localId,
        {
          status: "QUEUED",
          attemptCount: nextAttempts,
          nextRetryAt,
          lastError: disposition.message,
        },
        this.db,
      );
      this.emitChange();
      this.scheduleRetry(localId, delayMs);
    } finally {
      this.activeControllers.delete(localId);
    }
  }
}

export const evidenceUploadManager = new EvidenceUploadManager();
