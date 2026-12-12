"""
Local, rule-based English & Tamil observation lexicon matcher (P17).

Notice:
- Uses NO external ML model and makes ZERO network calls.
- Lexicon entries live in ``data/lexicons/scoring_notes_en_ta.json`` and are
  marked ILLUSTRATIVE / NEEDS EXPERT REVIEW (especially Tamil phrasing, which must
  be validated by a fluent Tamil-speaking reviewer before production reliance).
"""

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

_TOKEN_RE = re.compile(r"[A-Za-z']+|[\u0B80-\u0BFF]+")
_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")

EN_CONFIDENCE = 0.48
TA_CONFIDENCE = 0.32
MIN_NOTE_WORDS = 3


def _resolve_lexicon_path() -> Path:
    backend_root = Path(__file__).resolve().parents[3]
    in_backend = backend_root / "data" / "lexicons" / "scoring_notes_en_ta.json"
    if in_backend.exists():
        return in_backend
    return backend_root.parent / "data" / "lexicons" / "scoring_notes_en_ta.json"


@lru_cache(maxsize=1)
def load_scoring_note_lexicon() -> dict[str, Any]:
    path = _resolve_lexicon_path()
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


@dataclass(frozen=True)
class NotePolarityResult:
    """Result of local lexicon polarity inspection on observation text."""

    polarity: str | None  # "POSITIVE" | "NEGATIVE" | None
    language: str  # "en" | "ta"
    confidence: float
    trigger_words: tuple[str, ...]
    skipped_reason: str | None  # "EMPTY" | "TOO_SHORT" | "MIXED_SIGNALS" | "NO_MATCH" | None
    lexicon_version: str


def _match_tamil_agglutinative_negation(
    token: str,
    ta_pos: set[str],
    ta_neg: set[str],
    ta_suffixes: tuple[str, ...],
) -> tuple[str, str] | None:
    """
    Detect Tamil tokens ending in negation suffixes/sandhi forms such as
    ``யில்லை`` / ``இல்லை`` / ``வில்லை`` / ``அல்ல`` (e.g. ``சரியில்லை`` -> NEGATIVE).
    """
    expanded_suffixes = tuple(dict.fromkeys([*ta_suffixes, "யில்லை", "யல்ல"]))
    for suffix in expanded_suffixes:
        if len(token) > len(suffix) + 1 and token.endswith(suffix):
            stem = token[: -len(suffix)]
            candidates = {stem}
            if stem.endswith(("ய", "வ")):
                candidates.add(stem[:-1])
            for cand in candidates:
                if cand in ta_pos:
                    return ("NEGATIVE", token)
                if cand in ta_neg:
                    return ("POSITIVE", token)
    return None


def analyze_note_polarity(text: str | None) -> NotePolarityResult:
    """
    Analyze English/Tamil assessor observation text locally with negation handling.

    Skips when:
    - Fewer than ``MIN_NOTE_WORDS`` (3) words appear in the note, or
    - Both positive and negative resolved polarities appear (mixed/ambiguous note).
    Tamil notes intentionally receive a lower confidence score until validated by
    a native Tamil domain reviewer.
    """
    lexicon = load_scoring_note_lexicon()
    lex_version = str(lexicon.get("version", "lex-p17-v1"))

    raw = (text or "").strip()
    if not raw:
        return NotePolarityResult(
            polarity=None,
            language="en",
            confidence=0.0,
            trigger_words=(),
            skipped_reason="EMPTY",
            lexicon_version=lex_version,
        )

    tokens = [tok.lower() for tok in _TOKEN_RE.findall(raw)]
    has_tamil = bool(_TAMIL_RE.search(raw))
    language = "ta" if has_tamil else "en"
    confidence = TA_CONFIDENCE if has_tamil else EN_CONFIDENCE

    if len(tokens) < MIN_NOTE_WORDS:
        return NotePolarityResult(
            polarity=None,
            language=language,
            confidence=confidence,
            trigger_words=(),
            skipped_reason="TOO_SHORT",
            lexicon_version=lex_version,
        )

    en_cfg = lexicon.get("en", {})
    ta_cfg = lexicon.get("ta", {})

    en_pos = set(en_cfg.get("positive", []))
    en_neg = set(en_cfg.get("negative", []))
    en_negs = set(en_cfg.get("negations", []))

    ta_pos = set(ta_cfg.get("positive", []))
    ta_neg = set(ta_cfg.get("negative", []))
    ta_negs = set(ta_cfg.get("negations", []))
    ta_suffixes = tuple(ta_cfg.get("negation_suffixes", []))

    pos_triggers: list[str] = []
    neg_triggers: list[str] = []

    for idx, tok in enumerate(tokens):
        # 1. Check agglutinative Tamil negation tokens (e.g. "சரியில்லை").
        agg = _match_tamil_agglutinative_negation(tok, ta_pos, ta_neg, ta_suffixes)
        if agg is not None:
            pol, phrase = agg
            if pol == "POSITIVE":
                pos_triggers.append(phrase)
            else:
                neg_triggers.append(phrase)
            continue

        base_pol: str | None = None
        is_ta_tok = bool(_TAMIL_RE.search(tok))
        if tok in en_pos or tok in ta_pos:
            base_pol = "POSITIVE"
        elif tok in en_neg or tok in ta_neg:
            base_pol = "NEGATIVE"
        if base_pol is None:
            continue

        # Tamil negations ("இல்லை", "அல்ல", "முடியவில்லை") are post-positional;
        # English negations ("not", "never", "without") are pre-positional.
        negated = False
        phrase = tok
        if is_ta_tok:
            next_window = tokens[idx + 1 : min(len(tokens), idx + 2)]
            if any(w in ta_negs for w in next_window):
                negated = True
                matched_neg = next(w for w in next_window if w in ta_negs)
                phrase = f"{tok} {matched_neg}"
        else:
            window_start = max(0, idx - 2)
            prev_window = tokens[window_start:idx]
            if any(w in en_negs for w in prev_window) and not any(
                w in ("and", "but", "or", "yet", "however") for w in prev_window
            ):
                negated = True
                matched_neg = next(w for w in prev_window if w in en_negs)
                phrase = f"{matched_neg} {tok}"

        effective = (
            ("NEGATIVE" if base_pol == "POSITIVE" else "POSITIVE")
            if negated
            else base_pol
        )
        if effective == "POSITIVE":
            pos_triggers.append(phrase)
        else:
            neg_triggers.append(phrase)

    if pos_triggers and neg_triggers:
        return NotePolarityResult(
            polarity=None,
            language=language,
            confidence=confidence,
            trigger_words=tuple(dict.fromkeys(pos_triggers + neg_triggers)),
            skipped_reason="MIXED_SIGNALS",
            lexicon_version=lex_version,
        )
    if pos_triggers:
        return NotePolarityResult(
            polarity="POSITIVE",
            language=language,
            confidence=confidence,
            trigger_words=tuple(dict.fromkeys(pos_triggers)),
            skipped_reason=None,
            lexicon_version=lex_version,
        )
    if neg_triggers:
        return NotePolarityResult(
            polarity="NEGATIVE",
            language=language,
            confidence=confidence,
            trigger_words=tuple(dict.fromkeys(neg_triggers)),
            skipped_reason=None,
            lexicon_version=lex_version,
        )
    return NotePolarityResult(
        polarity=None,
        language=language,
        confidence=confidence,
        trigger_words=(),
        skipped_reason="NO_MATCH",
        lexicon_version=lex_version,
    )
