import hashlib
import io
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from app.core.exceptions import PayloadTooLargeError, UnsupportedMediaTypeError

_ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".docx"}

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

_EXT_TO_MIME: dict[str, set[str]] = {
    ".pdf": {"application/pdf"},
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
    ".png": {"image/png"},
    ".docx": {_DOCX_MIME, "application/zip"},
}


@dataclass(frozen=True)
class ValidatedFile:
    """Result of validating an uploaded document's extension, size, and magic bytes."""

    extension: str
    mime_type: str
    size_bytes: int
    sha256: str


def _detect_magic_mime(content: bytes) -> str | None:
    if content.startswith(b"%PDF-"):
        return "application/pdf"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                names = set(zf.namelist())
                if "[Content_Types].xml" in names and "word/document.xml" in names:
                    return _DOCX_MIME
        except zipfile.BadZipFile:
            return None
    return None


def validate_worker_document(
    *,
    filename: str | None,
    declared_content_type: str | None,
    content: bytes,
    max_size_bytes: int,
) -> ValidatedFile:
    """Validate document size, extension, declared MIME, and magic bytes."""
    if not filename:
        raise UnsupportedMediaTypeError("Filename is required")

    size_bytes = len(content)
    if size_bytes == 0:
        raise UnsupportedMediaTypeError("Uploaded file is empty")
    if size_bytes > max_size_bytes:
        raise PayloadTooLargeError(
            f"File exceeds maximum allowed size of {max_size_bytes} bytes"
        )

    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED_EXTENSIONS:
        raise UnsupportedMediaTypeError(
            f"Unsupported file extension '{ext}'. Allowed: PDF, JPG, PNG, DOCX."
        )

    detected_mime = _detect_magic_mime(content)
    if detected_mime is None:
        raise UnsupportedMediaTypeError("File content failed magic-number validation")

    allowed_mimes = _EXT_TO_MIME[ext]
    if detected_mime not in allowed_mimes:
        raise UnsupportedMediaTypeError(
            f"File content ({detected_mime}) does not match extension '{ext}'"
        )

    if declared_content_type and declared_content_type != "application/octet-stream":
        norm_declared = declared_content_type.split(";", 1)[0].strip().lower()
        if norm_declared not in allowed_mimes:
            raise UnsupportedMediaTypeError(
                f"Declared content-type '{norm_declared}' does not match extension '{ext}'"
            )

    sha256 = hashlib.sha256(content).hexdigest()
    return ValidatedFile(
        extension=ext,
        mime_type=detected_mime,
        size_bytes=size_bytes,
        sha256=sha256,
    )


_ALLOWED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".ogg", ".webm", ".m4a"}

_AUDIO_EXT_TO_MIME: dict[str, set[str]] = {
    ".wav": {"audio/wav", "audio/x-wav", "audio/wave"},
    ".mp3": {"audio/mpeg", "audio/mp3"},
    ".ogg": {"audio/ogg", "application/ogg"},
    ".webm": {"audio/webm", "video/webm"},
    ".m4a": {"audio/mp4", "audio/x-m4a", "audio/m4a"},
}


def _detect_audio_magic_mime(content: bytes) -> str | None:
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WAVE":
        return "audio/wav"
    if content.startswith(b"ID3") or (
        len(content) >= 2 and content[0] == 0xFF and (content[1] & 0xE0) == 0xE0
    ):
        return "audio/mpeg"
    if content.startswith(b"OggS"):
        return "audio/ogg"
    if content.startswith(b"\x1a\x45\xdf\xa3"):
        return "audio/webm"
    if len(content) >= 12 and content[4:8] == b"ftyp":
        return "audio/mp4"
    return None


def validate_audio_upload(
    *,
    filename: str | None,
    declared_content_type: str | None,
    content: bytes,
    max_size_bytes: int,
) -> ValidatedFile:
    """Validate audio upload size, extension, declared MIME, and magic bytes."""
    if not filename:
        raise UnsupportedMediaTypeError("Audio filename is required")

    size_bytes = len(content)
    if size_bytes == 0:
        raise UnsupportedMediaTypeError("Uploaded audio file is empty")
    if size_bytes > max_size_bytes:
        raise PayloadTooLargeError(
            f"Audio file exceeds maximum allowed size of {max_size_bytes} bytes"
        )

    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED_AUDIO_EXTENSIONS:
        raise UnsupportedMediaTypeError(
            f"Unsupported audio extension '{ext}'. Allowed: WAV, MP3, OGG, WEBM, M4A."
        )

    detected_mime = _detect_audio_magic_mime(content)
    if detected_mime is None:
        raise UnsupportedMediaTypeError("Audio file content failed magic-number validation")

    allowed_mimes = _AUDIO_EXT_TO_MIME[ext]
    if detected_mime not in allowed_mimes:
        raise UnsupportedMediaTypeError(
            f"Audio content ({detected_mime}) does not match extension '{ext}'"
        )

    if declared_content_type and declared_content_type != "application/octet-stream":
        norm_declared = declared_content_type.split(";", 1)[0].strip().lower()
        if norm_declared not in allowed_mimes:
            raise UnsupportedMediaTypeError(
                f"Declared content-type '{norm_declared}' does not match extension '{ext}'"
            )

    sha256 = hashlib.sha256(content).hexdigest()
    return ValidatedFile(
        extension=ext,
        mime_type=detected_mime,
        size_bytes=size_bytes,
        sha256=sha256,
    )


