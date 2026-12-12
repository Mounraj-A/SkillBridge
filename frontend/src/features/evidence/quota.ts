export const LOW_STORAGE_RATIO_THRESHOLD = 0.8;
export const LOW_STORAGE_REMAINING_BYTES = 150 * 1024 * 1024; // 150 MB

export interface StorageQuotaInfo {
  supported: boolean;
  usageBytes: number | null;
  quotaBytes: number | null;
  usageRatio: number | null;
  remainingBytes: number | null;
  isLow: boolean;
  persisted: boolean | null;
}

export function computeLowStorageWarning(
  usageBytes: number | null,
  quotaBytes: number | null,
): { usageRatio: number | null; remainingBytes: number | null; isLow: boolean } {
  if (usageBytes === null || quotaBytes === null || quotaBytes <= 0) {
    return { usageRatio: null, remainingBytes: null, isLow: false };
  }
  const usageRatio = Math.min(1, Math.max(0, usageBytes / quotaBytes));
  const remainingBytes = Math.max(0, quotaBytes - usageBytes);
  const isLow =
    usageRatio >= LOW_STORAGE_RATIO_THRESHOLD || remainingBytes < LOW_STORAGE_REMAINING_BYTES;
  return { usageRatio, remainingBytes, isLow };
}

export async function getStorageQuotaInfo(): Promise<StorageQuotaInfo> {
  const storage = typeof navigator !== "undefined" ? navigator.storage : undefined;
  if (!storage || typeof storage.estimate !== "function") {
    return {
      supported: false,
      usageBytes: null,
      quotaBytes: null,
      usageRatio: null,
      remainingBytes: null,
      isLow: false,
      persisted: null,
    };
  }

  let usageBytes: number | null = null;
  let quotaBytes: number | null = null;
  try {
    const est = await storage.estimate();
    usageBytes = typeof est.usage === "number" ? est.usage : null;
    quotaBytes = typeof est.quota === "number" ? est.quota : null;
  } catch {
    usageBytes = null;
    quotaBytes = null;
  }

  let persisted: boolean | null = null;
  if (typeof storage.persisted === "function") {
    try {
      persisted = await storage.persisted();
    } catch {
      persisted = null;
    }
  }

  const computed = computeLowStorageWarning(usageBytes, quotaBytes);
  return {
    supported: true,
    usageBytes,
    quotaBytes,
    ...computed,
    persisted,
  };
}

export async function requestPersistentStorage(): Promise<boolean | null> {
  const storage = typeof navigator !== "undefined" ? navigator.storage : undefined;
  if (!storage || typeof storage.persist !== "function") {
    return null;
  }
  try {
    return await storage.persist();
  } catch {
    return null;
  }
}
