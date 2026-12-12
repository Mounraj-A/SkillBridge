import { createSHA256 } from "hash-wasm";

export const DEFAULT_HASH_SLICE_BYTES = 1024 * 1024; // 1 MB slices -> minimal memory footprint even for 500 MB videos

export interface SliceHashOptions {
  sliceBytes?: number;
  onProgress?: (percent: number) => void;
  signal?: AbortSignal;
}

async function readSliceBytes(slice: Blob): Promise<Uint8Array> {
  if (typeof slice.arrayBuffer === "function") {
    return new Uint8Array(await slice.arrayBuffer());
  }
  if (typeof FileReader !== "undefined") {
    return new Promise<Uint8Array>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
      reader.onerror = () => reject(reader.error ?? new Error("Failed to read blob slice"));
      reader.readAsArrayBuffer(slice);
    });
  }
  return new Uint8Array(await new Response(slice).arrayBuffer());
}

/**
 * Compute lowercase hexadecimal SHA-256 incrementally by slicing a Blob/File.
 * Never buffers the full file in memory and never calls ``crypto.subtle.digest``
 * on the whole blob.
 */
export async function hashBlobInSlices(
  blob: Blob,
  options: SliceHashOptions = {},
): Promise<string> {
  const sliceBytes = Math.max(64 * 1024, options.sliceBytes ?? DEFAULT_HASH_SLICE_BYTES);
  const hasher = await createSHA256();
  hasher.init();

  const total = blob.size;
  if (total === 0) {
    options.onProgress?.(100);
    return hasher.digest("hex");
  }

  let offset = 0;
  let lastReported = -1;
  while (offset < total) {
    if (options.signal?.aborted) {
      throw new DOMException("Hashing aborted", "AbortError");
    }
    const end = Math.min(total, offset + sliceBytes);
    const slice = blob.slice(offset, end);
    const bytes = await readSliceBytes(slice);
    hasher.update(bytes);
    offset = end;

    const pct = Math.min(100, Math.round((offset / total) * 100));
    if (pct !== lastReported) {
      lastReported = pct;
      options.onProgress?.(pct);
    }
  }

  return hasher.digest("hex");
}
