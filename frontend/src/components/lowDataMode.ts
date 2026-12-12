import { useEffect, useState } from "react";

import { VideoQualityPreset } from "../features/evidence/types";

export const LOW_DATA_STORAGE_KEY = "skillbridge_low_data_mode";
export const LOW_DATA_DISMISSED_KEY = "skillbridge_low_data_dismissed";
export const LOW_DATA_CHANGE_EVENT = "skillbridge:low-data-changed";

export interface NetworkInformationLike {
  effectiveType?: string;
  saveData?: boolean;
  addEventListener?: (type: string, listener: () => void) => void;
  removeEventListener?: (type: string, listener: () => void) => void;
}

export interface LowDataProfile {
  enabled: boolean;
  videoPreset: VideoQualityPreset;
  uploadConcurrency: number;
  uploadChunkBytes: number;
  deferThumbnails: boolean;
  pageSize: number;
  evidenceListLimit: number;
  healthPollIntervalMs: number;
  ssePollIntervalMs: number;
  allowBackgroundPrefetch: boolean;
}

export function getLowDataProfile(enabled: boolean): LowDataProfile {
  return {
    enabled,
    videoPreset: enabled ? "LOW_BANDWIDTH" : "STANDARD",
    uploadConcurrency: enabled ? 1 : 2,
    uploadChunkBytes: enabled ? 256 * 1024 : 1024 * 1024,
    deferThumbnails: enabled,
    pageSize: enabled ? 10 : 20,
    evidenceListLimit: enabled ? 25 : 100,
    healthPollIntervalMs: enabled ? 120_000 : 30_000,
    ssePollIntervalMs: enabled ? 15_000 : 5_000,
    allowBackgroundPrefetch: !enabled,
  };
}

function getNetworkConnection(): NetworkInformationLike | null {
  if (typeof navigator === "undefined") return null;
  const nav = navigator as Navigator & { connection?: NetworkInformationLike };
  return nav.connection ?? null;
}

export function detectSlowConnection(): boolean {
  const conn = getNetworkConnection();
  if (!conn) return false;
  if (conn.saveData === true) return true;
  const eff = (conn.effectiveType ?? "").toLowerCase();
  return eff === "slow-2g" || eff === "2g" || eff === "3g";
}

export function getLowDataMode(): boolean {
  try {
    return typeof localStorage !== "undefined" && localStorage.getItem(LOW_DATA_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

export function isSlowSuggestionDismissed(): boolean {
  try {
    return (
      typeof localStorage !== "undefined" && localStorage.getItem(LOW_DATA_DISMISSED_KEY) === "true"
    );
  } catch {
    return false;
  }
}

function applyLowDataDomAttribute(enabled: boolean): void {
  if (typeof document !== "undefined" && document.documentElement) {
    document.documentElement.dataset.lowData = enabled ? "true" : "false";
  }
}

function emitLowDataChange(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(LOW_DATA_CHANGE_EVENT));
  }
}

export function setLowDataMode(enabled: boolean): void {
  try {
    if (typeof localStorage !== "undefined") {
      localStorage.setItem(LOW_DATA_STORAGE_KEY, enabled ? "true" : "false");
    }
  } catch {
    // Ignore storage quota / restricted private-mode exceptions
  }
  applyLowDataDomAttribute(enabled);
  emitLowDataChange();
}

export function dismissSlowSuggestion(): void {
  try {
    if (typeof localStorage !== "undefined") {
      localStorage.setItem(LOW_DATA_DISMISSED_KEY, "true");
    }
  } catch {
    // Ignore storage errors
  }
  emitLowDataChange();
}

export function useLowDataMode(): {
  lowDataMode: boolean;
  slowConnectionDetected: boolean;
  showSlowSuggestion: boolean;
  profile: LowDataProfile;
  setLowDataMode: (enabled: boolean) => void;
  dismissSuggestion: () => void;
} {
  const [lowDataMode, setLowDataState] = useState<boolean>(() => getLowDataMode());
  const [slowConnectionDetected, setSlowConnectionDetected] = useState<boolean>(() =>
    detectSlowConnection(),
  );
  const [dismissed, setDismissed] = useState<boolean>(() => isSlowSuggestionDismissed());

  useEffect(() => {
    applyLowDataDomAttribute(getLowDataMode());

    const syncFromStorage = () => {
      setLowDataState(getLowDataMode());
      setDismissed(isSlowSuggestionDismissed());
      setSlowConnectionDetected(detectSlowConnection());
    };

    window.addEventListener(LOW_DATA_CHANGE_EVENT, syncFromStorage);
    window.addEventListener("storage", syncFromStorage);
    const conn = getNetworkConnection();
    conn?.addEventListener?.("change", syncFromStorage);

    return () => {
      window.removeEventListener(LOW_DATA_CHANGE_EVENT, syncFromStorage);
      window.removeEventListener("storage", syncFromStorage);
      conn?.removeEventListener?.("change", syncFromStorage);
    };
  }, []);

  const showSlowSuggestion = slowConnectionDetected && !lowDataMode && !dismissed;

  return {
    lowDataMode,
    slowConnectionDetected,
    showSlowSuggestion,
    profile: getLowDataProfile(lowDataMode),
    setLowDataMode,
    dismissSuggestion: dismissSlowSuggestion,
  };
}
