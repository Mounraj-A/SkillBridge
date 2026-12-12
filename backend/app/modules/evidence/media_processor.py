import json
import math
import os
import re
import shutil
import subprocess
import warnings
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal

import cv2
import pillow_heif
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import settings

pillow_heif.register_heif_opener()


class MediaDefectError(RuntimeError):
    """Permanent defect in uploaded media content (maps to UPLOAD_FAILED)."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message


class MediaTechnicalError(RuntimeError):
    """Retryable infrastructure/runtime processing error (maps to PROCESSING_FAILED)."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message


DurationSource = Literal["header", "packets", "decode"]

_FFMPEG_TIME_RE = re.compile(r"time=(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")


@dataclass(frozen=True)
class ProbeSummary:
    """Validated ffprobe metadata summary for VIDEO or AUDIO files."""

    duration_sec: float
    duration_source: DurationSource
    width: int | None
    height: int | None
    fps: float | None
    video_codec: str | None
    audio_codec: str | None
    has_audio: bool
    bitrate: int | None
    raw_probe: dict[str, Any]


@dataclass(frozen=True)
class ProcessedMediaResult:
    """Generated local derivative paths + metadata ready for MinIO upload."""

    probe: dict[str, Any]
    playback_path: str | None
    playback_mime: str | None
    playback_ext: str | None
    thumbnail_paths: list[str]
    quality_flags: list[str]


def check_free_disk(target_dir: str, input_size_bytes: int) -> None:
    """Ensure sufficient temporary disk space before downloading/transcoding large files."""
    required = max(settings.MEDIA_MIN_FREE_DISK_BYTES, input_size_bytes * 3 + 16 * 1024 * 1024)
    free_bytes = shutil.disk_usage(target_dir).free
    if free_bytes < required:
        raise MediaTechnicalError(
            "INSUFFICIENT_DISK",
            f"Insufficient free disk space ({free_bytes} < {required} bytes) for media processing.",
        )