_EVIDENCE_ALLOWED_MIMES: dict[str, dict[str, str]] = {
    "VIDEO": {
        "video/mp4": "video/mp4",
        "application/mp4": "video/mp4",
        "video/quicktime": "video/quicktime",
        "video/webm": "video/webm",
        "video/3gpp": "video/3gpp",
    },
    "PHOTO": {
        "image/jpeg": "image/jpeg",
        "image/jpg": "image/jpeg",
        "image/png": "image/png",
        "image/heic": "image/heic",
        "image/heif": "image/heic",
    },
    "AUDIO": {
        "audio/mpeg": "audio/mpeg",
        "audio/mp3": "audio/mpeg",
        "audio/mp4": "audio/mp4",
        "audio/x-m4a": "audio/mp4",
        "audio/m4a": "audio/mp4",
        "audio/webm": "audio/webm",
        "video/webm": "audio/webm",
    },
    "DOC": {
        "application/pdf": "application/pdf",
        _DOCX_MIME: _DOCX_MIME,
        "image/jpeg": "image/jpeg",
        "image/jpg": "image/jpeg",
    },
}


def normalize_evidence_mime(*, evidence_type: str, declared_mime: str) -> str:
    """Validate and canonicalize declared MIME type against the allowlist for ``evidence_type``."""
    allowed_map = _EVIDENCE_ALLOWED_MIMES.get(evidence_type)
    if allowed_map is None:
        raise UnsupportedMediaTypeError(f"Unsupported evidence type '{evidence_type}'.")
    norm = declared_mime.split(";", 1)[0].strip().lower()
    canonical = allowed_map.get(norm)
    if canonical is None:
        allowed_list = ", ".join(sorted(set(allowed_map.values())))
        raise UnsupportedMediaTypeError(
            f"MIME type '{norm}' is not allowed for evidence type '{evidence_type}'. "
            f"Allowed: {allowed_list}."
        )
    return canonical


def detect_evidence_magic_type(
    *,
    header: bytes,
    evidence_type: str,
    fileobj: BinaryIO | tempfile.SpooledTemporaryFile[bytes] | None = None,
) -> tuple[str, str]:
    """
    Detect real (canonical_mime, extension) strictly from magic-number signatures.

    Never inspects client-supplied filenames or declared MIMEs to pick the extension.
    """
    if evidence_type == "PHOTO":
        if header.startswith(b"\xff\xd8\xff"):
            return "image/jpeg", ".jpg"
        if header.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png", ".png"
        if len(header) >= 12 and header[4:8] == b"ftyp":
            brand = header[8:12]
            if brand in {b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1"}:
                return "image/heic", ".heic"
        raise UnsupportedMediaTypeError("Photo content failed magic-number validation.")

    if evidence_type == "VIDEO":
        if header.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in header[:128].lower():
            return "video/webm", ".webm"
        if len(header) >= 12 and header[4:8] == b"ftyp":
            brand = header[8:12]
            if brand == b"qt  ":
                return "video/quicktime", ".mov"
            if brand.startswith((b"3gp", b"3g2")):
                return "video/3gpp", ".3gp"
            if brand in {
                b"isom",
                b"iso2",
                b"iso4",
                b"iso5",
                b"iso6",
                b"mp41",
                b"mp42",
                b"avc1",
                b"M4V ",
                b"MSNV",
                b"dash",
                b"f4v ",
            }:
                return "video/mp4", ".mp4"
        raise UnsupportedMediaTypeError("Video content failed magic-number validation.")

    if evidence_type == "AUDIO":
        if header.startswith(b"ID3") or (
            len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0
        ):
            return "audio/mpeg", ".mp3"
        if header.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in header[:128].lower():
            return "audio/webm", ".webm"
        if len(header) >= 12 and header[4:8] == b"ftyp":
            brand = header[8:12]
            if brand in {b"M4A ", b"isom", b"iso2", b"mp42"}:
                return "audio/mp4", ".m4a"
        raise UnsupportedMediaTypeError("Audio content failed magic-number validation.")

    if evidence_type == "DOC":
        if header.startswith(b"%PDF-"):
            return "application/pdf", ".pdf"
        if header.startswith(b"\xff\xd8\xff"):
            return "image/jpeg", ".jpg"
        if header.startswith(b"PK\x03\x04") and fileobj is not None:
            pos = fileobj.tell()
            try:
                fileobj.seek(0)
                with zipfile.ZipFile(fileobj) as zf:
                    names = set(zf.namelist())
                    if "[Content_Types].xml" in names and "word/document.xml" in names:
                        return _DOCX_MIME, ".docx"
            except zipfile.BadZipFile:
                pass
            finally:
                fileobj.seek(pos)
        raise UnsupportedMediaTypeError("Document content failed magic-number validation.")

    raise UnsupportedMediaTypeError(f"Unsupported evidence type '{evidence_type}'.")


def validate_evidence_magic_and_mime(
    *,
    header: bytes,
    evidence_type: str,
    declared_mime: str,
    fileobj: BinaryIO | tempfile.SpooledTemporaryFile[bytes] | None = None,
) -> tuple[str, str]:
    """Verify real magic-number type matches declared canonical MIME and return (mime, ext)."""
    expected_canonical = normalize_evidence_mime(
        evidence_type=evidence_type,
        declared_mime=declared_mime,
    )
    detected_mime, detected_ext = detect_evidence_magic_type(
        header=header,
        evidence_type=evidence_type,
        fileobj=fileobj,
    )
    if detected_mime != expected_canonical:
        raise UnsupportedMediaTypeError(
            f"Declared MIME '{expected_canonical}' does not match detected file type "
            f"'{detected_mime}'."
        )
    return detected_mime, detected_ext
