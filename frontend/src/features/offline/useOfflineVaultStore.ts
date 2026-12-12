import { create } from "zustand";

export type VaultStatus = "UNCONFIGURED" | "LOCKED" | "UNLOCKED";

interface OfflineVaultState {
  activeUserId: number | null;
  status: VaultStatus;
  dek: CryptoKey | null;
  failedAttempts: number;
  iterations: number | null;
  isAssessmentOpen: boolean;
  lastActivityAt: number;
  setVaultState: (patch: Partial<OfflineVaultState>) => void;
  setAssessmentOpen: (open: boolean) => void;
  touchActivity: (now?: number) => void;
  resetInMemory: () => void;
}

/**
 * Strictly in-memory vault key & lock state (never persisted to IndexedDB/localStorage).
 */
export const useOfflineVaultStore = create<OfflineVaultState>((set) => ({
  activeUserId: null,
  status: "UNCONFIGURED",
  dek: null,
  failedAttempts: 0,
  iterations: null,
  isAssessmentOpen: false,
  lastActivityAt: Date.now(),
  setVaultState: (patch) => set((state) => ({ ...state, ...patch })),
  setAssessmentOpen: (open) => set({ isAssessmentOpen: open }),
  touchActivity: (now = Date.now()) => set({ lastActivityAt: now }),
  resetInMemory: () =>
    set({
      activeUserId: null,
      status: "UNCONFIGURED",
      dek: null,
      failedAttempts: 0,
      iterations: null,
      isAssessmentOpen: false,
      lastActivityAt: Date.now(),
    }),
}));
