import re
import unicodedata

_TAMIL_START = 0x0B80
_TAMIL_END = 0x0BFF
_WHITESPACE_RE = re.compile(r"\s+")
_SPAN_SPLIT_RE = re.compile(r"[.,;\n!?]+|\s+(?:and|மற்றும்)\s+", re.IGNORECASE)


def detect_language(text: str, hint: str | None = None) -> str:
    """Detect Tamil ('ta') vs English ('en') from Unicode script or explicit hint."""
    if hint:
        normalized_hint = hint.strip().lower()
        if normalized_hint in {"en", "ta"}:
            return normalized_hint

    tamil_chars = sum(1 for ch in text if _TAMIL_START <= ord(ch) <= _TAMIL_END)
    if tamil_chars > 0:
        return "ta"
    return "en"


def normalize_text(text: str, language: str) -> str:
    """Apply Unicode NFC normalization, whitespace collapsing, and casefolding."""
    normalized = unicodedata.normalize("NFC", text)
    normalized = _WHITESPACE_RE.sub(" ", normalized).strip()
    if language == "en":
        normalized = normalized.casefold()
    return normalized


def split_candidate_spans(text: str) -> list[str]:
    """Split input text into non-empty phrase/clause spans preserving original casing."""
    spans: list[str] = []
    for part in _SPAN_SPLIT_RE.split(text):
        cleaned = part.strip(" \t\r\n,;.-")
        if cleaned:
            spans.append(cleaned)
    return spans or ([text.strip()] if text.strip() else [])
