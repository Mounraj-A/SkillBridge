/**
 * P21 WebCrypto utilities:
 * - Adaptive PBKDF2-SHA256 calibration (min 210,000 iterations, targeting ~250-500 ms)
 * - Random 256-bit AES-GCM Data Encryption Key (DEK) wrapped by PIN/passphrase KEK
 * - Random per-user 32-byte verifier (no fixed check string)
 * - Fresh 12-byte random IV + Associated Authenticated Data (table:recordId) per record
 */

export const MIN_PASSPHRASE_LENGTH = 6;
export const MIN_PBKDF2_ITERATIONS = 210_000;
export const TARGET_PBKDF2_MIN_MS = 250;
export const TARGET_PBKDF2_MAX_MS = 500;
export const DEFAULT_TARGET_PBKDF2_MS = 320;
export const MAX_PBKDF2_ITERATIONS = 1_500_000;
export const MAX_PIN_ATTEMPTS = 5;
export const DEFAULT_INACTIVITY_LOCK_MS = 5 * 60 * 1000;
export const GCM_IV_BYTES = 12;

export interface EncryptedEnvelope {
  ivB64: string;
  ciphertextB64: string;
}

export interface VerifierEnvelope {
  verifierIvB64: string;
  verifierCiphertextB64: string;
  verifierHashB64: string;
}

function getCryptoApi(): Crypto {
  const c = globalThis.crypto;
  if (!c || !c.subtle || typeof c.getRandomValues !== "function") {
    throw new Error("WebCrypto API is unavailable in this browser context.");
  }
  return c;
}

const textEncoder = new TextEncoder();
const textDecoder = new TextDecoder();

export function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

export function base64ToBytes(b64: string): Uint8Array {
  const binary = atob(b64);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    out[i] = binary.charCodeAt(i);
  }
  return out;
}

function toArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return copy.buffer;
}

export function validatePassphrase(passphrase: string): string | null {
  if (!passphrase || passphrase.length < MIN_PASSPHRASE_LENGTH) {
    return `Passphrase must be at least ${MIN_PASSPHRASE_LENGTH} characters.`;
  }
  return null;
}

function buildAad(table: string, recordId: string): ArrayBuffer {
  return toArrayBuffer(textEncoder.encode(`${table}:${recordId}`));
}

export function randomSalt(length = 16): Uint8Array {
  return getCryptoApi().getRandomValues(new Uint8Array(length));
}

async function importPbkdf2BaseKey(passphrase: string): Promise<CryptoKey> {
  const c = getCryptoApi();
  return c.subtle.importKey(
    "raw",
    toArrayBuffer(textEncoder.encode(passphrase)),
    { name: "PBKDF2" },
    false,
    ["deriveBits", "deriveKey"],
  );
}

/**
 * Measure PBKDF2 speed on this device starting at MIN_PBKDF2_ITERATIONS (210,000)
 * and scale toward ~250-500 ms target. Always enforces >= MIN_PBKDF2_ITERATIONS.
 */
export async function calibratePbkdf2Iterations(
  passphrase: string,
  salt: Uint8Array,
  options?: { targetMs?: number; nowFn?: () => number },
): Promise<{ iterations: number; measuredMs: number }> {
  const c = getCryptoApi();
  const nowFn = options?.nowFn ?? (() => performance.now());
  const targetMs = options?.targetMs ?? DEFAULT_TARGET_PBKDF2_MS;
  const baseKey = await importPbkdf2BaseKey(passphrase);

  const t0 = nowFn();
  await c.subtle.deriveBits(
    {
      name: "PBKDF2",
      hash: "SHA-256",
      salt: toArrayBuffer(salt),
      iterations: MIN_PBKDF2_ITERATIONS,
    },
    baseKey,
    256,
  );
  const elapsedMs = Math.max(0.1, nowFn() - t0);

  if (elapsedMs >= TARGET_PBKDF2_MIN_MS) {
    return { iterations: MIN_PBKDF2_ITERATIONS, measuredMs: elapsedMs };
  }

  const scaled = Math.round(MIN_PBKDF2_ITERATIONS * (targetMs / elapsedMs));
  const iterations = Math.max(
    MIN_PBKDF2_ITERATIONS,
    Math.min(MAX_PBKDF2_ITERATIONS, scaled),
  );
  return { iterations, measuredMs: elapsedMs };
}

