import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useLowDataMode } from "../../components/lowDataMode";
import { useAuthStore } from "../auth/store";
import { EvidenceSseClient } from "./sseClient";
import { LocalEvidenceQueueItem } from "./types";
import { evidenceUploadManager } from "./uploadQueue";

export function useEvidenceQueueItems(userId: number | null): {
  items: LocalEvidenceQueueItem[];
  lowBandwidthMode: boolean;
  authPaused: boolean;
  loading: boolean;
  refresh: () => void;
} {
  const [items, setItems] = useState<LocalEvidenceQueueItem[]>([]);
  const [loading, setLoading] = useState<boolean>(userId !== null);
  const [lowBandwidthMode, setLowBandwidthMode] = useState<boolean>(() =>
    evidenceUploadManager.getLowBandwidthMode(),
  );
  const [authPaused, setAuthPaused] = useState<boolean>(() =>
    evidenceUploadManager.isAuthPaused(),
  );
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const unsub = evidenceUploadManager.subscribe(() => {
      setLowBandwidthMode(evidenceUploadManager.getLowBandwidthMode());
      setAuthPaused(evidenceUploadManager.isAuthPaused());
      setTick((v) => v + 1);
    });
    return unsub;
  }, []);

  useEffect(() => {
    let active = true;
    if (userId === null) {
      setItems([]);
      setLoading(false);
      return;
    }
    void evidenceUploadManager
      .getQueue(userId)
      .then((rows) => {
        if (active) {
          setItems(rows);
          setLoading(false);
        }
      })
      .catch(() => {
        if (active) {
          setLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, [userId, tick]);

  return {
    items,
    lowBandwidthMode,
    authPaused,
    loading,
    refresh: () => setTick((v) => v + 1),
  };
}

/**
 * Mounts inside AssessorShell so upload resume, online reconnect, and live SSE
 * status updates run seamlessly across all assessor pages (checklist, capture, queue).
 */
export function useAssessorEvidenceRuntime(): { ssePollingFallback: boolean } {
  const user = useAuthStore((s) => s.user);
  const accessToken = useAuthStore((s) => s.accessToken);
  const clearSession = useAuthStore((s) => s.clearSession);
  const queryClient = useQueryClient();
  const { profile } = useLowDataMode();
  const [ssePollingFallback, setSsePollingFallback] = useState(false);
  const sseRef = useRef<EvidenceSseClient | null>(null);
  const initialPollMsRef = useRef<number>(profile.ssePollIntervalMs);
  initialPollMsRef.current = profile.ssePollIntervalMs;

  const assessorUserId =
    user && accessToken && user.role === "ASSESSOR" ? user.id : null;

  useEffect(() => {
    sseRef.current?.setPollIntervalMs(profile.ssePollIntervalMs);
  }, [profile.ssePollIntervalMs]);

  useEffect(() => {
    evidenceUploadManager.setActiveUser(assessorUserId);
    if (assessorUserId === null) {
      return;
    }

    const onOnline = () => {
      void evidenceUploadManager.resumeEligibleForUser(assessorUserId);
    };
    window.addEventListener("online", onOnline);

    const sse = new EvidenceSseClient({
      pollIntervalMs: initialPollMsRef.current,
      onStatusEvent: (event) => {
        void evidenceUploadManager.applyServerStatusEvent(event).then(() => {
          void queryClient.invalidateQueries({
            queryKey: ["assessor", "evidence", event.assignment_id],
          });
          void queryClient.invalidateQueries({
            queryKey: ["assessor", "completeness", event.assignment_id],
          });
        });
      },
      onFallbackPollingChange: (active) => {
        setSsePollingFallback(active);
      },
      onPollTick: async () => {
        await evidenceUploadManager.pollProcessingItems();
        await queryClient.invalidateQueries({ queryKey: ["assessor", "evidence"] });
        await queryClient.invalidateQueries({ queryKey: ["assessor", "completeness"] });
      },
      onAuthError: () => {
        clearSession();
      },
    });
    sseRef.current = sse;
    sse.start();

    return () => {
      window.removeEventListener("online", onOnline);
      sse.stop();
      sseRef.current = null;
      setSsePollingFallback(false);
    };
  }, [assessorUserId, queryClient, clearSession]);

  return { ssePollingFallback };
}