def _run_subprocess(cmd: list[str], *, timeout_seconds: int) -> subprocess.CompletedProcess[str]:
    """Execute a subprocess safely with shell=False and a hard kill timeout."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        proc.communicate()
        raise MediaTechnicalError(
            "SUBPROCESS_TIMEOUT",
            f"Media command '{cmd[0]}' exceeded timeout ({timeout_seconds}s) and was killed.",
        ) from exc
    return subprocess.CompletedProcess(
        args=cmd,
        returncode=proc.returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _parse_fps(raw_rate: str | None) -> float | None:
    if not raw_rate or raw_rate in {"0/0", "0"}:
        return None
    try:
        val = float(Fraction(raw_rate))
        return round(val, 3) if math.isfinite(val) and val > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def _parse_positive_float(raw_val: Any) -> float | None:
    if raw_val is None:
        return None
    text = str(raw_val).strip()
    if not text or text.upper() == "N/A":
        return None
    try:
        val = float(text)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val <= 0.0:
        return None
    return val


def _parse_non_negative_float(raw_val: Any) -> float | None:
    if raw_val is None:
        return None
    text = str(raw_val).strip()
    if not text or text.upper() == "N/A":
        return None
    try:
        val = float(text)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val < 0.0:
        return None
    return val


def _probe_duration_from_packets(local_path: str, *, evidence_type: str) -> float | None:
    """
    Bounded fallback #1: read packet timestamps via ffprobe up to
    ``MEDIA_MAX_DURATION_SEC + 2`` seconds without unbounded scanning.
    Propagates ``MediaTechnicalError`` on subprocess timeout.
    """
    select_spec = "v:0" if evidence_type == "VIDEO" else "a:0"
    read_interval = f"%+{int(settings.MEDIA_MAX_DURATION_SEC) + 2}"
    cmd = [
        "ffprobe",
        "-hide_banner",
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-probesize",
        str(settings.FFMPEG_PROBESIZE_BYTES),
        "-analyzeduration",
        str(settings.FFMPEG_ANALYZEDURATION_US),
        "-count_packets",
        "-select_streams",
        select_spec,
        "-read_intervals",
        read_interval,
        "-show_entries",
        "stream=duration,nb_read_packets,avg_frame_rate:packet=pts_time,dts_time,duration_time",
        "-of",
        "json",
        local_path,
    ]
    res = _run_subprocess(cmd, timeout_seconds=settings.FFPROBE_PACKET_DURATION_TIMEOUT_SECONDS)
    if res.returncode != 0:
        return None

    try:
        parsed = json.loads(res.stdout or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None

    streams = parsed.get("streams") or []
    if isinstance(streams, list) and streams and isinstance(streams[0], dict):
        stream_dur = _parse_positive_float(streams[0].get("duration"))
        if stream_dur is not None:
            return stream_dur

    packets = parsed.get("packets") or []
    first_ts: float | None = None
    max_end: float | None = None
    if isinstance(packets, list):
        for pkt in packets:
            if not isinstance(pkt, dict):
                continue
            ts = _parse_non_negative_float(pkt.get("pts_time"))
            if ts is None:
                ts = _parse_non_negative_float(pkt.get("dts_time"))
            if ts is None:
                continue
            pkt_dur = _parse_non_negative_float(pkt.get("duration_time")) or 0.0
            if first_ts is None:
                first_ts = ts
            end_ts = ts + pkt_dur
            if max_end is None or end_ts > max_end:
                max_end = end_ts

    if max_end is not None:
        base_offset = first_ts if (first_ts is not None and first_ts > 1.0) else 0.0
        computed = max_end - base_offset
        if math.isfinite(computed) and computed > 0.0:
            return round(computed, 3)

    if isinstance(streams, list) and streams and isinstance(streams[0], dict):
        raw_cnt = streams[0].get("nb_read_packets")
        fps = _parse_fps(streams[0].get("avg_frame_rate"))
        if raw_cnt is not None and str(raw_cnt).isdigit() and int(raw_cnt) > 0 and fps:
            return round(int(raw_cnt) / fps, 3)

    return None


def _probe_duration_via_null_decode(local_path: str) -> float | None:
    """
    Bounded fallback #2: decode up to ``MEDIA_MAX_DURATION_SEC + 1`` seconds to FFmpeg null muxer
    and parse the final reported ``time=HH:MM:SS.xx`` from stderr.
    Propagates ``MediaTechnicalError`` on subprocess timeout.
    """
    cap_seconds = int(settings.MEDIA_MAX_DURATION_SEC) + 1
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-protocol_whitelist",
        "file",
        "-threads",
        str(settings.FFMPEG_THREADS),
        "-i",
        local_path,
        "-t",
        str(cap_seconds),
        "-f",
        "null",
        "-",
    ]
    res = _run_subprocess(cmd, timeout_seconds=settings.FFMPEG_NULL_DECODE_TIMEOUT_SECONDS)
    if res.returncode != 0:
        return None

    matches = _FFMPEG_TIME_RE.findall(res.stderr or "")
    if not matches:
        return None

    hours_s, mins_s, secs_s = matches[-1]
    try:
        total = int(hours_s) * 3600 + int(mins_s) * 60 + float(secs_s)
    except ValueError:
        return None
    if not math.isfinite(total) or total <= 0.0:
        return None
    return round(total, 3)


def check_duration_mismatch(
    client_duration_sec: int | None, probed_duration_sec: float
) -> bool:
    """Return True when client-declared duration significantly disagrees with server probe."""
    if client_duration_sec is None or client_duration_sec < 0:
        return False
    threshold = max(settings.MEDIA_DURATION_MISMATCH_ABS_SECONDS, 0.25 * probed_duration_sec)
    return abs(float(client_duration_sec) - float(probed_duration_sec)) >= threshold


def probe_media_file(local_path: str, *, evidence_type: str) -> ProbeSummary:
    """Run ffprobe with file-only protocol restriction and validate streams & limits."""
    cmd = [
        "ffprobe",
        "-hide_banner",
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-probesize",
        str(settings.FFMPEG_PROBESIZE_BYTES),
        "-analyzeduration",
        str(settings.FFMPEG_ANALYZEDURATION_US),
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        local_path,
    ]
    res = _run_subprocess(cmd, timeout_seconds=settings.FFPROBE_TIMEOUT_SECONDS)
    if res.returncode != 0:
        raise MediaDefectError(
            "UNREADABLE_MEDIA",
            f"ffprobe failed on uploaded {evidence_type.lower()}: {res.stderr.strip()[:300]}",
        )

    try:
        parsed = json.loads(res.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaDefectError("UNREADABLE_MEDIA", "ffprobe returned malformed JSON.") from exc

    if not isinstance(parsed, dict):
        raise MediaDefectError("UNREADABLE_MEDIA", "Unexpected ffprobe output shape.")

    streams = parsed.get("streams") or []
    fmt = parsed.get("format") or {}
    if not isinstance(streams, list) or not isinstance(fmt, dict):
        raise MediaDefectError("UNREADABLE_MEDIA", "Invalid streams/format metadata in ffprobe.")

    video_stream = next(
        (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"),
        None,
    )
    audio_stream = next(
        (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"),
        None,
    )

    raw_dur = fmt.get("duration")
    header_dur = _parse_positive_float(raw_dur)
    if header_dur is None and video_stream is not None:
        header_dur = _parse_positive_float(video_stream.get("duration"))
    if header_dur is None and audio_stream is not None:
        header_dur = _parse_positive_float(audio_stream.get("duration"))

    duration_source: DurationSource
    duration_sec: float
    if header_dur is not None:
        duration_sec = header_dur
        duration_source = "header"
    else:
        pkt_dur = _probe_duration_from_packets(local_path, evidence_type=evidence_type)
        if pkt_dur is not None:
            duration_sec = pkt_dur
            duration_source = "packets"
        else:
            dec_dur = _probe_duration_via_null_decode(local_path)
            if dec_dur is not None:
                duration_sec = dec_dur
                duration_source = "decode"
            else:
                raise MediaDefectError(
                    "UNREADABLE_MEDIA",
                    "Media duration missing across header, packet, and decode probes.",
                )

    if duration_sec > settings.MEDIA_MAX_DURATION_SEC:
        raise MediaDefectError(
            "OVER_LIMIT",
            f"Media duration {duration_sec:.1f}s exceeds limit {settings.MEDIA_MAX_DURATION_SEC}s.",
        )

    width: int | None = None
    height: int | None = None
    fps: float | None = None
    video_codec: str | None = None
    if evidence_type == "VIDEO":
        if video_stream is None:
            raise MediaDefectError("UNREADABLE_MEDIA", "Video file has no video stream.")
        width = int(video_stream.get("width") or 0)
        height = int(video_stream.get("height") or 0)
        if width <= 0 or height <= 0:
            raise MediaDefectError("UNREADABLE_MEDIA", "Video stream has invalid dimensions.")
        if width > settings.MEDIA_MAX_VIDEO_WIDTH or height > settings.MEDIA_MAX_VIDEO_HEIGHT:
            raise MediaDefectError(
                "OVER_LIMIT",
                f"Video resolution {width}x{height} exceeds max "
                f"{settings.MEDIA_MAX_VIDEO_WIDTH}x{settings.MEDIA_MAX_VIDEO_HEIGHT}.",
            )
        fps = _parse_fps(
            video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate")
        )
        if fps is not None and fps > settings.MEDIA_MAX_VIDEO_FPS:
            raise MediaDefectError(
                "OVER_LIMIT",
                f"Video frame rate {fps} fps exceeds max {settings.MEDIA_MAX_VIDEO_FPS} fps.",
            )
        raw_vcodec = video_stream.get("codec_name")
        video_codec = str(raw_vcodec) if raw_vcodec else None

    if evidence_type == "AUDIO" and audio_stream is None:
        raise MediaDefectError("UNREADABLE_MEDIA", "Audio file has no audio stream.")

    audio_codec = (
        str(audio_stream.get("codec_name"))
        if audio_stream is not None and audio_stream.get("codec_name")
        else None
    )
    raw_bitrate = fmt.get("bit_rate")
    bitrate = int(raw_bitrate) if raw_bitrate and str(raw_bitrate).isdigit() else None
    if bitrate is None and fmt.get("size") and str(fmt.get("size")).isdigit() and duration_sec > 0:
        bitrate = int(round((int(fmt["size"]) * 8) / duration_sec))

    sanitized_probe: dict[str, Any] = {
        "duration_sec": round(duration_sec, 3),
        "duration_source": duration_source,
        "width": width,
        "height": height,
        "fps": fps,
        "video_codec": video_codec,
        "audio_codec": audio_codec,
        "has_audio": audio_stream is not None,
        "bitrate": bitrate,
        "format_name": fmt.get("format_name"),
    }
    return ProbeSummary(
        duration_sec=duration_sec,
        duration_source=duration_source,
        width=width,
        height=height,
        fps=fps,
        video_codec=video_codec,
        audio_codec=audio_codec,
        has_audio=audio_stream is not None,
        bitrate=bitrate,
        raw_probe=sanitized_probe,
    )


def _build_watermark_filter(assignment_id: int, captured_at: datetime) -> str:
    """Build deterministic drawtext filter using only integer ID and formatted UTC date."""
    ts = captured_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    escaped_ts = ts.replace(":", r"\:")
    text = f"Assessment {int(assignment_id)} | {escaped_ts}"
    font_path = settings.EVIDENCE_WATERMARK_FONT_PATH
    if not Path(font_path).exists():
        raise MediaTechnicalError(
            "TRANSCODE_ERROR", f"Watermark font missing at '{font_path}'."
        )
    return (
        f"drawtext=fontfile={font_path}:text='{text}':"
        "x=16:y=h-th-16:fontsize=18:fontcolor=white:box=1:boxcolor=black@0.55"
    )


def run_video_quality_check(local_path: str, probe: ProbeSummary) -> list[str]:
    """
    Advisory-only OpenCV quality inspection (TOO_DARK, BLURRY, VERY_SHORT, NO_AUDIO).

    Never modifies evidence status or blocks verification.
    """
    flags: list[str] = []
    if probe.duration_sec < 3.0:
        flags.append("VERY_SHORT")
    if not probe.has_audio:
        flags.append("NO_AUDIO")

    cap = cv2.VideoCapture(local_path)
    if not cap.isOpened():
        return flags

    try:
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        sample_indices = (
            sorted(
                {
                    min(frame_count - 1, max(0, int(frame_count * p)))
                    for p in (0.15, 0.35, 0.5, 0.7, 0.85)
                }
            )
            if frame_count > 0
            else [0, 10, 20]
        )
        luma_vals: list[float] = []
        blur_vals: list[float] = []
        for idx in sample_indices:
            if frame_count > 0:
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            luma_vals.append(float(gray.mean()))
            blur_vals.append(float(cv2.Laplacian(gray, cv2.CV_64F).var()))

        if luma_vals and (sum(luma_vals) / len(luma_vals)) < 35.0:
            flags.append("TOO_DARK")
        if blur_vals and (sum(blur_vals) / len(blur_vals)) < 40.0:
            flags.append("BLURRY")
    finally:
        cap.release()

    return flags


def process_video_file(
    local_path: str,
    *,
    work_dir: str,
    assignment_id: int,
    captured_at: datetime,
    client_duration_sec: int | None = None,
) -> ProcessedMediaResult:
    """Validate, transcode <=720p H.264/AAC faststart derivative, and extract 3 thumbnails."""
    probe = probe_media_file(local_path, evidence_type="VIDEO")

    scaled_timeout = min(
        settings.FFMPEG_MAX_TIMEOUT_SECONDS,
        max(
            settings.FFMPEG_BASE_TIMEOUT_SECONDS,
            int(
                settings.FFMPEG_BASE_TIMEOUT_SECONDS
                + probe.duration_sec * settings.FFMPEG_TIMEOUT_PER_SEC_VIDEO
            ),
        ),
    )

    scale_filter = (
        "scale='min(1280,iw)':'min(720,ih)':force_original_aspect_ratio=decrease,"
        "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    )
    filters = [scale_filter]
    if settings.EVIDENCE_WATERMARK_ENABLED:
        filters.append(_build_watermark_filter(assignment_id, captured_at))
    vf_expr = ",".join(filters)

    out_mp4 = os.path.join(work_dir, "playback.mp4")
    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-protocol_whitelist",
        "file",
        "-threads",
        str(settings.FFMPEG_THREADS),
        "-i",
        local_path,
        "-t",
        str(settings.MEDIA_MAX_DURATION_SEC),
        "-vf",
        vf_expr,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        "-fs",
        str(settings.MEDIA_MAX_OUTPUT_SIZE_BYTES),
        out_mp4,
    ]
    res = _run_subprocess(cmd, timeout_seconds=scaled_timeout)
    if res.returncode != 0 or not Path(out_mp4).exists():
        raise MediaDefectError(
            "UNREADABLE_MEDIA",
            f"FFmpeg video transcode failed: {res.stderr.strip()[-300:]}",
        )

    out_size = Path(out_mp4).stat().st_size
    if out_size == 0 or out_size > settings.MEDIA_MAX_OUTPUT_SIZE_BYTES:
        raise MediaDefectError("OVER_LIMIT", "Transcoded output exceeded output size limits.")

    out_probe = probe_media_file(out_mp4, evidence_type="VIDEO")
    if out_probe.duration_sec > settings.MEDIA_MAX_DURATION_SEC:
        raise MediaDefectError("OVER_LIMIT", "Transcoded video exceeded duration limit.")

    thumbs: list[str] = []
    for idx, pct in enumerate((0.15, 0.50, 0.85)):
        ts = max(0.0, round(probe.duration_sec * pct, 3))
        thumb_path = os.path.join(work_dir, f"thumb_{idx}.jpg")
        thumb_cmd = [
            "ffmpeg",
            "-y",
            "-nostdin",
            "-protocol_whitelist",
            "file",
            "-threads",
            "1",
            "-ss",
            f"{ts:.3f}",
            "-i",
            out_mp4,
            "-frames:v",
            "1",
            "-vf",
            f"scale='min({settings.MEDIA_THUMBNAIL_MAX_DIMENSION},iw)':-2",
            "-q:v",
            "4",
            thumb_path,
        ]
        t_res = _run_subprocess(thumb_cmd, timeout_seconds=settings.FFPROBE_TIMEOUT_SECONDS)
        if t_res.returncode != 0 or not Path(thumb_path).exists():
            # Fallback to timestamp 0 on short or single-GOP streams
            thumb_cmd[thumb_cmd.index("-ss") + 1] = "0"
            t_res = _run_subprocess(thumb_cmd, timeout_seconds=settings.FFPROBE_TIMEOUT_SECONDS)
        if t_res.returncode != 0 or not Path(thumb_path).exists():
            raise MediaTechnicalError("TRANSCODE_ERROR", f"Failed to extract thumbnail {idx}.")
        thumbs.append(thumb_path)

    quality_flags: list[str] = []
    if settings.MEDIA_ENABLE_QUALITY_CHECK:
        quality_flags = run_video_quality_check(local_path, probe)
    if check_duration_mismatch(client_duration_sec, probe.duration_sec):
        quality_flags.append("DURATION_MISMATCH")

    probe_out = dict(probe.raw_probe)
    if out_probe.fps is not None:
        probe_out["playback_fps"] = out_probe.fps
    elif probe.fps is not None:
        probe_out["playback_fps"] = probe.fps
    if client_duration_sec is not None:
        probe_out["client_duration_sec"] = client_duration_sec

    return ProcessedMediaResult(
        probe=probe_out,
        playback_path=out_mp4,
        playback_mime="video/mp4",
        playback_ext=".mp4",
        thumbnail_paths=thumbs,
        quality_flags=quality_flags,
    )


def process_photo_file(local_path: str, *, work_dir: str) -> ProcessedMediaResult:
    """
    Validate photo dimensions (decompression bomb guard), apply EXIF orientation,
    strip all EXIF/GPS metadata from derivatives, and produce resized derivative + thumbnail.
    HEIC/HEIF photos are decoded via ``pillow-heif``.
    """
    max_pixels = settings.MEDIA_MAX_PHOTO_PIXELS
    prev_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                with Image.open(local_path) as img:
                    orig_w, orig_h = img.size
                    orig_format = img.format
                    if orig_w <= 0 or orig_h <= 0:
                        raise MediaDefectError("UNREADABLE_MEDIA", "Photo has invalid dimensions.")
                    if orig_w * orig_h > max_pixels:
                        raise MediaDefectError(
                            "OVER_LIMIT",
                            f"Photo pixel count {orig_w * orig_h} exceeds max {max_pixels}.",
                        )

                    exif_obj = img.getexif()
                    had_orientation = 274 in exif_obj

                    # Apply EXIF orientation before stripping EXIF/GPS bytes.
                    oriented = ImageOps.exif_transpose(img)
                    if oriented.mode != "RGB":
                        clean_img = oriented.convert("RGB")
                    else:
                        clean_img = oriented.copy()
            except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
                raise MediaDefectError(
                    "OVER_LIMIT", "Photo rejected by decompression-bomb pixel limit."
                ) from exc
            except (UnidentifiedImageError, OSError, SyntaxError) as exc:
                raise MediaDefectError(
                    "UNREADABLE_MEDIA", f"Unreadable or corrupt photo file: {exc}"
                ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_limit

    deriv_img = clean_img.copy()
    deriv_img.thumbnail(
        (settings.MEDIA_PHOTO_MAX_DIMENSION, settings.MEDIA_PHOTO_MAX_DIMENSION),
        Image.Resampling.LANCZOS,
    )
    deriv_path = os.path.join(work_dir, "playback.jpg")
    # Save without exif/icc/info payloads so GPS/camera metadata is completely stripped.
    deriv_img.save(deriv_path, format="JPEG", quality=88, optimize=True)

    thumb_img = clean_img.copy()
    thumb_img.thumbnail(
        (settings.MEDIA_THUMBNAIL_MAX_DIMENSION, settings.MEDIA_THUMBNAIL_MAX_DIMENSION),
        Image.Resampling.LANCZOS,
    )
    thumb_path = os.path.join(work_dir, "thumb_0.jpg")
    thumb_img.save(thumb_path, format="JPEG", quality=82, optimize=True)

    probe_data: dict[str, Any] = {
        "width": deriv_img.width,
        "height": deriv_img.height,
        "original_width": orig_w,
        "original_height": orig_h,
        "format": orig_format,
        "exif_stripped": True,
        "exif_orientation_applied": had_orientation,
    }
    return ProcessedMediaResult(
        probe=probe_data,
        playback_path=deriv_path,
        playback_mime="image/jpeg",
        playback_ext=".jpg",
        thumbnail_paths=[thumb_path],
        quality_flags=[],
    )


def process_audio_file(
    local_path: str, *, client_duration_sec: int | None = None
) -> ProcessedMediaResult:
    """Probe audio metadata (no derivative transcode needed in P14)."""
    probe = probe_media_file(local_path, evidence_type="AUDIO")
    quality_flags: list[str] = []
    if check_duration_mismatch(client_duration_sec, probe.duration_sec):
        quality_flags.append("DURATION_MISMATCH")
    probe_out = dict(probe.raw_probe)
    if client_duration_sec is not None:
        probe_out["client_duration_sec"] = client_duration_sec
    return ProcessedMediaResult(
        probe=probe_out,
        playback_path=None,
        playback_mime=None,
        playback_ext=None,
        thumbnail_paths=[],
        quality_flags=quality_flags,
    )


def process_document_file(local_path: str, *, mime: str, size_bytes: int) -> ProcessedMediaResult:
    """Record safe metadata for DOC uploads (metadata only in P14)."""
    return ProcessedMediaResult(
        probe={
            "mime": mime,
            "size_bytes": size_bytes,
            "verified_file_exists": Path(local_path).exists(),
        },
        playback_path=None,
        playback_mime=None,
        playback_ext=None,
        thumbnail_paths=[],
        quality_flags=[],
    )
