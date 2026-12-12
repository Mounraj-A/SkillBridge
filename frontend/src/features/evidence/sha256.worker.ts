import { hashBlobInSlices } from "./sha256Core";

export interface HashWorkerRequest {
  id: string;
  blob: Blob;
  sliceBytes?: number;
}

export type HashWorkerResponse =
  | { id: string; type: "progress"; progress: number }
  | { id: string; type: "done"; sha256: string }
  | { id: string; type: "error"; message: string };

self.onmessage = async (event: MessageEvent<HashWorkerRequest>) => {
  const { id, blob, sliceBytes } = event.data;
  try {
    const sha256 = await hashBlobInSlices(blob, {
      sliceBytes,
      onProgress: (progress) => {
        const msg: HashWorkerResponse = { id, type: "progress", progress };
        self.postMessage(msg);
      },
    });
    const done: HashWorkerResponse = { id, type: "done", sha256 };
    self.postMessage(done);
  } catch (err) {
    const errMsg: HashWorkerResponse = {
      id,
      type: "error",
      message: err instanceof Error ? err.message : "SHA-256 worker failed",
    };
    self.postMessage(errMsg);
  }
};