export async function deriveKek(
  passphrase: string,
  salt: Uint8Array,
  iterations: number,
): Promise<CryptoKey> {
  if (iterations < MIN_PBKDF2_ITERATIONS) {
    throw new Error(`PBKDF2 iterations must be >= ${MIN_PBKDF2_ITERATIONS}.`);
  }
  const c = getCryptoApi();
  const baseKey = await importPbkdf2BaseKey(passphrase);
  return c.subtle.deriveKey(
    {
      name: "PBKDF2",
      hash: "SHA-256",
      salt: toArrayBuffer(salt),
      iterations,
    },
    baseKey,
    { name: "AES-GCM", length: 256 },
    false,
    ["wrapKey", "unwrapKey"],
  );
}

export async function generateDek(extractable = true): Promise<CryptoKey> {
  const c = getCryptoApi();
  return c.subtle.generateKey(
    { name: "AES-GCM", length: 256 },
    extractable,
    ["encrypt", "decrypt"],
  );
}

export async function wrapDekWithKek(
  dek: CryptoKey,
  kek: CryptoKey,
  userId: number,
): Promise<{ wrapIvB64: string; wrappedDekB64: string }> {
  const c = getCryptoApi();
  const wrapIv = c.getRandomValues(new Uint8Array(GCM_IV_BYTES));
  const wrapped = await c.subtle.wrapKey("raw", dek, kek, {
    name: "AES-GCM",
    iv: toArrayBuffer(wrapIv),
    additionalData: buildAad("vaultMeta", `${userId}:dek`),
  });
  return {
    wrapIvB64: bytesToBase64(wrapIv),
    wrappedDekB64: bytesToBase64(new Uint8Array(wrapped)),
  };
}

export async function unwrapDekWithKek(
  wrappedDekB64: string,
  wrapIvB64: string,
  kek: CryptoKey,
  userId: number,
  extractable = false,
): Promise<CryptoKey> {
  const c = getCryptoApi();
  return c.subtle.unwrapKey(
    "raw",
    toArrayBuffer(base64ToBytes(wrappedDekB64)),
    kek,
    {
      name: "AES-GCM",
      iv: toArrayBuffer(base64ToBytes(wrapIvB64)),
      additionalData: buildAad("vaultMeta", `${userId}:dek`),
    },
    { name: "AES-GCM", length: 256 },
    extractable,
    ["encrypt", "decrypt"],
  );
}

export async function createVerifierEnvelope(
  dek: CryptoKey,
  userId: number,
): Promise<VerifierEnvelope> {
  const c = getCryptoApi();
  const randomVerifier = c.getRandomValues(new Uint8Array(32));
  const digest = await c.subtle.digest("SHA-256", toArrayBuffer(randomVerifier));
  const verifierIv = c.getRandomValues(new Uint8Array(GCM_IV_BYTES));
  const ct = await c.subtle.encrypt(
    {
      name: "AES-GCM",
      iv: toArrayBuffer(verifierIv),
      additionalData: buildAad("vaultMeta", `${userId}:verifier`),
    },
    dek,
    toArrayBuffer(randomVerifier),
  );
  return {
    verifierIvB64: bytesToBase64(verifierIv),
    verifierCiphertextB64: bytesToBase64(new Uint8Array(ct)),
    verifierHashB64: bytesToBase64(new Uint8Array(digest)),
  };
}

