import { useCallback, useEffect, useRef, useState } from "react";

import { getEvidenceStreamUrl } from "./api";

export const MAX_PLAYBACK_URL_RETRIES = 3;
const BACKOFF_MS = [400, 1200, 2800] as const;

export interface PlaybackResumeSnapshot {
  currentTime: number;
  wasPlaying: boolean;
}

export interface UseResilientPlaybackUrlResult {
  url: string | null;
  mime: string | null;
  loading: boolean;
  retrying: boolean;
  retryAttempt: number;
  error: string | null;
  resumeSnapshot: PlaybackResumeSnapshot | null;
  clearResumeSnapshot: () => void;
  handlePlaybackError: (snapshot?: PlaybackResumeSnapshot) => void;
  retryNow: (snapshot?: PlaybackResumeSnapshot) => void;
}

export function useResilientPlaybackUrl(
  evidenceId: number | null,
  enabled: boolean,
  variant: "playback" | "original" = "playback",
): UseResilientPlaybackUrlResult {
  const [url, setUrl] = useState<string | null>(null);
  const [mime, setMime] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [retryAttempt, setRetryAttempt] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [resumeSnapshot, setResumeSnapshot] = useState<PlaybackResumeSnapshot | null>(null);

  const retryCountRef = useRef(0);
  const timerRef = useRef<number | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
    };
  }, []);

  const fetchFresh = useCallback(
    async (isRetry: boolean) => {
      if (!evidenceId || !enabled) return;
      if (isRetry) {
        setRetrying(true);
      } else {
        setLoading(true);
      }
      setError(null);
      try {
        const res = await getEvidenceStreamUrl(evidenceId, variant, 0);
        if (!mountedRef.current) return;
        setUrl(res.url);
        setMime(res.mime);
        setLoading(false);
        setRetrying(false);
      } catch (err) {
        if (!mountedRef.current) return;
        const msg = err instanceof Error ? err.message : "Failed to load media URL";
        setError(msg);
        setLoading(false);
        setRetrying(false);
      }
    },
    [evidenceId, enabled, variant],
  );

  useEffect(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    retryCountRef.current = 0;
    setRetryAttempt(0);
    setUrl(null);
    setMime(null);
    setError(null);
    setResumeSnapshot(null);

    if (evidenceId && enabled) {
      void fetchFresh(false);
    }
  }, [evidenceId, enabled, variant, fetchFresh]);

  const handlePlaybackError = useCallback(
    (snapshot?: PlaybackResumeSnapshot) => {
      if (!evidenceId || !enabled) return;
      if (snapshot) {
        setResumeSnapshot(snapshot);
      }
      if (retryCountRef.current >= MAX_PLAYBACK_URL_RETRIES) {
        setRetrying(false);
        setError(
          "Playback link could not be refreshed after 3 attempts. Click Retry playback to try again.",
        );
        return;
      }

      const attemptIdx = retryCountRef.current;
      retryCountRef.current += 1;
      setRetryAttempt(retryCountRef.current);
      setRetrying(true);
      setError(null);

      const delay = BACKOFF_MS[Math.min(attemptIdx, BACKOFF_MS.length - 1)];
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
      timerRef.current = window.setTimeout(() => {
        void fetchFresh(true);
      }, delay);
    },
    [evidenceId, enabled, fetchFresh],
  );

  const retryNow = useCallback(
    (snapshot?: PlaybackResumeSnapshot) => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      if (snapshot) {
        setResumeSnapshot(snapshot);
      }
      retryCountRef.current = 0;
      setRetryAttempt(0);
      void fetchFresh(false);
    },
    [fetchFresh],
  );

  const clearResumeSnapshot = useCallback(() => {
    setResumeSnapshot(null);
  }, []);

  return {
    url,
    mime,
    loading,
    retrying,
    retryAttempt,
    error,
    resumeSnapshot,
    clearResumeSnapshot,
    handlePlaybackError,
    retryNow,
  };
}
