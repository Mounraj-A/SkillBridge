import { createSHA256 } from "hash-wasm";

export class EncryptedChunkIntegrityError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "EncryptedChunkIntegrityError";
  }
}

import {
  decryptMediaChunk,
  ENCRYPTED_MEDIA_CHUNK_BYTES,
  encryptMediaChunk,
} from "../offline/crypto";
import {
  getEvidenceDb,
  getQueueItem,
  SkillBridgeEvidenceDB,
} from "./db";
import { LocalEvidenceQueueItem } from "./types";

async function readBlobSliceBytes(slice: Blob): Promise<Uint8Array> {
  if (typeof slice.arrayBuffer === "function") {
    return new Uint8Array(await slice.arrayBuffer());
  }
  return new Promise<Uint8Array>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
    reader.onerror = () => reject(reader.error ?? new Error("Failed reading blob slice"));
    reader.readAsArrayBuffer(slice);
  });
}

export function mediaChunkRowId(localId: string, chunkIndex: number): string {
  return `${localId}:${chunkIndex}`;
}

/**
 * Stream-encrypt `blob` in bounded chunks (default 2 MB) so even a 500 MB file
 * never loads completely into memory. Each chunk carries a fresh random IV and
 * AAD binding `(localId, chunkIndex, totalChunks)`.
 */
export async function storeEncryptedBlobChunks(
  dek: CryptoKey,
  localId: string,
  ownerUserId: number,
  blob: Blob,
  evDb: SkillBridgeEvidenceDB = getEvidenceDb(),
  options?: { chunkSizeBytes?: number },
): Promise<{ chunkSizeBytes: number; totalChunks: number }> {
  const chunkSizeBytes = Math.max(1024, options?.chunkSizeBytes ?? ENCRYPTED_MEDIA_CHUNK_BYTES);
  const totalChunks = Math.max(1, Math.ceil(blob.size / chunkSizeBytes));

  for (let chunkIndex = 0; chunkIndex < totalChunks; chunkIndex += 1) {
    const start = chunkIndex * chunkSizeBytes;
    const end = Math.min(blob.size, start + chunkSizeBytes);
    const slice = blob.slice(start, end);
    const plainBytes = await readBlobSliceBytes(slice);
    const enc = await encryptMediaChunk(dek, localId, chunkIndex, totalChunks, plainBytes);
    await evDb.encryptedChunks.put({
      id: mediaChunkRowId(localId, chunkIndex),
      localId,
      ownerUserId,
      chunkIndex,
      totalChunks,
      ivB64: enc.ivB64,
      ciphertext: new Uint8Array(enc.ciphertext),
      byteLength: plainBytes.byteLength,
    });
  }

  return { chunkSizeBytes, totalChunks };
}

/**
 * Read and decrypt ONLY the encrypted chunks covering `[startByte, endByte)` one chunk
 * at a time. Rejects missing, swapped, reordered, truncated, or duplicated chunks.
 */
export async function readDecryptedMediaSlice(
  dek: CryptoKey,
  item: Pick<
    LocalEvidenceQueueItem,
    "localId" | "mime" | "sizeBytes" | "encryptedChunkSize" | "encryptedTotalChunks"
  >,
  startByte: number,
  endByte: number,
  evDb: SkillBridgeEvidenceDB = getEvidenceDb(),
): Promise<Blob> {
  const chunkSize = item.encryptedChunkSize ?? ENCRYPTED_MEDIA_CHUNK_BYTES;
  const totalChunks = item.encryptedTotalChunks ?? Math.max(1, Math.ceil(item.sizeBytes / chunkSize));
  if (startByte < 0 || endByte <= startByte || endByte > item.sizeBytes) {
    throw new Error("Invalid decrypted media slice bounds.");
  }

  const startChunk = Math.floor(startByte / chunkSize);
  const endChunk = Math.floor((endByte - 1) / chunkSize);
  const out = new Uint8Array(endByte - startByte);
  let outOffset = 0;

  for (let chunkIndex = startChunk; chunkIndex <= endChunk; chunkIndex += 1) {
    const row = await evDb.encryptedChunks.get(mediaChunkRowId(item.localId, chunkIndex));
    if (!row) {
      throw new EncryptedChunkIntegrityError(
        `Missing encrypted chunk ${chunkIndex} for item ${item.localId}.`,
      );
    }
    if (row.totalChunks !== totalChunks || row.chunkIndex !== chunkIndex) {
      throw new EncryptedChunkIntegrityError(
        `Encrypted chunk metadata mismatch at index ${chunkIndex} for item ${item.localId}.`,
      );
    }
    let plain: Uint8Array;
    try {
      plain = await decryptMediaChunk(
        dek,
        item.localId,
        chunkIndex,
        totalChunks,
        row.ivB64,
        row.ciphertext,
      );
    } catch (err) {
      throw new EncryptedChunkIntegrityError(
        err instanceof Error ? err.message : `Chunk ${chunkIndex} failed integrity verification.`,
      );
    }
    if (plain.byteLength !== row.byteLength) {
      throw new EncryptedChunkIntegrityError(
        `Encrypted chunk byte length mismatch at ${chunkIndex}.`,
      );
    }

    const chunkStartByte = chunkIndex * chunkSize;
    const copyFrom = Math.max(0, startByte - chunkStartByte);
    const copyTo = Math.min(plain.byteLength, endByte - chunkStartByte);
    if (copyTo > copyFrom) {
      const slice = plain.subarray(copyFrom, copyTo);
      out.set(slice, outOffset);
      outOffset += slice.byteLength;
    }
  }

  if (outOffset !== out.byteLength) {
    throw new Error(`Truncated encrypted media stream for ${item.localId}.`);
  }
  return new Blob([out], { type: item.mime });
}

