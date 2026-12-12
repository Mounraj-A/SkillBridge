import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Download,
  ExternalLink,
  Film,
  Lock,
  Maximize2,
  MessageSquare,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  RotateCw,
  ShieldAlert,
  StepBack,
  StepForward,
  Trash2,
  Volume2,
  VolumeX,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { ChecklistCriterion, useChecklistQuery } from "../assessor/api";
import {
  createEvidenceComment,
  createEvidenceSegment,
  deleteEvidenceSegment,
  getEvidenceHistory,
  getEvidenceStreamUrl,
  verifyEvidenceItem,
} from "./api";
import { EvidenceSegmentRead, VerificationDecision } from "./types";
import { useResilientPlaybackUrl } from "./useResilientPlaybackUrl";
import { verificationStatusLabel } from "./verificationLabels";

function formatClock(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function isEditableFormTarget(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  const tag = el.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
    return true;
  }
  return Boolean(el.isContentEditable);
}

export function EvidenceVerificationPlayerPage() {
  const { t } = useTranslation();
  const { assignmentId: rawAssignmentId, evidenceId: rawEvidenceId } = useParams<{
    assignmentId: string;
    evidenceId: string;
  }>();
  const assignmentId = Number(rawAssignmentId);
  const evidenceId = Number(rawEvidenceId);
  const queryClient = useQueryClient();
  const pushToast = useToastStore((s) => s.pushToast);

  const validIds =
    Number.isInteger(assignmentId) &&
    assignmentId > 0 &&
    Number.isInteger(evidenceId) &&
    evidenceId > 0;

  const historyQuery = useQuery({
    queryKey: ["evidence-history", evidenceId],
    enabled: validIds,
    queryFn: ({ signal }) => getEvidenceHistory(evidenceId, signal),
  });
  const checklistQuery = useChecklistQuery(validIds ? assignmentId : 0);

  const evidence = historyQuery.data?.evidence ?? null;
  const canStream =
    Boolean(evidence) &&
    !["UPLOADING", "UPLOAD_FAILED", "PROCESSING_FAILED"].includes(evidence?.status ?? "");

  const playbackUrl = useResilientPlaybackUrl(evidenceId, Boolean(validIds && canStream), "playback");

  const mediaContainerRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const [isPlaying, setIsPlaying] = useState(false);
  const [isMuted, setIsMuted] = useState(false);
  const [playbackRate, setPlaybackRate] = useState(1);
  const [currentTime, setCurrentTime] = useState(0);
  const [mediaDuration, setMediaDuration] = useState<number>(evidence?.duration_sec ?? 0);
  const [photoZoom, setPhotoZoom] = useState<1 | 1.5 | 2>(1);
  const [downloadingOrig, setDownloadingOrig] = useState(false);

  // Segment state
  const [segCriterionId, setSegCriterionId] = useState<string>("");
  const [segStart, setSegStart] = useState<string>("0");
  const [segEnd, setSegEnd] = useState<string>("5");
  const [segLabel, setSegLabel] = useState<string>("");
  const [segSubmitting, setSegSubmitting] = useState(false);
  const [segError, setSegError] = useState<string | null>(null);

  // Comment state
  const [commentBody, setCommentBody] = useState("");
  const [attachAtTime, setAttachAtTime] = useState(true);
  const [commentSubmitting, setCommentSubmitting] = useState(false);

  // Decision state
  const [selectedDecision, setSelectedDecision] = useState<VerificationDecision>("VERIFIED");
  const [decisionComment, setDecisionComment] = useState("");
  const [confirmRejectOpen, setConfirmRejectOpen] = useState(false);
  const [decisionSubmitting, setDecisionSubmitting] = useState(false);
  const [decisionError, setDecisionError] = useState<string | null>(null);

  useEffect(() => {
    if (evidence) {
      setSegCriterionId((prev) => prev || String(evidence.criterion_id));
      const probeDur = Number(evidence.probe?.duration_sec);
      if (Number.isFinite(probeDur) && probeDur > 0) {
        setMediaDuration(probeDur);
      } else if (evidence.duration_sec && evidence.duration_sec > 0) {
        setMediaDuration(evidence.duration_sec);
      }
    }
  }, [evidence]);

  const activeMediaElement = useCallback((): HTMLMediaElement | null => {
    if (evidence?.type === "VIDEO") return videoRef.current;
    if (evidence?.type === "AUDIO") return audioRef.current;
    return null;
  }, [evidence?.type]);

  const playbackFps = useMemo(() => {
    const raw = Number(evidence?.probe?.playback_fps);
    return Number.isFinite(raw) && raw > 0 ? raw : 30;
  }, [evidence?.probe]);

  const frameStepSec = useMemo(() => 1 / playbackFps, [playbackFps]);

  const seekTo = useCallback(
    (targetSec: number) => {
      const el = activeMediaElement();
      if (!el) return;
      const maxDur = Number.isFinite(el.duration) && el.duration > 0 ? el.duration : mediaDuration;
      const clamped = maxDur > 0 ? Math.max(0, Math.min(maxDur, targetSec)) : Math.max(0, targetSec);
      el.currentTime = clamped;
      setCurrentTime(clamped);
    },
    [activeMediaElement, mediaDuration],
  );

  const togglePlayPause = useCallback(() => {
    const el = activeMediaElement();
    if (!el) return;
    if (el.paused) {
      void Promise.resolve(el.play()).catch(() => undefined);
    } else {
      el.pause();
    }
  }, [activeMediaElement]);

  const handleSpeedChange = useCallback(
    (rate: number) => {
      setPlaybackRate(rate);
      const el = activeMediaElement();
      if (el) el.playbackRate = rate;
    },
    [activeMediaElement],
  );

  const toggleMute = useCallback(() => {
    const el = activeMediaElement();
    if (!el) return;
    el.muted = !el.muted;
    setIsMuted(el.muted);
  }, [activeMediaElement]);

  const handleFullscreen = useCallback(() => {
    const container = mediaContainerRef.current;
    if (!container) return;
    if (document.fullscreenElement) {
      void document.exitFullscreen?.();
    } else {
      void container.requestFullscreen?.();
    }
  }, []);

  // Keyboard shortcuts strictly disabled inside inputs/textareas/selects/contentEditable and with modifier keys.
  useEffect(() => {
    if (evidence?.type !== "VIDEO" && evidence?.type !== "AUDIO") return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (isEditableFormTarget(e.target) || isEditableFormTarget(document.activeElement)) {
        return;
      }
      if (e.key === " " || e.code === "Space") {
        e.preventDefault();
        togglePlayPause();
      } else if (e.key === "j" || e.key === "J" || e.key === "ArrowLeft") {
        e.preventDefault();
        seekTo(currentTime - 5);
      } else if (e.key === "l" || e.key === "L" || e.key === "ArrowRight") {
        e.preventDefault();
        seekTo(currentTime + 5);
      } else if (e.key === ",") {
        e.preventDefault();
        seekTo(currentTime - frameStepSec);
      } else if (e.key === ".") {
        e.preventDefault();
        seekTo(currentTime + frameStepSec);
      } else if (e.key === "m" || e.key === "M") {
        e.preventDefault();
        toggleMute();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [evidence?.type, currentTime, frameStepSec, seekTo, togglePlayPause, toggleMute]);

  const handleLoadedMetadata = () => {
    const el = activeMediaElement();
    if (!el) return;
    el.playbackRate = playbackRate;
    if (Number.isFinite(el.duration) && el.duration > 0) {
      setMediaDuration(el.duration);
    }
    if (playbackUrl.resumeSnapshot) {
      el.currentTime = playbackUrl.resumeSnapshot.currentTime;
      setCurrentTime(playbackUrl.resumeSnapshot.currentTime);
      if (playbackUrl.resumeSnapshot.wasPlaying) {
        void Promise.resolve(el.play()).catch(() => undefined);
      }
      playbackUrl.clearResumeSnapshot();
    }
  };

  const handleDownloadOriginal = async () => {
    setDownloadingOrig(true);
    try {
      const res = await getEvidenceStreamUrl(evidenceId, "original", 0);
      window.open(res.url, "_blank", "noopener,noreferrer");
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    } finally {
      setDownloadingOrig(false);
    }
  };

  const pinnedCriteria: ChecklistCriterion[] = useMemo(() => {
    const out: ChecklistCriterion[] = [];
    for (const task of checklistQuery.data?.tasks ?? []) {
      for (const crit of task.criteria) {
        out.push(crit);
      }
    }
    return out;
  }, [checklistQuery.data]);

  const primaryCriterion = useMemo(
    () => pinnedCriteria.find((c) => c.id === evidence?.criterion_id) ?? null,
    [pinnedCriteria, evidence?.criterion_id],
  );

  const activeSegments: EvidenceSegmentRead[] = useMemo(
    () => (historyQuery.data?.segments ?? []).filter((s) => !s.deleted_at),
    [historyQuery.data],
  );
  const deletedSegments: EvidenceSegmentRead[] = useMemo(
    () => (historyQuery.data?.segments ?? []).filter((s) => Boolean(s.deleted_at)),
    [historyQuery.data],
  );

  const isPendingVerification = evidence?.status === "PENDING_VERIFICATION";
  const assignmentAllowsDecision =
    checklistQuery.data?.status === "IN_PROGRESS" ||
    checklistQuery.data?.status === "SUBMITTED_BY_ASSESSOR";
  const canVerifyNow = Boolean(isPendingVerification && assignmentAllowsDecision);

  const handleAddSegment = async (e: FormEvent) => {
    e.preventDefault();
    setSegError(null);
    const startVal = Number(segStart);
    const endVal = Number(segEnd);
    const critIdVal = Number(segCriterionId);
    if (!Number.isInteger(critIdVal) || critIdVal <= 0) {
      setSegError("Select a criterion.");
      return;
    }
    if (!Number.isInteger(startVal) || !Number.isInteger(endVal) || endVal <= startVal) {
      setSegError("End time must be an integer strictly greater than start time.");
      return;
    }
    setSegSubmitting(true);
    try {
      await createEvidenceSegment(evidenceId, {
        criterion_id: critIdVal,
        start_sec: startVal,
        end_sec: endVal,
        label: segLabel.trim() || null,
      });
      setSegLabel("");
      await historyQuery.refetch();
      pushToast({
        variant: "success",
        title: t("assessor.evidence.segmentSavedTitle"),
        message: t("assessor.evidence.segmentSavedMsg"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      setSegError(mapped.backendMessage || mapped.message);
    } finally {
      setSegSubmitting(false);
    }
  };

  const handleDeleteSegment = async (segmentId: number) => {
    try {
      await deleteEvidenceSegment(evidenceId, segmentId);
      await historyQuery.refetch();
      pushToast({
        variant: "info",
        title: t("assessor.evidence.segmentDeletedTitle"),
        message: t("assessor.evidence.segmentDeletedMsg"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  const handleAddComment = async (e: FormEvent) => {
    e.preventDefault();
    if (!commentBody.trim()) return;
    setCommentSubmitting(true);
    try {
      await createEvidenceComment(evidenceId, {
        at_sec:
          (evidence?.type === "VIDEO" || evidence?.type === "AUDIO") && attachAtTime
            ? Math.max(0, Math.floor(currentTime))
            : null,
        body: commentBody.trim(),
      });
      setCommentBody("");
      await historyQuery.refetch();
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    } finally {
      setCommentSubmitting(false);
    }
  };

  const submitDecision = async (decision: VerificationDecision) => {
    setDecisionError(null);
    const trimmed = decisionComment.trim();
    if (
      (decision === "REJECTED" || decision === "ADDITIONAL_EVIDENCE_REQUIRED") &&
      !trimmed
    ) {
      setDecisionError(
        t("assessor.evidence.decisionCommentRequired", {
          defaultValue: "Please enter a plain-text explanation before recording this decision.",
        }),
      );
      return;
    }
    setDecisionSubmitting(true);
    try {
      await verifyEvidenceItem(evidenceId, {
        decision,
        comment: trimmed || null,
      });
      setConfirmRejectOpen(false);
      await historyQuery.refetch();
      await queryClient.invalidateQueries({ queryKey: ["assignment-evidence", assignmentId] });
      await queryClient.invalidateQueries({ queryKey: ["evidence-completeness", assignmentId] });
      await checklistQuery.refetch();
      pushToast({
        variant: "success",
        title: t("assessor.evidence.decisionRecordedTitle"),
        message: t("assessor.evidence.decisionRecordedMsg"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      setDecisionError(mapped.backendMessage || mapped.message);
    } finally {
      setDecisionSubmitting(false);
    }
  };

  const handleDecisionFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    setDecisionError(null);
    if (selectedDecision === "REJECTED") {
      if (!decisionComment.trim()) {
        setDecisionError(
          t("assessor.evidence.decisionCommentRequired", {
            defaultValue: "Please enter a plain-text explanation before rejecting.",
          }),
        );
        return;
      }
      setConfirmRejectOpen(true);
      return;
    }
    void submitDecision(selectedDecision);
  };

  if (!validIds) {
    return <EmptyState title="Invalid URL" description="Invalid assignment or evidence identifier." />;
  }
  if (historyQuery.isLoading || checklistQuery.isLoading) {
    return <LoadingState label={t("assessor.evidence.loadingPlayer")} />;
  }
  if (historyQuery.isError || !evidence) {
    return (
      <ErrorState
        title={t("common.errorTitle")}
        message={mapApiError(historyQuery.error).message}
        onRetry={() => void historyQuery.refetch()}
      />
    );
  }

  const statusChip = verificationStatusLabel(evidence.status, t);

  return (
    <div className="space-y-6">
      {/* Header Bar */}
      <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-2 text-xs font-semibold text-brand-700">
              <Link to={`/assessor/candidates/${assignmentId}/verify`} className="hover:underline">
                ← {t("assessor.evidence.backToVerifyQueue")}
              </Link>
              <span>·</span>
              <Link to={`/assessor/candidates/${assignmentId}/checklist`} className="hover:underline">
                {t("assessor.evidence.backToChecklist")}
              </Link>
            </div>
            <h1 className="mt-2 text-xl font-bold text-slate-900">
              #{evidence.id} — {evidence.original_filename}
            </h1>
            <div className="mt-1.5 flex flex-wrap items-center gap-2">
              <StatusChip label={evidence.type} tone="neutral" />
              <StatusChip label={statusChip.label} tone={statusChip.tone} />
              <span className="text-xs text-slate-600">
                v{evidence.version} · {new Date(evidence.captured_at).toLocaleString()} ·{" "}
                {(evidence.size_bytes / (1024 * 1024)).toFixed(2)} MB
              </span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              disabled={downloadingOrig || !canStream}
              onClick={() => void handleDownloadOriginal()}
            >
              <Download className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.evidence.downloadOriginalBtn")}</span>
            </Button>
          </div>
        </div>

        {/* Neutral possible duplicate warning & advisory quality flags */}
        {historyQuery.data?.possible_duplicate && (
          <div
            role="status"
            className="mt-4 flex items-start gap-2.5 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <p>
              {t("assessor.evidence.possibleDuplicateNotice", {
                defaultValue:
                  "Possible duplicate file detected across submissions. Verify authenticity against the candidate's observed work.",
              })}
            </p>
          </div>
        )}

        {evidence.quality_flags && evidence.quality_flags.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-slate-600">
              {t("assessor.evidence.advisoryFlagsLabel")}:
            </span>
            {evidence.quality_flags.map((flag) => (
              <span
                key={flag}
                className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-900"
              >
                <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
                {flag}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Main Split Grid */}
      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left: Player + Timeline + Segments */}
        <div className="space-y-5 lg:col-span-7">
          <div
            ref={mediaContainerRef}
            className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
          >
            {!canStream ? (
              <EmptyState
                title={t("assessor.evidence.mediaUnavailableTitle")}
                description={`Status: ${evidence.status}`}
              />
            ) : playbackUrl.loading ? (
              <LoadingState label={t("assessor.evidence.loadingPlaybackUrl")} />
            ) : playbackUrl.error ? (
              <div className="space-y-3 rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-900">
                <p className="font-semibold">{playbackUrl.error}</p>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() =>
                    playbackUrl.retryNow({
                      currentTime,
                      wasPlaying: isPlaying,
                    })
                  }
                >
                  <RefreshCw className="h-4 w-4" aria-hidden="true" />
                  <span>{t("assessor.evidence.retryPlaybackBtn")}</span>
                </Button>
              </div>
            ) : (
              <>
                {playbackUrl.retrying && (
                  <p className="mb-2 text-xs font-semibold text-amber-800">
                    {t("assessor.evidence.refreshingLinkMsg", {
                      attempt: playbackUrl.retryAttempt,
                    })}
                  </p>
                )}

                {evidence.type === "VIDEO" && playbackUrl.url && (
                  <div className="space-y-3">
                    <video
                      ref={videoRef}
                      src={playbackUrl.url}
                      controls
                      playsInline
                      preload="metadata"
                      onLoadedMetadata={handleLoadedMetadata}
                      onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
                      onPlay={() => setIsPlaying(true)}
                      onPause={() => setIsPlaying(false)}
                      onError={() =>
                        playbackUrl.handlePlaybackError({
                          currentTime,
                          wasPlaying: isPlaying,
                        })
                      }
                      className="max-h-[420px] w-full rounded-xl bg-black"
                    />

                    {/* Custom accessible transport & frame-step controls */}
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 p-2.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Button
                          type="button"
                          variant="secondary"
                          onClick={togglePlayPause}
                          aria-label={isPlaying ? "Pause" : "Play"}
                        >
                          {isPlaying ? (
                            <Pause className="h-4 w-4" aria-hidden="true" />
                          ) : (
                            <Play className="h-4 w-4" aria-hidden="true" />
                          )}
                          <span className="text-xs">{isPlaying ? "Pause" : "Play"}</span>
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          onClick={() => seekTo(currentTime - 5)}
                          title="Seek -5s (J)"
                        >
                          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                          <span className="text-xs">-5s</span>
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          onClick={() => seekTo(currentTime - frameStepSec)}
                          title="Step back approx. 1 frame (,)"
                        >
                          <StepBack className="h-3.5 w-3.5" aria-hidden="true" />
                          <span className="text-xs">-1f</span>
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          onClick={() => seekTo(currentTime + frameStepSec)}
                          title="Step forward approx. 1 frame (.)"
                        >
                          <StepForward className="h-3.5 w-3.5" aria-hidden="true" />
                          <span className="text-xs">+1f</span>
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          onClick={() => seekTo(currentTime + 5)}
                          title="Seek +5s (L)"
                        >
                          <RotateCw className="h-3.5 w-3.5" aria-hidden="true" />
                          <span className="text-xs">+5s</span>
                        </Button>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-bold text-slate-700">
                          {formatClock(currentTime)} / {formatClock(mediaDuration)}
                        </span>
                        <select
                          aria-label="Playback speed"
                          value={String(playbackRate)}
                          onChange={(e) => handleSpeedChange(Number(e.target.value))}
                          className="min-h-[36px] rounded-lg border border-slate-300 bg-white px-2 text-xs font-semibold"
                        >
                          <option value="0.5">0.5x</option>
                          <option value="1">1x</option>
                          <option value="1.5">1.5x</option>
                          <option value="2">2x</option>
                        </select>
                        <Button
                          type="button"
                          variant="ghost"
                          onClick={toggleMute}
                          aria-label={isMuted ? "Unmute" : "Mute"}
                        >
                          {isMuted ? (
                            <VolumeX className="h-4 w-4" aria-hidden="true" />
                          ) : (
                            <Volume2 className="h-4 w-4" aria-hidden="true" />
                          )}
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          onClick={handleFullscreen}
                          aria-label="Fullscreen"
                        >
                          <Maximize2 className="h-4 w-4" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>

                    <p className="text-[11px] text-slate-600">
                      {t("assessor.evidence.shortcutsLegend", {
                        fps: Math.round(playbackFps),
                        defaultValue: `Shortcuts (inactive while typing): Space play/pause · J/← -5s · L/→ +5s · ,/. approx. frame step (~1/${Math.round(playbackFps)}s) · M mute`,
                      })}
                    </p>
                  </div>
                )}

                {evidence.type === "AUDIO" && playbackUrl.url && (
                  <div className="space-y-3">
                    <audio
                      ref={audioRef}
                      src={playbackUrl.url}
                      controls
                      onLoadedMetadata={handleLoadedMetadata}
                      onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
                      onPlay={() => setIsPlaying(true)}
                      onPause={() => setIsPlaying(false)}
                      onError={() =>
                        playbackUrl.handlePlaybackError({
                          currentTime,
                          wasPlaying: isPlaying,
                        })
                      }
                      className="w-full"
                    />
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span className="font-mono font-bold text-slate-700">
                        {formatClock(currentTime)} / {formatClock(mediaDuration)}
                      </span>
                      <select
                        aria-label="Playback speed"
                        value={String(playbackRate)}
                        onChange={(e) => handleSpeedChange(Number(e.target.value))}
                        className="min-h-[36px] rounded-lg border border-slate-300 bg-white px-2 text-xs font-semibold"
                      >
                        <option value="0.5">0.5x</option>
                        <option value="1">1x</option>
                        <option value="1.5">1.5x</option>
                        <option value="2">2x</option>
                      </select>
                    </div>
                  </div>
                )}

                {evidence.type === "PHOTO" && playbackUrl.url && (
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-slate-600">
                        {t("assessor.evidence.photoZoomLabel")}: {photoZoom}x
                      </span>
                      <div className="flex gap-1.5">
                        <Button
                          type="button"
                          variant="secondary"
                          onClick={() => setPhotoZoom(photoZoom === 2 ? 1.5 : 1)}
                          aria-label="Zoom out"
                        >
                          <ZoomOut className="h-4 w-4" aria-hidden="true" />
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          onClick={() => setPhotoZoom(photoZoom === 1 ? 1.5 : 2)}
                          aria-label="Zoom in"
                        >
                          <ZoomIn className="h-4 w-4" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>
                    <div className="overflow-auto rounded-xl border border-slate-200 bg-slate-950 p-2">
                      <img
                        src={playbackUrl.url}
                        alt={evidence.original_filename}
                        onError={() => playbackUrl.handlePlaybackError()}
                        style={{ transform: `scale(${photoZoom})`, transformOrigin: "top left" }}
                        className="max-h-[460px] w-auto object-contain transition-transform"
                      />
                    </div>
                  </div>
                )}

                {evidence.type === "DOC" && playbackUrl.url && (
                  <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
                    <p className="text-sm font-semibold text-slate-900">
                      {evidence.original_filename}
                    </p>
                    <p className="text-xs text-slate-600">
                      {evidence.mime} · {(evidence.size_bytes / 1024).toFixed(1)} KB
                    </p>
                    <a
                      href={playbackUrl.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex min-h-[42px] items-center gap-2 rounded-xl bg-brand-600 px-4 py-2 text-xs font-semibold text-white hover:bg-brand-700"
                    >
                      <ExternalLink className="h-4 w-4" aria-hidden="true" />
                      <span>{t("assessor.evidence.openDocumentTabBtn")}</span>
                    </a>
                  </div>
                )}
              </>
            )}
          </div>

          {/* Timestamped Segments (VIDEO & AUDIO) */}
          {(evidence.type === "VIDEO" || evidence.type === "AUDIO") && (
            <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
                  <Film className="h-4 w-4 text-brand-600" aria-hidden="true" />
                  <span>{t("assessor.evidence.segmentsHeading")}</span>
                </h2>
                {!isPendingVerification && (
                  <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-semibold text-slate-700">
                    <Lock className="h-3 w-3" aria-hidden="true" />
                    {t("assessor.evidence.segmentsFrozenBadge")}
                  </span>
                )}
              </div>

              <p className="text-xs text-slate-600">
                {t("assessor.evidence.segmentsInfoRule", {
                  defaultValue:
                    "Cross-criterion tags are informational only. Only this evidence item's primary criterion counts toward criterion completeness.",
                })}
              </p>

              {/* Clickable Segment Timeline Strip */}
              {mediaDuration > 0 && activeSegments.length > 0 && (
                <div className="relative h-5 w-full overflow-hidden rounded-lg bg-slate-100">
                  {activeSegments.map((seg) => {
                    const leftPct = Math.max(0, Math.min(100, (seg.start_sec / mediaDuration) * 100));
                    const widthPct = Math.max(
                      2,
                      Math.min(100 - leftPct, ((seg.end_sec - seg.start_sec) / mediaDuration) * 100),
                    );
                    return (
                      <button
                        key={seg.id}
                        type="button"
                        onClick={() => seekTo(seg.start_sec)}
                        aria-label={`Jump to segment ${seg.criterion_code ?? ""} (${formatClock(seg.start_sec)} to ${formatClock(seg.end_sec)})`}
                        title={`${seg.criterion_code ?? ""} ${formatClock(seg.start_sec)}–${formatClock(seg.end_sec)}`}
                        style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                        className={`absolute top-0.5 bottom-0.5 rounded ${
                          seg.is_primary_criterion ? "bg-brand-600/80" : "bg-amber-500/80"
                        } hover:opacity-100`}
                      />
                    );
                  })}
                </div>
              )}

              {activeSegments.length === 0 ? (
                <p className="text-xs text-slate-500">{t("assessor.evidence.noSegmentsYet")}</p>
              ) : (
                <ul className="space-y-2">
                  {activeSegments.map((seg) => (
                    <li
                      key={seg.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={() => seekTo(seg.start_sec)}
                          className="rounded-lg bg-brand-100 px-2 py-1 font-mono font-bold text-brand-900 hover:bg-brand-200"
                        >
                          {formatClock(seg.start_sec)} – {formatClock(seg.end_sec)}
                        </button>
                        <span className="font-mono font-bold text-slate-800">
                          {seg.criterion_code ?? `#${seg.criterion_id}`}
                        </span>
                        {!seg.is_primary_criterion && (
                          <StatusChip
                            label={t("assessor.evidence.informationalTagChip", {
                              defaultValue: "Informational tag",
                            })}
                            tone="warning"
                          />
                        )}
                        {seg.label && <span className="text-slate-700">{seg.label}</span>}
                      </div>

                      {canVerifyNow && (
                        <button
                          type="button"
                          onClick={() => void handleDeleteSegment(seg.id)}
                          aria-label={`Delete segment ${seg.id}`}
                          className="min-h-[44px] min-w-[44px] rounded-lg p-1.5 text-rose-700 hover:bg-rose-100"
                        >
                          <Trash2 className="h-4 w-4" aria-hidden="true" />
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}

              {canVerifyNow && (
                <form
                  onSubmit={(e) => void handleAddSegment(e)}
                  className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs"
                >
                  <p className="font-bold text-slate-800">
                    {t("assessor.evidence.addSegmentHeading")}
                  </p>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="block space-y-1 sm:col-span-2">
                      <span className="font-semibold text-slate-700">
                        {t("assessor.evidence.criterionLabel")}
                      </span>
                      <select
                        value={segCriterionId}
                        onChange={(e) => setSegCriterionId(e.target.value)}
                        className="min-h-[38px] w-full rounded-lg border border-slate-300 bg-white px-2.5"
                      >
                        {pinnedCriteria.map((c) => (
                          <option key={c.id} value={String(c.id)}>
                            {c.criterion_code}
                            {c.id === evidence.criterion_id ? " (Primary)" : " (Informational)"} —{" "}
                            {c.description.slice(0, 60)}
                          </option>
                        ))}
                      </select>
                    </label>

                    <label className="block space-y-1">
                      <span className="font-semibold text-slate-700">
                        {t("assessor.evidence.startSecLabel")}
                      </span>
                      <div className="flex gap-1.5">
                        <input
                          type="number"
                          min={0}
                          value={segStart}
                          onChange={(e) => setSegStart(e.target.value)}
                          className="min-h-[38px] w-full rounded-lg border border-slate-300 bg-white px-2.5"
                        />
                        <Button
                          type="button"
                          variant="secondary"
                          aria-label={t("assessor.evidence.setStartFromPlayer", {
                            defaultValue: "Set start time from current player position",
                          })}
                          onClick={() => setSegStart(String(Math.max(0, Math.floor(currentTime))))}
                        >
                          <Clock className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                      </div>
                    </label>

                    <label className="block space-y-1">
                      <span className="font-semibold text-slate-700">
                        {t("assessor.evidence.endSecLabel")}
                      </span>
                      <div className="flex gap-1.5">
                        <input
                          type="number"
                          min={1}
                          value={segEnd}
                          onChange={(e) => setSegEnd(e.target.value)}
                          className="min-h-[38px] w-full rounded-lg border border-slate-300 bg-white px-2.5"
                        />
                        <Button
                          type="button"
                          variant="secondary"
                          aria-label={t("assessor.evidence.setEndFromPlayer", {
                            defaultValue: "Set end time from current player position",
                          })}
                          onClick={() => {
                            const sVal = Math.max(0, Number(segStart) || 0);
                            setSegEnd(String(Math.max(sVal + 1, Math.ceil(currentTime))));
                          }}
                        >
                          <Clock className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                      </div>
                    </label>

                    <label className="block space-y-1 sm:col-span-2">
                      <span className="font-semibold text-slate-700">
                        {t("assessor.evidence.segmentLabelField")}
                      </span>
                      <input
                        type="text"
                        maxLength={120}
                        value={segLabel}
                        onChange={(e) => setSegLabel(e.target.value)}
                        placeholder={t("assessor.evidence.segmentLabelPlaceholder")}
                        className="min-h-[38px] w-full rounded-lg border border-slate-300 bg-white px-2.5"
                      />
                    </label>
                  </div>

                  {segError && <p className="font-semibold text-rose-700">{segError}</p>}

                  <Button type="submit" variant="secondary" disabled={segSubmitting}>
                    <Plus className="h-4 w-4" aria-hidden="true" />
                    <span>{t("assessor.evidence.addSegmentBtn")}</span>
                  </Button>
                </form>
              )}
            </section>
          )}
        </div>

        {/* Right: Criterion Rubric + Decision + Comments + History */}
        <div className="space-y-5 lg:col-span-5">
          {/* Criterion & Rubric Reference */}
          {primaryCriterion && (
            <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-xs font-bold text-slate-700">
                  {primaryCriterion.criterion_code}
                </span>
                <StatusChip label={primaryCriterion.scoring_type} tone="neutral" />
                {primaryCriterion.mandatory && (
                  <StatusChip label={t("assessor.checklist.mandatoryChip")} tone="info" />
                )}
                {primaryCriterion.safety_critical && (
                  <StatusChip label={t("assessor.checklist.safetyChip")} tone="danger" />
                )}
              </div>
              <p className="mt-2 text-sm font-semibold text-slate-900">
                {primaryCriterion.description}
              </p>
              {primaryCriterion.rubric && (
                <div className="mt-3 rounded-xl border border-slate-100 bg-slate-50 p-3 text-xs">
                  <p className="font-bold text-slate-800">{primaryCriterion.rubric.title}</p>
                  <ul className="mt-1.5 space-y-1 text-slate-700">
                    {primaryCriterion.rubric.levels.map((lvl) => (
                      <li key={lvl.id}>
                        <strong>
                          {lvl.label}
                          {lvl.score_value !== null ? ` (${lvl.score_value})` : ""}
                          {lvl.outcome_value ? ` [${lvl.outcome_value}]` : ""}:
                        </strong>{" "}
                        {lvl.description}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </section>
          )}

          {/* Advisory Extended Integrity Signals (worth a second look, never blocks) */}
          {(historyQuery.data?.integrity_flags ?? []).length > 0 && (
            <section
              aria-label={t("assessor.evidence.integritySignalsHeading", {
                defaultValue: "Worth a second look — advisory integrity signals",
              })}
              className="rounded-2xl border border-amber-300 bg-amber-50 p-5 shadow-sm"
            >
              <h2 className="flex items-center gap-2 text-base font-bold text-amber-950">
                <ShieldAlert className="h-5 w-5 text-amber-800" aria-hidden="true" />
                <span>
                  {t("assessor.evidence.integritySignalsHeading", {
                    defaultValue: "Worth a second look (Advisory)",
                  })}
                </span>
              </h2>
              <p className="mt-1 text-xs text-amber-900">
                {t("assessor.evidence.integrityInnocentCauses", {
                  defaultValue:
                    "Advisory only and never blocks verification or scoring. Shared devices at assessment camps, clock offsets, or offline sync delays can trigger these cleanly.",
                })}
              </p>
              <ul className="mt-3 space-y-2">
                {historyQuery.data?.integrity_flags?.map((flag) => (
                  <li
                    key={flag.id}
                    className="rounded-xl border border-amber-200 bg-white p-3 text-xs text-slate-900"
                  >
                    <p className="font-bold text-amber-950">{flag.flag_type}</p>
                    <p className="mt-0.5 text-slate-800">{flag.explanation}</p>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {/* Decision Panel */}
          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <h2 className="text-base font-bold text-slate-900">
              {t("assessor.evidence.verificationDecisionHeading")}
            </h2>

            {!isPendingVerification ? (
              <div className="mt-3 space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs">
                <div className="flex items-center gap-2 font-semibold text-slate-800">
                  <CheckCircle2 className="h-4 w-4 text-slate-700" aria-hidden="true" />
                  <span>{statusChip.label}</span>
                </div>
                {(evidence.status === "REJECTED" ||
                  evidence.status === "ADDITIONAL_EVIDENCE_REQUIRED") && (
                  <Link
                    to={`/assessor/candidates/${assignmentId}/evidence?criterionId=${evidence.criterion_id}&replaceEvidenceId=${evidence.id}`}
                    className="inline-flex min-h-[38px] items-center rounded-xl bg-brand-600 px-3 py-1.5 font-semibold text-white hover:bg-brand-700"
                  >
                    {t("assessor.evidence.uploadReplacementBtn")}
                  </Link>
                )}
                {evidence.status === "VERIFIED" && (
                  <p className="text-slate-600">
                    {t("assessor.evidence.verifiedLockedNotice", {
                      defaultValue:
                        "Accepted evidence cannot be replaced directly.",
                    })}
                  </p>
                )}
              </div>
            ) : !assignmentAllowsDecision ? (
              <p className="mt-2 text-xs text-slate-600">
                {t("assessor.evidence.assignmentClosedForVerify")}
              </p>
            ) : (
              <form onSubmit={handleDecisionFormSubmit} className="mt-3 space-y-3 text-xs">
                <div className="space-y-2">
                  {(
                    [
                      {
                        value: "VERIFIED" as const,
                        label: t("assessor.evidence.decisionVerifiedOption", {
                          defaultValue: "Accepted as evidence for this criterion",
                        }),
                      },
                      {
                        value: "ADDITIONAL_EVIDENCE_REQUIRED" as const,
                        label: t("assessor.evidence.decisionAdditionalOption", {
                          defaultValue: "More evidence needed",
                        }),
                      },
                      {
                        value: "REJECTED" as const,
                        label: t("assessor.evidence.decisionRejectedOption", {
                          defaultValue: "Not accepted",
                        }),
                      },
                    ] as const
                  ).map((opt) => (
                    <label
                      key={opt.value}
                      className="flex cursor-pointer items-center gap-2.5 rounded-xl border border-slate-200 p-2.5 font-semibold text-slate-800 hover:bg-slate-50"
                    >
                      <input
                        type="radio"
                        name="verify-decision"
                        value={opt.value}
                        checked={selectedDecision === opt.value}
                        onChange={() => {
                          setSelectedDecision(opt.value);
                          setConfirmRejectOpen(false);
                          setDecisionError(null);
                        }}
                        className="h-4 w-4"
                      />
                      <span>{opt.label}</span>
                    </label>
                  ))}
                </div>

                <label className="block space-y-1">
                  <span className="font-semibold text-slate-700">
                    {selectedDecision === "VERIFIED"
                      ? t("assessor.evidence.decisionCommentOptional")
                      : t("assessor.evidence.decisionCommentRequiredLabel")}
                  </span>
                  <textarea
                    rows={3}
                    maxLength={1000}
                    value={decisionComment}
                    onChange={(e) => setDecisionComment(e.target.value)}
                    placeholder={t("assessor.evidence.decisionCommentPlaceholder")}
                    className="w-full rounded-xl border border-slate-300 px-3 py-2 text-xs"
                  />
                </label>

                {decisionError && (
                  <p role="alert" className="font-semibold text-rose-700">
                    {decisionError}
                  </p>
                )}

                {confirmRejectOpen && (
                  <div className="space-y-2 rounded-xl border border-rose-300 bg-rose-50 p-3 text-rose-950">
                    <p className="font-bold">
                      {t("assessor.evidence.confirmRejectHeading", {
                        defaultValue: "Confirm marking this evidence as Not accepted?",
                      })}
                    </p>
                    <p>{t("assessor.evidence.confirmRejectNote")}</p>
                    <div className="flex gap-2">
                      <Button
                        type="button"
                        variant="danger"
                        disabled={decisionSubmitting}
                        onClick={() => void submitDecision("REJECTED")}
                      >
                        {t("assessor.evidence.confirmRejectBtn")}
                      </Button>
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() => setConfirmRejectOpen(false)}
                      >
                        {t("common.cancel", { defaultValue: "Cancel" })}
                      </Button>
                    </div>
                  </div>
                )}

                {!confirmRejectOpen && (
                  <Button type="submit" variant="primary" disabled={decisionSubmitting}>
                    {t("assessor.evidence.submitDecisionBtn")}
                  </Button>
                )}
              </form>
            )}
          </section>

          {/* Plain-Text Comments */}
          <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
              <MessageSquare className="h-4 w-4 text-brand-600" aria-hidden="true" />
              <span>{t("assessor.evidence.commentsHeading")}</span>
            </h2>

            {(historyQuery.data?.comments ?? []).length === 0 ? (
              <p className="text-xs text-slate-500">{t("assessor.evidence.noCommentsYet")}</p>
            ) : (
              <ul className="space-y-2">
                {historyQuery.data?.comments.map((c) => (
                  <li
                    key={c.id}
                    className="rounded-xl border border-slate-200 bg-slate-50 p-2.5 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-600">
                      <span className="font-semibold text-slate-800">
                        {c.author_name ?? `User #${c.author_id}`}
                      </span>
                      <div className="flex items-center gap-2">
                        {c.at_sec !== null && (
                          <button
                            type="button"
                            onClick={() => seekTo(c.at_sec!)}
                            className="rounded bg-brand-100 px-1.5 py-0.5 font-mono font-bold text-brand-900 hover:bg-brand-200"
                          >
                            @{formatClock(c.at_sec)}
                          </button>
                        )}
                        <span>{new Date(c.created_at).toLocaleString()}</span>
                      </div>
                    </div>
                    <p className="mt-1 whitespace-pre-wrap text-slate-900">{c.body}</p>
                  </li>
                ))}
              </ul>
            )}

            {assignmentAllowsDecision &&
              !["UPLOADING", "UPLOAD_FAILED", "PROCESSING_FAILED", "SUPERSEDED"].includes(
                evidence.status,
              ) && (
                <form onSubmit={(e) => void handleAddComment(e)} className="space-y-2 text-xs">
                  {(evidence.type === "VIDEO" || evidence.type === "AUDIO") && (
                    <label className="inline-flex items-center gap-2 font-medium text-slate-700">
                      <input
                        type="checkbox"
                        checked={attachAtTime}
                        onChange={(e) => setAttachAtTime(e.target.checked)}
                        className="h-4 w-4 rounded border-slate-300"
                      />
                      <span>
                        {t("assessor.evidence.attachTimestampLabel", {
                          time: formatClock(currentTime),
                        })}
                      </span>
                    </label>
                  )}
                  <textarea
                    rows={2}
                    maxLength={1000}
                    value={commentBody}
                    onChange={(e) => setCommentBody(e.target.value)}
                    placeholder={t("assessor.evidence.addCommentPlaceholder")}
                    className="w-full rounded-xl border border-slate-300 px-3 py-2 text-xs"
                  />
                  <Button
                    type="submit"
                    variant="secondary"
                    disabled={!commentBody.trim() || commentSubmitting}
                  >
                    {t("assessor.evidence.addCommentBtn")}
                  </Button>
                </form>
              )}
          </section>

          {/* Decision & Audit History */}
          <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <h2 className="text-base font-bold text-slate-900">
              {t("assessor.evidence.historyHeading")}
            </h2>
            {(historyQuery.data?.verifications ?? []).length === 0 ? (
              <p className="text-xs text-slate-500">{t("assessor.evidence.noDecisionsYet")}</p>
            ) : (
              <ul className="space-y-2">
                {historyQuery.data?.verifications.map((ver) => {
                  const chip = verificationStatusLabel(ver.decision, t);
                  return (
                    <li
                      key={ver.id}
                      className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusChip label={chip.label} tone={chip.tone} />
                        {ver.decided_after_submission && (
                          <StatusChip
                            label={t("assessor.evidence.decidedAfterSubmissionBadge", {
                              defaultValue: "Decided after submission",
                            })}
                            tone="warning"
                          />
                        )}
                      </div>
                      <p className="mt-1 text-[11px] text-slate-600">
                        {ver.verifier_name ?? `Assessor #${ver.verifier_id}`} ·{" "}
                        {new Date(ver.created_at).toLocaleString()}
                      </p>
                      {ver.comment && (
                        <p className="mt-1.5 whitespace-pre-wrap text-slate-900">{ver.comment}</p>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}

            {deletedSegments.length > 0 && (
              <div className="border-t border-slate-100 pt-2 text-[11px] text-slate-600">
                <p className="font-semibold">{t("assessor.evidence.deletedSegmentsHeading")}</p>
                <ul className="mt-1 space-y-1">
                  {deletedSegments.map((ds) => (
                    <li key={ds.id}>
                      {ds.criterion_code} ({formatClock(ds.start_sec)}–{formatClock(ds.end_sec)}) ·
                      removed {ds.deleted_at ? new Date(ds.deleted_at).toLocaleString() : ""}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
