import { createClientUuid } from "./device";
import { hashBlobInSlices, SliceHashOptions } from "./sha256Core";
import type { HashWorkerRequest, HashWorkerResponse } from "./sha256.worker";

/**
 * Compute a Blob/File SHA-256 hash in a dedicated Web Worker using incremental slicing.
 * Falls back cleanly to slice-streaming on the main thread when ``Worker`` is unavailable
 * (e.g. non-worker jsdom environments).
 */
export async function computeBlobSha256(
  blob: Blob,
  options: SliceHashOptions = {},
): Promise<string> {
  if (typeof Worker === "undefined") {
    return hashBlobInSlices(blob, options);
  }

  return new Promise<string>((resolve, reject) => {
    let settled = false;
    const id = createClientUuid();
    let worker: Worker;

    try {
      worker = new Worker(new URL("./sha256.worker.ts", import.meta.url), {
        type: "module",
      });
    } catch {
      void hashBlobInSlices(blob, options).then(resolve, reject);
      return;
    }

    const cleanup = () => {
      options.signal?.removeEventListener("abort", onAbort);
      worker.terminate();
    };

    const onAbort = () => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new DOMException("Hashing aborted", "AbortError"));
    };

    if (options.signal?.aborted) {
      cleanup();
      reject(new DOMException("Hashing aborted", "AbortError"));
      return;
    }
    options.signal?.addEventListener("abort", onAbort, { once: true });

    worker.onmessage = (event: MessageEvent<HashWorkerResponse>) => {
      const payload = event.data;
      if (!payload || payload.id !== id) return;
      if (payload.type === "progress") {
        options.onProgress?.(payload.progress);
      } else if (payload.type === "done") {
        if (settled) return;
        settled = true;
        cleanup();
        resolve(payload.sha256);
      } else if (payload.type === "error") {
        if (settled) return;
        settled = true;
        cleanup();
        reject(new Error(payload.message));
      }
    };

    worker.onerror = (ev) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error(ev.message || "SHA-256 Web Worker crashed"));
    };

    const req: HashWorkerRequest = {
      id,
      blob,
      sliceBytes: options.sliceBytes,
    };
    worker.postMessage(req);
  });
}
