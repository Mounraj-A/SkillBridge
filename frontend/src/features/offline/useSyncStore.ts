import { create } from "zustand";

export type SyncLoopStatus =
  | "IDLE"
  | "SYNCING"
  | "PAUSED_LOCKED"
  | "PAUSED_AUTH"
  | "RATE_LIMITED"
  | "ERROR";

interface SyncState {
  status: SyncLoopStatus;
  lastSyncedAt: number | null;
  lastError: string | null;
  openConflictsCount: number;
  setSyncState: (patch: Partial<SyncState>) => void;
  resetSyncState: () => void;
}

export const useSyncStore = create<SyncState>((set) => ({
  status: "IDLE",
  lastSyncedAt: null,
  lastError: null,
  openConflictsCount: 0,
  setSyncState: (patch) => set((state) => ({ ...state, ...patch })),
  resetSyncState: () =>
    set({
      status: "IDLE",
      lastSyncedAt: null,
      lastError: null,
      openConflictsCount: 0,
    }),
}));
