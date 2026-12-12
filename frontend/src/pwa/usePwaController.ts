import { useCallback, useEffect, useRef, useState } from "react";
import { Workbox } from "workbox-window";

import { useOfflineVaultStore } from "../features/offline/useOfflineVaultStore";

export interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

export function shouldRegisterServiceWorker(
  isProd: boolean,
  enableFlag?: string,
): boolean {
  return Boolean(isProd || enableFlag === "true");
}

export function canReloadForUpdate(isAssessmentOpen: boolean): boolean {
  return !isAssessmentOpen;
}

export function usePwaController(options?: {
  reloadFn?: () => void;
  isProd?: boolean;
  enableFlag?: string;
}) {
  const isAssessmentOpen = useOfflineVaultStore((s) => s.isAssessmentOpen);
  const [needRefresh, setNeedRefresh] = useState(false);
  const [installEvent, setInstallEvent] = useState<BeforeInstallPromptEvent | null>(null);
  const wbRef = useRef<Workbox | null>(null);

  useEffect(() => {
    const onBeforeInstall = (e: Event) => {
      e.preventDefault();
      setInstallEvent(e as BeforeInstallPromptEvent);
    };
    window.addEventListener("beforeinstallprompt", onBeforeInstall);
    return () => {
      window.removeEventListener("beforeinstallprompt", onBeforeInstall);
    };
  }, []);

  useEffect(() => {
    const isProd = options?.isProd ?? import.meta.env.PROD;
    const enableFlag =
      options?.enableFlag ??
      (import.meta.env.VITE_ENABLE_SW as string | undefined);

    if (!shouldRegisterServiceWorker(isProd, enableFlag)) return;
    if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return;

    const wb = new Workbox("/sw.js");
    wbRef.current = wb;
    const onWaiting = () => {
      setNeedRefresh(true);
    };
    wb.addEventListener("waiting", onWaiting);
    void wb.register().catch(() => undefined);

    return () => {
      wb.removeEventListener("waiting", onWaiting);
    };
  }, [options?.enableFlag, options?.isProd]);

  const applyUpdate = useCallback(() => {
    // NEVER reload mid-assessment (defer until assessment screen closes).
    if (!canReloadForUpdate(isAssessmentOpen)) {
      return false;
    }
    const doReload = options?.reloadFn ?? (() => window.location.reload());
    if (wbRef.current) {
      wbRef.current.addEventListener("controlling", () => {
        doReload();
      });
      wbRef.current.messageSkipWaiting();
    } else {
      doReload();
    }
    return true;
  }, [isAssessmentOpen, options?.reloadFn]);

  const triggerInstall = useCallback(async () => {
    if (!installEvent) return false;
    await installEvent.prompt();
    const res = await installEvent.userChoice;
    setInstallEvent(null);
    return res.outcome === "accepted";
  }, [installEvent]);

  return {
    needRefresh,
    setNeedRefresh,
    isAssessmentOpen,
    canInstall: installEvent !== null,
    applyUpdate,
    triggerInstall,
  };
}