export async function verifyDekVerifier(
  dek: CryptoKey,
  userId: number,
  env: VerifierEnvelope,
): Promise<void> {
  const c = getCryptoApi();
  const plainBuf = await c.subtle.decrypt(
    {
      name: "AES-GCM",
      iv: toArrayBuffer(base64ToBytes(env.verifierIvB64)),
      additionalData: buildAad("vaultMeta", `${userId}:verifier`),
    },
    dek,
    toArrayBuffer(base64ToBytes(env.verifierCiphertextB64)),
  );
  const digest = await c.subtle.digest("SHA-256", plainBuf);
  const actualHash = bytesToBase64(new Uint8Array(digest));
  if (actualHash !== env.verifierHashB64) {
    throw new Error("Verifier mismatch.");
  }
}

export async function encryptJsonWithDek<T>(
  dek: CryptoKey,
  table: string,
  recordId: string,
  value: T,
): Promise<EncryptedEnvelope> {
  const c = getCryptoApi();
  const iv = c.getRandomValues(new Uint8Array(GCM_IV_BYTES));
  const plaintext = textEncoder.encode(JSON.stringify(value));
  const ciphertext = await c.subtle.encrypt(
    {
      name: "AES-GCM",
      iv: toArrayBuffer(iv),
      additionalData: buildAad(table, recordId),
    },
    dek,
    toArrayBuffer(plaintext),
  );
  return {
    ivB64: bytesToBase64(iv),
    ciphertextB64: bytesToBase64(new Uint8Array(ciphertext)),
  };
}

export async function decryptJsonWithDek<T>(
  dek: CryptoKey,
  table: string,
  recordId: string,
  envelope: EncryptedEnvelope,
): Promise<T> {
  const c = getCryptoApi();
  const plainBuf = await c.subtle.decrypt(
    {
      name: "AES-GCM",
      iv: toArrayBuffer(base64ToBytes(envelope.ivB64)),
      additionalData: buildAad(table, recordId),
    },
    dek,
    toArrayBuffer(base64ToBytes(envelope.ciphertextB64)),
  );
  return JSON.parse(textDecoder.decode(plainBuf)) as T;
}

export const ENCRYPTED_MEDIA_CHUNK_BYTES = 2 * 1024 * 1024; // 2 MB

export function buildMediaChunkAad(
  localId: string,
  chunkIndex: number,
  totalChunks: number,
): ArrayBuffer {
  return buildAad("encryptedChunks", `${localId}:${chunkIndex}/${totalChunks}`);
}

export async function encryptMediaChunk(
  dek: CryptoKey,
  localId: string,
  chunkIndex: number,
  totalChunks: number,
  plainBytes: Uint8Array,
): Promise<{ ivB64: string; ciphertext: Uint8Array }> {
  const c = getCryptoApi();
  const iv = c.getRandomValues(new Uint8Array(GCM_IV_BYTES));
  const ctBuf = await c.subtle.encrypt(
    {
      name: "AES-GCM",
      iv: toArrayBuffer(iv),
      additionalData: buildMediaChunkAad(localId, chunkIndex, totalChunks),
    },
    dek,
    toArrayBuffer(plainBytes),
  );
  return {
    ivB64: bytesToBase64(iv),
    ciphertext: new Uint8Array(ctBuf),
  };
}

export async function decryptMediaChunk(
  dek: CryptoKey,
  localId: string,
  chunkIndex: number,
  totalChunks: number,
  ivB64: string,
  ciphertext: Uint8Array | ArrayBuffer,
): Promise<Uint8Array> {
  const c = getCryptoApi();
  const cipherBytes = ciphertext instanceof Uint8Array ? ciphertext : new Uint8Array(ciphertext);
  const plainBuf = await c.subtle.decrypt(
    {
      name: "AES-GCM",
      iv: toArrayBuffer(base64ToBytes(ivB64)),
      additionalData: buildMediaChunkAad(localId, chunkIndex, totalChunks),
    },
    dek,
    toArrayBuffer(cipherBytes),
  );
  return new Uint8Array(plainBuf);
}
