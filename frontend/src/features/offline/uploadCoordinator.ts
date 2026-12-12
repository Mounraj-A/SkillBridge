/**
 * Cross-tab coordination for P21 offline vault & upload queue:
 * - BroadcastChannel synchronises explicit LOCK and WIPE commands across tabs.
 * - Web Locks API ensures only ONE tab executes queued evidence uploads at a time.
 */

export const OFFLINE_CHANNEL_NAME = "skillbridge_offline_control";
export const UPLOAD_QUEUE_LOCK_NAME = "skillbridge_upload_queue";
export const SYNC_LOOP_LOCK_NAME = "skillbridge_sync_loop";

export type OfflineControlMessage =
  | { type: "LOCK"; userId: number }
  | { type: "WIPE"; userId: number };

export function broadcastOfflineControl(message: OfflineControlMessage): void {
  if (typeof BroadcastChannel === "undefined") return;
  try {
    const ch = new BroadcastChannel(OFFLINE_CHANNEL_NAME);
    ch.postMessage(message);
    ch.close();
  } catch {
    // Best-effort cross-tab broadcast
  }
}

export function subscribeOfflineControl(
  handler: (msg: OfflineControlMessage) => void,
): () => void {
  if (typeof BroadcastChannel === "undefined") {
    return () => undefined;
  }
  const ch = new BroadcastChannel(OFFLINE_CHANNEL_NAME);
  const onMsg = (ev: MessageEvent<unknown>) => {
    const data = ev.data;
    if (
      data &&
      typeof data === "object" &&
      ("type" in data) &&
      (data.type === "LOCK" || data.type === "WIPE") &&
      typeof (data as { userId?: unknown }).userId === "number"
    ) {
      handler(data as OfflineControlMessage);
    }
  };
  ch.addEventListener("message", onMsg);
  return () => {
    ch.removeEventListener("message", onMsg);
    ch.close();
  };
}

let inMemoryQueueBusy = false;
let inMemorySyncBusy = false;

async function runWithExclusiveLock(
  lockName: string,
  getBusy: () => boolean,
  setBusy: (val: boolean) => void,
  fn: () => Promise<void>,
): Promise<boolean> {
  const navLocks =
    typeof navigator !== "undefined" ? navigator.locks : undefined;
  if (navLocks && typeof navLocks.request === "function") {
    let executed = false;
    await navLocks.request(lockName, { ifAvailable: true }, async (lock) => {
      if (!lock) {
        executed = false;
        return;
      }
      executed = true;
      await fn();
    });
    return executed;
  }

  if (getBusy()) {
    return false;
  }
  setBusy(true);
  try {
    await fn();
    return true;
  } finally {
    setBusy(false);
  }
}

/**
 * Execute `fn` only if this tab acquires the exclusive upload queue Web Lock
 * (or in-process fallback when Web Locks API is absent). Returns true if ran.
 */
export async function runWithExclusiveQueueLock(
  fn: () => Promise<void>,
): Promise<boolean> {
  return runWithExclusiveLock(
    UPLOAD_QUEUE_LOCK_NAME,
    () => inMemoryQueueBusy,
    (v) => {
      inMemoryQueueBusy = v;
    },
    fn,
  );
}

/**
 * Execute `fn` only if this tab acquires the exclusive P22 sync loop Web Lock.
 */
export async function runWithExclusiveSyncLock(
  fn: () => Promise<void>,
): Promise<boolean> {
  return runWithExclusiveLock(
    SYNC_LOOP_LOCK_NAME,
    () => inMemorySyncBusy,
    (v) => {
      inMemorySyncBusy = v;
    },
    fn,
  );
}
