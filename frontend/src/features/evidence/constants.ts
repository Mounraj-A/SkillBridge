import { EvidenceType, VideoQualityPreset } from "./types";

export const MAX_SIZE_BYTES_BY_TYPE: Record<EvidenceType, number> = {
  VIDEO: 500 * 1024 * 1024, // 500 MB (matches backend MAX_VIDEO_SIZE_BYTES)
  PHOTO: 15 * 1024 * 1024, // 15 MB (matches backend MAX_PHOTO_SIZE_BYTES)
  AUDIO: 50 * 1024 * 1024, // 50 MB (matches backend MAX_AUDIO_SIZE_BYTES)
  DOC: 20 * 1024 * 1024, // 20 MB (matches backend MAX_DOCUMENT_SIZE_BYTES)
};

export const MAX_VIDEO_DURATION_SEC = 900; // Matches backend MEDIA_MAX_DURATION_SEC (15 minutes)
export const VIDEO_WARNING_REMAINING_SEC = 60;

export const MIN_CHUNK_BYTES = 256 * 1024; // 256 KB
export const MAX_CHUNK_BYTES = 8 * 1024 * 1024; // 8 MB
export const DEFAULT_STANDARD_CHUNK_BYTES = 1024 * 1024; // 1 MB
export const DEFAULT_LOW_BANDWIDTH_CHUNK_BYTES = 256 * 1024; // 256 KB

export const VIDEO_QUALITY_PRESETS: Record<
  VideoQualityPreset,
  {
    width: number;
    height: number;
    videoBitsPerSecond: number;
    audioBitsPerSecond: number;
  }
> = {
  LOW_BANDWIDTH: {
    width: 640,
    height: 360,
    videoBitsPerSecond: 400_000,
    audioBitsPerSecond: 64_000,
  },
  STANDARD: {
    width: 1280,
    height: 720,
    videoBitsPerSecond: 1_500_000,
    audioBitsPerSecond: 96_000,
  },
};

export const DOCX_MIME =
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

const CANONICAL_MIME_MAP: Record<EvidenceType, Record<string, string>> = {
  VIDEO: {
    "video/mp4": "video/mp4",
    "application/mp4": "video/mp4",
    "video/quicktime": "video/quicktime",
    "video/webm": "video/webm",
    "video/3gpp": "video/3gpp",
  },
  PHOTO: {
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
    "image/png": "image/png",
    "image/heic": "image/heic",
    "image/heif": "image/heic",
  },
  AUDIO: {
    "audio/mpeg": "audio/mpeg",
    "audio/mp3": "audio/mpeg",
    "audio/mp4": "audio/mp4",
    "audio/x-m4a": "audio/mp4",
    "audio/m4a": "audio/mp4",
    "audio/webm": "audio/webm",
    "video/webm": "audio/webm",
  },
  DOC: {
    "application/pdf": "application/pdf",
    [DOCX_MIME]: DOCX_MIME,
    "application/zip": DOCX_MIME,
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
  },
};

export const ACCEPT_ATTRIBUTE_BY_TYPE: Record<EvidenceType, string> = {
  VIDEO: ".mp4,.mov,.webm,.3gp,video/mp4,video/quicktime,video/webm,video/3gpp",
  PHOTO: ".jpg,.jpeg,.png,.heic,.heif,image/jpeg,image/png,image/heic,image/heif",
  AUDIO: ".mp3,.m4a,.mp4,.webm,audio/mpeg,audio/mp4,audio/webm",
  DOC: `.pdf,.docx,.jpg,.jpeg,application/pdf,${DOCX_MIME},image/jpeg`,
};

/**
 * Strip codec/charset parameters (e.g. ``video/webm;codecs=vp9`` -> ``video/webm``)
 * and map to the canonical MIME accepted by the backend allowlist.
 */
export function normalizeDeclaredMime(evidenceType: EvidenceType, rawMime: string): string | null {
  const base = rawMime.split(";", 1)[0]?.trim().toLowerCase() ?? "";
  if (!base) return null;
  return CANONICAL_MIME_MAP[evidenceType][base] ?? null;
}

export function inferMimeFromFilename(
  evidenceType: EvidenceType,
  filename: string,
): string | null {
  const lower = filename.trim().toLowerCase();
  const dotIdx = lower.lastIndexOf(".");
  const ext = dotIdx >= 0 ? lower.slice(dotIdx) : "";
  const mapByType: Record<EvidenceType, Record<string, string>> = {
    VIDEO: { ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".3gp": "video/3gpp" },
    PHOTO: { ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".heic": "image/heic", ".heif": "image/heic" },
    AUDIO: { ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".webm": "audio/webm" },
    DOC: { ".pdf": "application/pdf", ".docx": DOCX_MIME, ".jpg": "image/jpeg", ".jpeg": "image/jpeg" },
  };
  return mapByType[evidenceType][ext] ?? null;
}

export function pickSupportedVideoRecorderMime(): string {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return "video/webm";
  }
  const candidates = [
    "video/mp4;codecs=avc1.42E01E,mp4a.40.2",
    "video/mp4",
    "video/webm;codecs=vp9,opus",
    "video/webm;codecs=vp8,opus",
    "video/webm",
  ];
  for (const candidate of candidates) {
    if (MediaRecorder.isTypeSupported(candidate)) {
      return candidate;
    }
  }
  return "";
}

export function pickSupportedAudioRecorderMime(): string {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return "audio/webm";
  }
  const candidates = ["audio/mp4", "audio/webm;codecs=opus", "audio/webm", "video/webm"];
  for (const candidate of candidates) {
    if (MediaRecorder.isTypeSupported(candidate)) {
      return candidate;
    }
  }
  return "";
}

export function validateClientEvidenceFile(
  evidenceType: EvidenceType,
  file: { name: string; type: string; size: number },
): { ok: true; canonicalMime: string } | { ok: false; code: "EMPTY" | "TOO_LARGE" | "UNSUPPORTED_TYPE"; maxBytes: number } {
  const maxBytes = MAX_SIZE_BYTES_BY_TYPE[evidenceType];
  if (file.size <= 0) {
    return { ok: false, code: "EMPTY", maxBytes };
  }
  if (file.size > maxBytes) {
    return { ok: false, code: "TOO_LARGE", maxBytes };
  }
  const canonicalMime =
    normalizeDeclaredMime(evidenceType, file.type) ?? inferMimeFromFilename(evidenceType, file.name);
  if (!canonicalMime) {
    return { ok: false, code: "UNSUPPORTED_TYPE", maxBytes };
  }
  return { ok: true, canonicalMime };
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val >= 10 || idx === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
}
