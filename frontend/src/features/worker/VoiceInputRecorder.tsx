import { useEffect, useRef, useState } from "react";
import { Check, Loader2, Mic, ShieldAlert, Square, X } from "lucide-react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { enqueueAudioTranscription, fetchAITaskStatus } from "./api";

interface VoiceInputRecorderProps {
  hasMediaConsent: boolean;
  hasAiConsent: boolean;
  onUseTranscript: (text: string) => void;
  pollDelaysMs?: number[];
}

const DEFAULT_POLL_DELAYS_MS = [1000, 2000, 3000, 4000, 5000, 5000, 5000, 5000];

function pickExtensionForMime(mimeType: string): string {
  const lower = mimeType.toLowerCase();
  if (lower.includes("ogg")) return ".ogg";
  if (lower.includes("mp4") || lower.includes("m4a")) return ".m4a";
  if (lower.includes("wav")) return ".wav";
  if (lower.includes("mpeg") || lower.includes("mp3")) return ".mp3";
  return ".webm";
}

export function VoiceInputRecorder({
  hasMediaConsent,
  hasAiConsent,
  onUseTranscript,
  pollDelaysMs = DEFAULT_POLL_DELAYS_MS,
}: VoiceInputRecorderProps) {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [language, setLanguage] = useState<"auto" | "ta" | "en">("auto");
  const [stage, setStage] = useState<
    "IDLE" | "RECORDING" | "UPLOADING" | "POLLING" | "READY" | "ERROR"
  >("IDLE");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [transcript, setTranscript] = useState("");
  const [audioPreviewUrl, setAudioPreviewUrl] = useState<string | null>(null);

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const cancelledRef = useRef(false);
  const previewUrlRef = useRef<string | null>(null);

  const stopAllTracks = () => {
    const stream = mediaStreamRef.current;
    if (stream) {
      stream.getTracks().forEach((track) => track.stop());
      mediaStreamRef.current = null;
    }
  };

  const revokePreviewUrl = () => {
    if (previewUrlRef.current) {
      if (typeof URL.revokeObjectURL === "function") {
        URL.revokeObjectURL(previewUrlRef.current);
      }
      previewUrlRef.current = null;
      setAudioPreviewUrl(null);
    }
  };

  useEffect(() => {
    return () => {
      cancelledRef.current = true;
      const recorder = mediaRecorderRef.current;
      if (recorder && recorder.state !== "inactive") {
        try {
          recorder.stop();
        } catch {
          // Ignore recorder stop error during unmount
        }
      }
      stopAllTracks();
      revokePreviewUrl();
    };
  }, []);

  const isSupported =
    typeof navigator !== "undefined" &&
    Boolean(navigator.mediaDevices?.getUserMedia) &&
    typeof window !== "undefined" &&
    typeof window.MediaRecorder !== "undefined";

  const pollUntilDone = async (taskId: string) => {
    setStage("POLLING");
    for (const delayMs of pollDelaysMs) {
      if (cancelledRef.current) return;
      await new Promise((resolve) => setTimeout(resolve, delayMs));
      if (cancelledRef.current) return;

      const task = await fetchAITaskStatus(taskId);
      if (task.status === "COMPLETED") {
        setTranscript(task.result?.text ?? "");
        setStage("READY");
        return;
      }
      if (task.status === "FAILED") {
        throw new Error(task.error_message || t("worker.voice.failed"));
      }
    }
    throw new Error(t("worker.voice.failed"));
  };

  const handleUploadAndPoll = async (blob: Blob, mimeType: string) => {
    if (cancelledRef.current) return;
    setStage("UPLOADING");
    setErrorMsg(null);
    try {
      const ext = pickExtensionForMime(mimeType);
      const queued = await enqueueAudioTranscription(blob, `voice${ext}`, language);
      await pollUntilDone(queued.task_id);
    } catch (err) {
      const mapped = mapApiError(err);
      setStage("ERROR");
      setErrorMsg(mapped.message || t("worker.voice.failed"));
      pushToast({
        variant: "error",
        title: t("worker.voice.title"),
        message: mapped.message || t("worker.voice.failed"),
        traceId: mapped.traceId,
        code: mapped.code,
        status: mapped.status,
      });
    }
  };

  const handleStartRecording = async () => {
    setErrorMsg(null);
    revokePreviewUrl();
    cancelledRef.current = false;

    if (!isSupported) {
      setStage("ERROR");
      setErrorMsg(t("worker.voice.unsupported"));
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamRef.current = stream;
      chunksRef.current = [];

      const recorder = new MediaRecorder(stream);
      mediaRecorderRef.current = recorder;

      recorder.ondataavailable = (event: BlobEvent) => {
        if (event.data && event.data.size > 0) {
          chunksRef.current.push(event.data);
        }
      };

      recorder.onstop = () => {
        stopAllTracks();
        if (cancelledRef.current) {
          chunksRef.current = [];
          return;
        }
        const mimeType = recorder.mimeType || "audio/webm";
        const blob = new Blob(chunksRef.current, { type: mimeType });
        chunksRef.current = [];
        if (typeof URL.createObjectURL === "function") {
          const url = URL.createObjectURL(blob);
          previewUrlRef.current = url;
          setAudioPreviewUrl(url);
        }
        void handleUploadAndPoll(blob, mimeType);
      };

      recorder.start();
      setStage("RECORDING");
    } catch (err) {
      stopAllTracks();
      setStage("ERROR");
      if (err instanceof DOMException && (err.name === "NotAllowedError" || err.name === "PermissionDeniedError")) {
        setErrorMsg(t("worker.voice.permissionDenied"));
      } else {
        setErrorMsg(t("worker.voice.unsupported"));
      }
    }
  };

  const handleStopRecording = () => {
    const recorder = mediaRecorderRef.current;
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
    }
    stopAllTracks();
  };

  const handleCancelRecording = () => {
    cancelledRef.current = true;
    const recorder = mediaRecorderRef.current;
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
    }
    stopAllTracks();
    revokePreviewUrl();
    setStage("IDLE");
    setErrorMsg(null);
  };

  const missingConsents = !hasMediaConsent || !hasAiConsent;

  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-2 text-base font-bold text-slate-900">
            <Mic className="h-5 w-5 text-brand-600" aria-hidden="true" />
            <span>{t("worker.voice.title")}</span>
          </h3>
          <p className="mt-0.5 text-sm text-slate-600">{t("worker.voice.subtitle")}</p>
        </div>

        <div>
          <label htmlFor="voice-lang" className="sr-only">
            {t("worker.voice.language")}
          </label>
          <select
            id="voice-lang"
            value={language}
            onChange={(e) => setLanguage(e.target.value as "auto" | "ta" | "en")}
            className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium"
          >
            <option value="auto">{t("worker.voice.auto")}</option>
            <option value="ta">{t("language.ta")}</option>
            <option value="en">{t("language.en")}</option>
          </select>
        </div>
      </div>

      {missingConsents ? (
        <div
          role="alert"
          className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950"
        >
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-5 w-5 shrink-0 text-amber-700" aria-hidden="true" />
            <span>{t("worker.voice.consentRequired")}</span>
          </div>
          <Link
            to="/worker/profile#consents"
            className="inline-flex min-h-[40px] items-center rounded-xl bg-amber-700 px-3.5 py-2 text-sm font-semibold text-white hover:bg-amber-800"
          >
            {t("worker.voice.goToConsents")}
          </Link>
        </div>
      ) : !isSupported ? (
        <p role="alert" className="mt-3 rounded-xl bg-amber-50 p-3 text-sm text-amber-900">
          {t("worker.voice.unsupported")}
        </p>
      ) : (
        <div className="mt-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            {stage === "IDLE" || stage === "READY" || stage === "ERROR" ? (
              <Button
                variant="secondary"
                onClick={() => void handleStartRecording()}
                icon={<Mic className="h-5 w-5 text-rose-600" />}
              >
                {t("worker.voice.startRecording")}
              </Button>
            ) : stage === "RECORDING" ? (
              <>
                <Button
                  variant="danger"
                  onClick={handleStopRecording}
                  icon={<Square className="h-5 w-5" />}
                >
                  {t("worker.voice.stopRecording")}
                </Button>
                <Button
                  variant="ghost"
                  onClick={handleCancelRecording}
                  icon={<X className="h-5 w-5" />}
                >
                  {t("worker.voice.cancelRecording")}
                </Button>
                <span className="text-sm font-semibold text-rose-700">
                  {t("worker.voice.recording")}
                </span>
              </>
            ) : (
              <div className="flex items-center gap-2 text-sm font-semibold text-brand-700">
                <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
                <span>
                  {stage === "UPLOADING"
                    ? t("worker.voice.uploading")
                    : t("worker.voice.processing")}
                </span>
                <Button variant="ghost" onClick={handleCancelRecording}>
                  {t("worker.voice.cancelRecording")}
                </Button>
              </div>
            )}
          </div>

          {errorMsg && (
            <p role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">
              {errorMsg}
            </p>
          )}

          {audioPreviewUrl && (
            <audio controls src={audioPreviewUrl} className="w-full" />
          )}

          {(stage === "READY" || transcript) && (
            <div className="space-y-2 rounded-xl border border-slate-200 bg-white p-3">
              <label
                htmlFor="voice-transcript"
                className="block text-sm font-semibold text-slate-800"
              >
                {t("worker.voice.transcriptLabel")}
              </label>
              <textarea
                id="voice-transcript"
                rows={3}
                value={transcript}
                onChange={(e) => setTranscript(e.target.value)}
                className="w-full rounded-xl border border-slate-300 p-2.5 text-base"
              />
              <Button
                variant="primary"
                onClick={() => onUseTranscript(transcript)}
                icon={<Check className="h-5 w-5" />}
              >
                {t("worker.voice.useTranscript")}
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