/**
 * Stream-hash encrypted chunks one chunk at a time without loading the full media
 * file into memory. Verifies every chunk's GCM authentication tag & index/total order.
 */
export async function hashEncryptedMediaStreamed(
  dek: CryptoKey,
  item: Pick<
    LocalEvidenceQueueItem,
    "localId" | "sizeBytes" | "encryptedChunkSize" | "encryptedTotalChunks"
  >,
  evDb: SkillBridgeEvidenceDB = getEvidenceDb(),
  onProgress?: (pct: number) => void,
  signal?: AbortSignal,
): Promise<string> {
  const chunkSize = item.encryptedChunkSize ?? ENCRYPTED_MEDIA_CHUNK_BYTES;
  const totalChunks = item.encryptedTotalChunks ?? Math.max(1, Math.ceil(item.sizeBytes / chunkSize));
  const hasher = await createSHA256();
  hasher.init();

  let bytesRead = 0;
  for (let chunkIndex = 0; chunkIndex < totalChunks; chunkIndex += 1) {
    if (signal?.aborted) {
      throw new DOMException("Hashing aborted", "AbortError");
    }
    const row = await evDb.encryptedChunks.get(mediaChunkRowId(item.localId, chunkIndex));
    if (!row) {
      throw new EncryptedChunkIntegrityError(
        `Missing encrypted chunk ${chunkIndex} for ${item.localId}.`,
      );
    }
    if (row.totalChunks !== totalChunks || row.chunkIndex !== chunkIndex) {
      throw new EncryptedChunkIntegrityError(
        `Encrypted chunk order/count mismatch at ${chunkIndex}.`,
      );
    }
    let plain: Uint8Array;
    try {
      plain = await decryptMediaChunk(
        dek,
        item.localId,
        chunkIndex,
        totalChunks,
        row.ivB64,
        row.ciphertext,
      );
    } catch (err) {
      throw new EncryptedChunkIntegrityError(
        err instanceof Error ? err.message : `Chunk ${chunkIndex} failed integrity verification.`,
      );
    }
    hasher.update(plain);
    bytesRead += plain.byteLength;
    if (onProgress && item.sizeBytes > 0) {
      onProgress(Math.min(100, Math.round((bytesRead / item.sizeBytes) * 100)));
    }
  }

  if (bytesRead !== item.sizeBytes) {
    throw new EncryptedChunkIntegrityError(
      `Encrypted media size mismatch (${bytesRead} vs ${item.sizeBytes}).`,
    );
  }
  return hasher.digest("hex");
}

/**
 * Migrate any legacy pre-P21 unencrypted queue items (`blob !== null && !encryptedAtRest`)
 * by streaming into `encryptedChunks` and then atomically scrubbing `blob = null` in
 * the same Dexie transaction. Safe if interrupted mid-way before commit.
 */
export async function migrateLegacyQueueItemsForUser(
  userId: number,
  dek: CryptoKey,
  evDb: SkillBridgeEvidenceDB = getEvidenceDb(),
  options?: { chunkSizeBytes?: number },
): Promise<number> {
  const rawRows = await evDb.queue.where("ownerUserId").equals(userId).toArray();
  const legacyRows = rawRows.filter((r) => !r.encryptedAtRest && r.blob !== null);
  let migrated = 0;

  for (const raw of legacyRows) {
    const item = await getQueueItem(raw.localId, evDb);
    if (!item || item.encryptedAtRest || !item.blob) continue;

    const { chunkSizeBytes, totalChunks } = await storeEncryptedBlobChunks(
      dek,
      item.localId,
      userId,
      item.blob,
      evDb,
      options,
    );

    await evDb.transaction("rw", evDb.queue, evDb.encryptedChunks, async () => {
      const chunkCount = await evDb.encryptedChunks
        .where("localId")
        .equals(item.localId)
        .count();
      if (chunkCount !== totalChunks) {
        throw new Error(`Chunk verification failed during migration of ${item.localId}.`);
      }
      await evDb.queue.update(item.localId, {
        blob: null,
        encryptedAtRest: true,
        encryptedChunkSize: chunkSizeBytes,
        encryptedTotalChunks: totalChunks,
        updatedAt: Date.now(),
      });
    });
    migrated += 1;
  }

  return migrated;
}
