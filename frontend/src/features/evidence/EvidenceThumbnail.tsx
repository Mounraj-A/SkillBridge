import { Eye, FileAudio, FileText, Image as ImageIcon, Loader2, Video } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useLowDataMode } from "../../components/lowDataMode";
import { getEvidenceStreamUrl } from "./api";
import { EvidenceType } from "./types";

interface EvidenceThumbnailProps {
  evidenceId: number;
  type: EvidenceType;
  thumbnailCount: number;
  status: string;
}

export function EvidenceThumbnail({
  evidenceId,
  type,
  thumbnailCount,
  status,
}: EvidenceThumbnailProps) {
  const { t } = useTranslation();
  const { profile } = useLowDataMode();
  const [thumbUrl, setThumbUrl] = useState<string | null>(null);
  const [expiresAtMs, setExpiresAtMs] = useState<number>(0);
  const [loading, setLoading] = useState(false);
  const [retried, setRetried] = useState(false);
  const [manualLoad, setManualLoad] = useState(false);
  const [isVisible, setIsVisible] = useState(() => typeof IntersectionObserver === "undefined");
  const containerRef = useRef<HTMLDivElement | null>(null);

  const canFetchThumbnail =
    thumbnailCount > 0 &&
    !["UPLOAD_FAILED", "UPLOADING", "UPLOADED", "PROCESSING", "PROCESSING_FAILED"].includes(
      status,
    );
  const deferredByLowData = profile.deferThumbnails && !manualLoad;

  useEffect(() => {
    setManualLoad(false);
  }, [evidenceId]);

  useEffect(() => {
    if (deferredByLowData || isVisible || !canFetchThumbnail) return;
    const node = containerRef.current;
    if (!node || typeof IntersectionObserver === "undefined") {
      setIsVisible(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setIsVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: "120px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [deferredByLowData, isVisible, canFetchThumbnail]);

  useEffect(() => {
    setRetried(false);
    if (deferredByLowData || !canFetchThumbnail || !isVisible) {
      setThumbUrl(null);
      setExpiresAtMs(0);
      return;
    }

    let cancelled = false;
    setLoading(true);
    void getEvidenceStreamUrl(evidenceId, "thumbnail", 0)
      .then((res) => {
        if (cancelled) return;
        setThumbUrl(res.url);
        setExpiresAtMs(Date.now() + res.expires_in_seconds * 1000);
      })
      .catch(() => {
        if (!cancelled) {
          setThumbUrl(null);
          setExpiresAtMs(0);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [evidenceId, thumbnailCount, canFetchThumbnail, isVisible, deferredByLowData]);

  // Never serve a cached presigned URL once expired; re-fetch on demand when needed.
  useEffect(() => {
    if (!expiresAtMs) return;
    const remaining = expiresAtMs - Date.now();
    if (remaining <= 0) {
      setThumbUrl(null);
      return;
    }
    const tid = window.setTimeout(() => {
      setThumbUrl(null);
      setExpiresAtMs(0);
    }, remaining);
    return () => window.clearTimeout(tid);
  }, [expiresAtMs]);

  const refreshIfExpired = () => {
    if (!canFetchThumbnail || retried) {
      setThumbUrl(null);
      return;
    }
    setRetried(true);
    setThumbUrl(null);
    setLoading(true);
    void getEvidenceStreamUrl(evidenceId, "thumbnail", 0)
      .then((res) => {
        setThumbUrl(res.url);
        setExpiresAtMs(Date.now() + res.expires_in_seconds * 1000);
      })
      .catch(() => {
        setThumbUrl(null);
        setExpiresAtMs(0);
      })
      .finally(() => setLoading(false));
  };

  if (loading) {
    return (
      <div
        ref={containerRef}
        className="flex h-16 w-24 shrink-0 items-center justify-center rounded-xl border border-slate-200 bg-slate-100 text-slate-500"
      >
        <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
      </div>
    );
  }

  if (thumbUrl) {
    return (
      <img
        src={thumbUrl}
        loading="lazy"
        alt={t("assessor.evidence.thumbnailAlt", { id: evidenceId })}
        onError={() => refreshIfExpired()}
        className="h-16 w-24 shrink-0 rounded-xl border border-slate-200 object-cover"
      />
    );
  }

  const icon =
    type === "VIDEO" ? (
      <Video className="h-6 w-6 text-slate-500" aria-hidden="true" />
    ) : type === "PHOTO" ? (
      <ImageIcon className="h-6 w-6 text-slate-500" aria-hidden="true" />
    ) : type === "AUDIO" ? (
      <FileAudio className="h-6 w-6 text-slate-500" aria-hidden="true" />
    ) : (
      <FileText className="h-6 w-6 text-slate-500" aria-hidden="true" />
    );

  if (canFetchThumbnail && deferredByLowData) {
    return (
      <button
        type="button"
        onClick={() => {
          setIsVisible(true);
          setManualLoad(true);
        }}
        data-testid={`deferred-thumbnail-${evidenceId}`}
        aria-label={t("lowData.loadThumbnailAria", { id: evidenceId })}
        className="flex min-h-[44px] h-16 w-24 shrink-0 flex-col items-center justify-center gap-1 rounded-xl border border-dashed border-amber-400 bg-amber-50/70 px-1 text-[11px] font-semibold text-amber-900 hover:bg-amber-100"
      >
        <Eye className="h-4 w-4 shrink-0" aria-hidden="true" />
        <span>{t("lowData.loadPreviewBtn")}</span>
      </button>
    );
  }

  return (
    <div
      ref={containerRef}
      className="flex h-16 w-24 shrink-0 items-center justify-center rounded-xl border border-slate-200 bg-slate-100"
    >
      {icon}
    </div>
  );
}
