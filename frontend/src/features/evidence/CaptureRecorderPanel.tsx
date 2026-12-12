import {
  AlertTriangle,
  Camera,
  FileUp,
  MapPin,
  Mic,
  Pause,
  Play,
  RotateCcw,
  Square,
  SwitchCamera,
  Upload,
  Video,
} from "lucide-react";
import { ChangeEvent, useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import {
  ACCEPT_ATTRIBUTE_BY_TYPE,
  formatBytes,
  MAX_SIZE_BYTES_BY_TYPE,
  MAX_VIDEO_DURATION_SEC,
  normalizeDeclaredMime,
  pickSupportedAudioRecorderMime,
  pickSupportedVideoRecorderMime,
  validateClientEvidenceFile,
  VIDEO_QUALITY_PRESETS,
  VIDEO_WARNING_REMAINING_SEC,
} from "./constants";
import { getOrCreateDeviceId } from "./device";
import { EvidenceType, GeoCoordinates, VideoQualityPreset } from "./types";
import { evidenceUploadManager } from "./uploadQueue";

interface CaptureRecorderPanelProps {
  ownerUserId: number;
  assignmentId: number;
  taskId: number | null;
  taskTitle: string;
  criterionId: number;
  criterionCode: string;
  criterionText: string;
  mediaConsentGranted: boolean;
  gpsConsentGranted: boolean;
  isInProgress: boolean;
  lowBandwidthMode: boolean;
  replaceEvidenceId: number | null;
  onClearReplace: () => void;
  onRefreshConsent: () => Promise<{ mediaConsentGranted: boolean; gpsConsentGranted: boolean }>;
  onEnqueued: () => void;
}

type RecordPhase = "idle" | "previewing" | "recording" | "paused" | "captured";

function formatDurationClock(totalSec: number): string {
  const m = Math.floor(totalSec / 60);
  const s = totalSec % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function CaptureRecorderPanel({
  ownerUserId,
  assignmentId,
  taskId,
  taskTitle,
  criterionId,
  criterionCode,
  criterionText,
  mediaConsentGranted,
  gpsConsentGranted,
  isInProgress,
  lowBandwidthMode,
  replaceEvidenceId,
  onClearReplace,
  onRefreshConsent,
  onEnqueued,
}: CaptureRecorderPanelProps) {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [mode, setMode] = useState<EvidenceType>("VIDEO");
  const [preset, setPreset] = useState<VideoQualityPreset>(
    lowBandwidthMode ? "LOW_BANDWIDTH" : "STANDARD",
  );
  const [facingMode, setFacingMode] = useState<"environment" | "user">("environment");
  const [phase, setPhase] = useState<RecordPhase>("idle");
  const [elapsedSec, setElapsedSec] = useState(0);
  const [hardwareError, setHardwareError] = useState<string | null>(null);
  const [capturedBlob, setCapturedBlob] = useState<Blob | null>(null);
  const [capturedMime, setCapturedMime] = useState<string>("");
  const [capturedFilename, setCapturedFilename] = useState<string>("");
  const [capturedUrl, setCapturedUrl] = useState<string | null>(null);
  const [capturedDuration, setCapturedDuration] = useState<number | null>(null);
  const [geoSample, setGeoSample] = useState<GeoCoordinates | null>(null);
  const [gpsStatusText, setGpsStatusText] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const videoLiveRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);
  const timerRef = useRef<number | null>(null);
  const wakeLockRef = useRef<WakeLockSentinel | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const activeMimeRef = useRef<string>("video/webm");
  const modeRef = useRef<EvidenceType>(mode);
  modeRef.current = mode;

  useEffect(() => {
    setPreset(lowBandwidthMode ? "LOW_BANDWIDTH" : "STANDARD");
  }, [lowBandwidthMode]);

  const releaseWakeLock = useCallback(() => {
    if (wakeLockRef.current) {
      void wakeLockRef.current.release().catch(() => undefined);
      wakeLockRef.current = null;
    }
  }, []);

  const stopTracks = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((tr) => tr.stop());
      streamRef.current = null;
    }
    if (videoLiveRef.current) {
      videoLiveRef.current.srcObject = null;
    }
    releaseWakeLock();
  }, [releaseWakeLock]);

  const clearCapturedPreview = useCallback(() => {
    setCapturedUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setCapturedBlob(null);
    setCapturedMime("");
    setCapturedFilename("");
    setCapturedDuration(null);
  }, []);

  useEffect(() => {
    return () => {
      if (recorderRef.current && recorderRef.current.state !== "inactive") {
        try {
          recorderRef.current.stop();
        } catch {
          // Ignore stop errors on unmount
        }
      }
      stopTracks();
      clearCapturedPreview();
    };
  }, [stopTracks, clearCapturedPreview]);

  useEffect(() => {
    const el = videoLiveRef.current;
    if (el && streamRef.current && (phase === "previewing" || phase === "recording" || phase === "paused")) {
      if (el.srcObject !== streamRef.current) {
        el.srcObject = streamRef.current;
      }
      if (el.paused) {
        void el.play().catch(() => undefined);
      }
    }
  }, [phase]);

  // Reset captured state if mode changes
  const handleSelectMode = (nextMode: EvidenceType) => {
    if (phase === "recording" || phase === "paused") return;
    stopTracks();
    clearCapturedPreview();
    setHardwareError(null);
    setElapsedSec(0);
    setPhase("idle");
    setMode(nextMode);
  };

  // Never call navigator.geolocation unless gpsConsentGranted === true
  const maybeCollectGps = useCallback(async (allowedByConsent: boolean): Promise<GeoCoordinates | null> => {
    if (!allowedByConsent) {
      setGeoSample(null);
      setGpsStatusText(null);
      return null;
    }
    if (typeof navigator === "undefined" || !("geolocation" in navigator)) {
      return null;
    }
    return new Promise<GeoCoordinates | null>((resolve) => {
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          const coords: GeoCoordinates = {
            lat: Number(pos.coords.latitude.toFixed(6)),
            lng: Number(pos.coords.longitude.toFixed(6)),
            accuracy_m: Number.isFinite(pos.coords.accuracy) ? Math.round(pos.coords.accuracy) : null,
          };
          setGeoSample(coords);
          setGpsStatusText(
            `${coords.lat.toFixed(4)}, ${coords.lng.toFixed(4)}`,
          );
          resolve(coords);
        },
        () => {
          setGpsStatusText(t("assessor.evidence.gpsUnavailable"));
          resolve(null);
        },
        { enableHighAccuracy: true, timeout: 4000, maximumAge: 60_000 },
      );
    });
  }, [t]);

  const requestFreshConsentGate = async (): Promise<{ ok: boolean; gpsGranted: boolean }> => {
    try {
      const fresh = await onRefreshConsent();
      if (!fresh.mediaConsentGranted) {
        pushToast({
          variant: "error",
          title: t("common.errorTitle", { defaultValue: "Error" }),
          message: t("assessor.evidence.consentBlockedNotice"),
        });
        return { ok: false, gpsGranted: false };
      }
      return { ok: true, gpsGranted: fresh.gpsConsentGranted };
    } catch {
      if (!mediaConsentGranted) {
        pushToast({
          variant: "error",
          title: t("common.errorTitle", { defaultValue: "Error" }),
          message: t("assessor.evidence.consentBlockedNotice"),
        });
        return { ok: false, gpsGranted: false };
      }
      return { ok: true, gpsGranted: gpsConsentGranted };
    }
  };

  const openCameraPreview = async (targetFacing = facingMode) => {
    setHardwareError(null);
    clearCapturedPreview();

    const gate = await requestFreshConsentGate();
    if (!gate.ok) return;

    if (!navigator.mediaDevices?.getUserMedia) {
      setHardwareError(t("assessor.evidence.fallbackUnsupported"));
      return;
    }

    stopTracks();
    const spec = VIDEO_QUALITY_PRESETS[preset];
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: targetFacing },
          width: { ideal: spec.width },
          height: { ideal: spec.height },
        },
        audio: mode === "VIDEO",
      });
      streamRef.current = stream;
      if (videoLiveRef.current) {
        videoLiveRef.current.srcObject = stream;
        await videoLiveRef.current.play().catch(() => undefined);
      }
      setPhase("previewing");
      void maybeCollectGps(gate.gpsGranted);
    } catch {
      setHardwareError(t("assessor.evidence.fallbackPermissionDenied"));
      setPhase("idle");
    }
  };

  const acquireWakeLock = async () => {
    try {
      if ("wakeLock" in navigator && navigator.wakeLock?.request) {
        wakeLockRef.current = await navigator.wakeLock.request("screen");
      }
    } catch {
      // Ignore unsupported/battery-saver wakeLock rejection
    }
  };

  const stopActiveRecorder = useCallback(() => {
    const rec = recorderRef.current;
    if (rec && rec.state !== "inactive") {
      try {
        rec.stop();
      } catch {
        // Ignore already-stopped
      }
    }
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const startRecording = async () => {
    setHardwareError(null);
    const gate = await requestFreshConsentGate();
    if (!gate.ok) return;

    if (typeof MediaRecorder === "undefined") {
      setHardwareError(t("assessor.evidence.fallbackUnsupported"));
      return;
    }

    let stream = streamRef.current;
    if (!stream && mode === "AUDIO") {
      if (!navigator.mediaDevices?.getUserMedia) {
        setHardwareError(t("assessor.evidence.fallbackUnsupported"));
        return;
      }
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        streamRef.current = stream;
        void maybeCollectGps(gate.gpsGranted);
      } catch {
        setHardwareError(t("assessor.evidence.fallbackPermissionDenied"));
        return;
      }
    }

    if (!stream) {
      await openCameraPreview(facingMode);
      stream = streamRef.current;
      if (!stream) return;
    }

    const rawCandidateMime =
      mode === "VIDEO" ? pickSupportedVideoRecorderMime() : pickSupportedAudioRecorderMime();
    const spec = VIDEO_QUALITY_PRESETS[preset];
    let recorder: MediaRecorder;
    try {
      const options: MediaRecorderOptions =
        mode === "VIDEO"
          ? {
              ...(rawCandidateMime ? { mimeType: rawCandidateMime } : {}),
              videoBitsPerSecond: spec.videoBitsPerSecond,
              audioBitsPerSecond: spec.audioBitsPerSecond,
            }
          : {
              ...(rawCandidateMime ? { mimeType: rawCandidateMime } : {}),
              audioBitsPerSecond: spec.audioBitsPerSecond,
            };
      recorder = new MediaRecorder(stream, options);
    } catch {
      setHardwareError(t("assessor.evidence.fallbackUnsupported"));
      stopTracks();
      setPhase("idle");
      return;
    }

    const declaredRaw = recorder.mimeType || rawCandidateMime || (mode === "VIDEO" ? "video/webm" : "audio/webm");
    activeMimeRef.current =
      normalizeDeclaredMime(mode, declaredRaw) ?? (mode === "VIDEO" ? "video/webm" : "audio/webm");

    chunksRef.current = [];
    setElapsedSec(0);
    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) {
        chunksRef.current.push(ev.data);
      }
    };
    recorder.onstop = () => {
      const currentMode = modeRef.current;
      const mime = activeMimeRef.current;
      const ext = mime === "video/mp4" || mime === "audio/mp4" ? (currentMode === "AUDIO" ? ".m4a" : ".mp4") : ".webm";
      const blob = new Blob(chunksRef.current, { type: mime });
      chunksRef.current = [];
      stopTracks();
      if (blob.size > 0) {
        const objUrl = URL.createObjectURL(blob);
        setCapturedBlob(blob);
        setCapturedMime(mime);
        setCapturedFilename(`capture-${criterionCode.toLowerCase()}-${Date.now()}${ext}`);
        setCapturedUrl(objUrl);
        setPhase("captured");
      } else {
        setPhase("idle");
      }
    };

    recorderRef.current = recorder;
    recorder.start(500);
    setPhase("recording");
    void acquireWakeLock();

    timerRef.current = window.setInterval(() => {
      setElapsedSec((prev) => {
        const next = prev + 1;
        setCapturedDuration(next);
        if (next >= MAX_VIDEO_DURATION_SEC) {
          stopActiveRecorder();
        }
        return next;
      });
    }, 1000);
  };

  const pauseOrResumeRecording = () => {
    const rec = recorderRef.current;
    if (!rec) return;
    if (rec.state === "recording") {
      rec.pause();
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current);
        timerRef.current = null;
      }
      setPhase("paused");
    } else if (rec.state === "paused") {
      rec.resume();
      setPhase("recording");
      timerRef.current = window.setInterval(() => {
        setElapsedSec((prev) => {
          const next = prev + 1;
          setCapturedDuration(next);
          if (next >= MAX_VIDEO_DURATION_SEC) {
            stopActiveRecorder();
          }
          return next;
        });
      }, 1000);
    }
  };

  const capturePhotoFrame = async () => {
    const videoEl = videoLiveRef.current;
    if (!videoEl || videoEl.videoWidth === 0 || videoEl.videoHeight === 0) return;

    const canvas = document.createElement("canvas");
    canvas.width = videoEl.videoWidth;
    canvas.height = videoEl.videoHeight;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.drawImage(videoEl, 0, 0, canvas.width, canvas.height);

    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob((b) => resolve(b), "image/jpeg", 0.9),
    );
    stopTracks();
    if (!blob) return;

    const objUrl = URL.createObjectURL(blob);
    setCapturedBlob(blob);
    setCapturedMime("image/jpeg");
    setCapturedFilename(`photo-${criterionCode.toLowerCase()}-${Date.now()}.jpg`);
    setCapturedDuration(null);
    setCapturedUrl(objUrl);
    setPhase("captured");
  };

  const handleCancelCapture = () => {
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      recorderRef.current.onstop = null;
      try {
        recorderRef.current.stop();
      } catch {
        // ignore
      }
    }
    chunksRef.current = [];
    stopTracks();
    clearCapturedPreview();
    setElapsedSec(0);
    setPhase("idle");
  };

  const handleFilePicked = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;

    const gate = await requestFreshConsentGate();
    if (!gate.ok) return;

    const check = validateClientEvidenceFile(mode, file);
    if (!check.ok) {
      if (check.code === "TOO_LARGE") {
        pushToast({
          variant: "error",
          title: t("common.errorTitle", { defaultValue: "Error" }),
          message: t("assessor.evidence.fileTooLargeError", { max: formatBytes(check.maxBytes) }),
        });
      } else if (check.code === "EMPTY") {
        pushToast({
          variant: "error",
          title: t("common.errorTitle", { defaultValue: "Error" }),
          message: t("assessor.evidence.fileEmptyError"),
        });
      } else {
        pushToast({
          variant: "error",
          title: t("common.errorTitle", { defaultValue: "Error" }),
          message: t("assessor.evidence.fileTypeError"),
        });
      }
      return;
    }

    clearCapturedPreview();
    stopTracks();
    setCapturedBlob(file);
    setCapturedMime(check.canonicalMime);
    setCapturedFilename(file.name);
    setCapturedDuration(null);
    if (mode === "VIDEO" || mode === "PHOTO" || mode === "AUDIO") {
      setCapturedUrl(URL.createObjectURL(file));
    }
    setPhase("captured");
    void maybeCollectGps(gate.gpsGranted);
  };

  const handleQueueUpload = async () => {
    if (!capturedBlob) return;
    setSaving(true);
    try {
      const gate = await requestFreshConsentGate();
      if (!gate.ok) return;

      const check = validateClientEvidenceFile(mode, {
        name: capturedFilename || "capture.bin",
        type: capturedMime,
        size: capturedBlob.size,
      });
      if (!check.ok) {
        pushToast({
          variant: "error",
          title: t("common.errorTitle", { defaultValue: "Error" }),
          message:
            check.code === "TOO_LARGE"
              ? t("assessor.evidence.fileTooLargeError", { max: formatBytes(check.maxBytes) })
              : t("assessor.evidence.fileTypeError"),
        });
        return;
      }

      await evidenceUploadManager.enqueue({
        ownerUserId,
        assignmentId,
        taskId,
        criterionId,
        criterionCode,
        taskTitle,
        type: mode,
        filename: capturedFilename,
        mime: check.canonicalMime,
        durationSec: capturedDuration,
        deviceId: getOrCreateDeviceId(),
        geo: gate.gpsGranted ? geoSample : null,
        replaceEvidenceId,
        blob: capturedBlob,
      });
      pushToast({
        variant: "success",
        title: t("assessor.evidence.queuedTitle"),
        message: t("assessor.evidence.queuedSuccess"),
      });
      clearCapturedPreview();
      setPhase("idle");
      setElapsedSec(0);
      if (replaceEvidenceId !== null) onClearReplace();
      onEnqueued();
    } finally {
      setSaving(false);
    }
  };

  const blocked = !isInProgress || !mediaConsentGranted;
  const remainingSec = Math.max(0, MAX_VIDEO_DURATION_SEC - elapsedSec);
  const nearLimit =
    (phase === "recording" || phase === "paused") && remainingSec <= VIDEO_WARNING_REMAINING_SEC;

  return (
    <section
      aria-label={t("assessor.evidence.capturePanelLabel")}
      className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
    >
      {replaceEvidenceId !== null && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs font-semibold text-amber-950">
          <span>
            {t("assessor.evidence.replacingBanner", { id: replaceEvidenceId })}
          </span>
          <Button type="button" variant="secondary" onClick={onClearReplace}>
            {t("common.cancel", { defaultValue: "Cancel" })}
          </Button>
        </div>
      )}

      {/* Mode tabs */}
      <div
        role="tablist"
        aria-label={t("assessor.evidence.modeTabsLabel")}
        className="grid grid-cols-2 gap-2 sm:grid-cols-4"
      >
        {(
          [
            { key: "VIDEO", icon: Video, label: t("assessor.evidence.modes.VIDEO") },
            { key: "PHOTO", icon: Camera, label: t("assessor.evidence.modes.PHOTO") },
            { key: "AUDIO", icon: Mic, label: t("assessor.evidence.modes.AUDIO") },
            { key: "DOC", icon: FileUp, label: t("assessor.evidence.modes.DOC") },
          ] as const
        ).map(({ key, icon: Icon, label }) => {
          const active = mode === key;
          return (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={active}
              disabled={phase === "recording" || phase === "paused"}
              onClick={() => handleSelectMode(key)}
              className={`flex min-h-[48px] items-center justify-center gap-2 rounded-xl border px-3 py-2 text-sm font-semibold transition ${
                active
                  ? "border-brand-600 bg-brand-600 text-white"
                  : "border-slate-200 bg-slate-50 text-slate-800 hover:bg-slate-100"
              } disabled:opacity-50`}
            >
              <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{label}</span>
            </button>
          );
        })}
      </div>

      {/* Consent or assignment status blocker */}
      {blocked && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm font-semibold text-rose-900">
          {!mediaConsentGranted
            ? t("assessor.evidence.consentBlockedNotice")
            : t("assessor.evidence.notInProgressNotice")}
        </div>
      )}

      {/* Client-side size/type hints */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
        <span>
          {t("assessor.evidence.limitHint", {
            maxSize: formatBytes(MAX_SIZE_BYTES_BY_TYPE[mode]),
          })}
          {mode === "VIDEO" && ` • ${t("assessor.evidence.maxDurationHint")}`}
        </span>
        {gpsConsentGranted && gpsStatusText && (
          <span className="inline-flex items-center gap-1 font-medium text-emerald-800">
            <MapPin className="h-3.5 w-3.5" aria-hidden="true" />
            {gpsStatusText}
          </span>
        )}
      </div>

      {/* Quality preset & camera controls for VIDEO / PHOTO */}
      {(mode === "VIDEO" || mode === "PHOTO") && phase !== "captured" && (
        <div className="flex flex-wrap items-center gap-2">
          {mode === "VIDEO" && (
            <div className="flex items-center gap-1.5" role="group" aria-label={t("assessor.evidence.qualityLabel")}>
              <button
                type="button"
                disabled={phase === "recording" || phase === "paused"}
                onClick={() => setPreset("LOW_BANDWIDTH")}
                className={`min-h-[44px] rounded-xl border px-3 text-xs font-semibold ${
                  preset === "LOW_BANDWIDTH"
                    ? "border-brand-600 bg-brand-50 text-brand-800"
                    : "border-slate-200 bg-white text-slate-700"
                }`}
              >
                {t("assessor.evidence.presetLow")} (360p)
              </button>
              <button
                type="button"
                disabled={phase === "recording" || phase === "paused"}
                onClick={() => setPreset("STANDARD")}
                className={`min-h-[44px] rounded-xl border px-3 text-xs font-semibold ${
                  preset === "STANDARD"
                    ? "border-brand-600 bg-brand-50 text-brand-800"
                    : "border-slate-200 bg-white text-slate-700"
                }`}
              >
                {t("assessor.evidence.presetStandard")} (720p)
              </button>
            </div>
          )}
          {lowBandwidthMode && (
            <p className="w-full text-xs text-amber-900" data-testid="low-data-capture-note">
              {t("lowData.serverLimitsNote")}
            </p>
          )}
          <Button
            type="button"
            variant="secondary"
            disabled={blocked || phase === "recording" || phase === "paused"}
            onClick={() => {
              const next = facingMode === "environment" ? "user" : "environment";
              setFacingMode(next);
              if (phase === "previewing") {
                void openCameraPreview(next);
              }
            }}
          >
            <SwitchCamera className="h-4 w-4" aria-hidden="true" />
            <span>
              {facingMode === "environment"
                ? t("assessor.evidence.backCamera")
                : t("assessor.evidence.frontCamera")}
            </span>
          </Button>
        </div>
      )}

      {/* Live camera feed with task/criterion/timer overlay */}
      {(mode === "VIDEO" || mode === "PHOTO") &&
        (phase === "previewing" || phase === "recording" || phase === "paused") && (
          <div className="relative overflow-hidden rounded-2xl bg-slate-950">
            <video
              ref={videoLiveRef}
              autoPlay
              playsInline
              muted
              className="aspect-video w-full object-cover"
            />
            <div className="pointer-events-none absolute inset-x-0 top-0 bg-gradient-to-b from-slate-950/85 to-transparent p-3 text-white">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="truncate text-xs font-bold uppercase tracking-wide text-amber-300">
                    {taskTitle} • {criterionCode}
                  </p>
                  <p className="line-clamp-2 text-xs text-slate-100">{criterionText}</p>
                </div>
                {mode === "VIDEO" && (
                  <span
                    data-testid="recording-timer"
                    className={`rounded-lg px-2.5 py-1 font-mono text-xs font-bold ${
                      phase === "recording" ? "bg-rose-600 text-white" : "bg-slate-800 text-slate-200"
                    }`}
                  >
                    {formatDurationClock(elapsedSec)} / {formatDurationClock(MAX_VIDEO_DURATION_SEC)}
                  </span>
                )}
              </div>
            </div>
          </div>
        )}

      {/* Max duration countdown warning */}
      {nearLimit && (
        <div className="flex items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs font-bold text-amber-950">
          <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{t("assessor.evidence.durationLimitWarning", { seconds: remainingSec })}</span>
        </div>
      )}

      {/* Audio active timer banner */}
      {mode === "AUDIO" && (phase === "recording" || phase === "paused") && (
        <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-900 p-4 text-white">
          <div>
            <p className="text-xs font-bold text-amber-300">
              {taskTitle} • {criterionCode}
            </p>
            <p className="text-sm font-semibold">{criterionText}</p>
          </div>
          <span className="font-mono text-base font-bold">
            {formatDurationClock(elapsedSec)}
          </span>
        </div>
      )}

      {/* Captured preview / metadata before queueing */}
      {phase === "captured" && capturedBlob && (
        <div className="space-y-3 rounded-xl border border-emerald-200 bg-emerald-50/60 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p className="text-sm font-bold text-slate-900">{capturedFilename}</p>
              <p className="text-xs text-slate-600">
                {capturedMime} • {formatBytes(capturedBlob.size)}
                {capturedDuration !== null ? ` • ${formatDurationClock(capturedDuration)}` : ""}
              </p>
            </div>
            <StatusChip label={t("assessor.evidence.readyToQueueChip")} tone="info" />
          </div>

          {mode === "VIDEO" && capturedUrl && (
            <video src={capturedUrl} controls playsInline className="max-h-64 w-full rounded-xl bg-black" />
          )}
          {mode === "PHOTO" && capturedUrl && (
            <img
              src={capturedUrl}
              alt={capturedFilename}
              className="max-h-64 rounded-xl border border-slate-200 object-contain"
            />
          )}
          {mode === "AUDIO" && capturedUrl && <audio src={capturedUrl} controls className="w-full" />}

          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="primary"
              disabled={blocked || saving}
              onClick={() => void handleQueueUpload()}
            >
              <Upload className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.evidence.saveToQueueBtn")}</span>
            </Button>
            <Button type="button" variant="secondary" disabled={saving} onClick={handleCancelCapture}>
              <RotateCcw className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.evidence.retakeBtn")}</span>
            </Button>
          </div>
        </div>
      )}

      {hardwareError && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs font-semibold text-amber-950">
          {hardwareError}
        </div>
      )}

      {/* Primary capture / file picker actions */}
      {phase !== "captured" && (
        <div className="flex flex-wrap items-center gap-2">
          {mode === "VIDEO" && phase === "idle" && (
            <Button type="button" variant="primary" disabled={blocked} onClick={() => void openCameraPreview()}>
              <Camera className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.evidence.openCameraBtn")}</span>
            </Button>
          )}
          {mode === "VIDEO" && phase === "previewing" && (
            <>
              <Button type="button" variant="primary" disabled={blocked} onClick={() => void startRecording()}>
                <Video className="h-4 w-4" aria-hidden="true" />
                <span>{t("assessor.evidence.startRecordBtn")}</span>
              </Button>
              <Button type="button" variant="secondary" onClick={handleCancelCapture}>
                {t("common.cancel", { defaultValue: "Cancel" })}
              </Button>
            </>
          )}
          {(phase === "recording" || phase === "paused") && (
            <>
              <Button type="button" variant="secondary" onClick={pauseOrResumeRecording}>
                {phase === "recording" ? (
                  <>
                    <Pause className="h-4 w-4" aria-hidden="true" />
                    <span>{t("assessor.evidence.pauseBtn")}</span>
                  </>
                ) : (
                  <>
                    <Play className="h-4 w-4" aria-hidden="true" />
                    <span>{t("assessor.evidence.resumeBtn")}</span>
                  </>
                )}
              </Button>
              <Button type="button" variant="primary" onClick={stopActiveRecorder}>
                <Square className="h-4 w-4" aria-hidden="true" />
                <span>{t("assessor.evidence.stopBtn")}</span>
              </Button>
              <Button type="button" variant="secondary" onClick={handleCancelCapture}>
                {t("common.cancel", { defaultValue: "Cancel" })}
              </Button>
            </>
          )}

          {mode === "PHOTO" && phase === "idle" && (
            <Button type="button" variant="primary" disabled={blocked} onClick={() => void openCameraPreview()}>
              <Camera className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.evidence.openCameraBtn")}</span>
            </Button>
          )}
          {mode === "PHOTO" && phase === "previewing" && (
            <>
              <Button type="button" variant="primary" disabled={blocked} onClick={() => void capturePhotoFrame()}>
                <Camera className="h-4 w-4" aria-hidden="true" />
                <span>{t("assessor.evidence.snapPhotoBtn")}</span>
              </Button>
              <Button type="button" variant="secondary" onClick={handleCancelCapture}>
                {t("common.cancel", { defaultValue: "Cancel" })}
              </Button>
            </>
          )}

          {mode === "AUDIO" && phase === "idle" && (
            <Button type="button" variant="primary" disabled={blocked} onClick={() => void startRecording()}>
              <Mic className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.evidence.recordAudioBtn")}</span>
            </Button>
          )}

          {(phase === "idle" || mode === "DOC") && (
            <>
              <input
                ref={fileInputRef}
                type="file"
                accept={ACCEPT_ATTRIBUTE_BY_TYPE[mode]}
                disabled={blocked}
                onChange={(e) => void handleFilePicked(e)}
                aria-label={t("assessor.evidence.chooseFileAria", { mode })}
                className="sr-only"
              />
              <Button
                type="button"
                variant={mode === "DOC" ? "primary" : "secondary"}
                disabled={blocked}
                onClick={() => fileInputRef.current?.click()}
              >
                <FileUp className="h-4 w-4" aria-hidden="true" />
                <span>{t("assessor.evidence.chooseFileBtn")}</span>
              </Button>
            </>
          )}
        </div>
      )}
    </section>
  );
}
