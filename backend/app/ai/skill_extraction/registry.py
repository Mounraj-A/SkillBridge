"""
Per-trade skill taxonomy normalisation and registry (P26 X-20).

Design invariants:
- Explicit trade normalisation maps known trade names and synonyms (English/Tamil)
  to a canonical taxonomy key.
- Falls back to the default tailoring taxonomy ONLY when the trade is unknown,
  and records ``fallback_used=True`` so callers expose it on the extraction result.
- Switching or importing a taxonomy version NEVER rewrites or mutates skills
  already stored in ``worker_skills``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.skill_extraction.base import TaxonomySkill, load_taxonomy
from app.ai.skill_extraction.sbert_extractor import HybridSBERTSkillExtractor
from app.core.config import settings

DEFAULT_TRADE_KEY = "tailoring"
DEFAULT_TAXONOMY_VERSION = "2026.01-illustrative"

_TRADE_SYNONYMS: dict[str, str] = {
    # Tailoring family
    "tailoring": "tailoring",
    "tailor": "tailoring",
    "self-employed tailor": "tailoring",
    "self employed tailor": "tailoring",
    "tailor / dressmaker": "tailoring",
    "dressmaker": "tailoring",
    "dressmaking": "tailoring",
    "garment": "tailoring",
    "garments": "tailoring",
    "apparel": "tailoring",
    "sewing": "tailoring",
    "stitching": "tailoring",
    "blouse stitching": "tailoring",
    "தையல்": "tailoring",
    "தையல்காரர்": "tailoring",
    "ஆடை தையல்": "tailoring",
    # Electrician helper family
    "electrician_helper": "electrician_helper",
    "electrician helper": "electrician_helper",
    "assistant electrician": "electrician_helper",
    "electrician": "electrician_helper",
    "wireman": "electrician_helper",
    "domestic wireman": "electrician_helper",
    "electrical": "electrician_helper",
    "electrical & power": "electrician_helper",
    "power & electrical": "electrician_helper",
    "மின்சார உதவியாளர்": "electrician_helper",
    "எலக்ட்ரீஷியன்": "electrician_helper",
}

_PUNCT_SPACE_RE = re.compile(r"[\s/_-]+")


def _clean_trade_token(raw: str) -> str:
    cleaned = raw.strip().lower()
    cleaned = re.sub(r"\(illustrative\)", "", cleaned).strip()
    cleaned = _PUNCT_SPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def normalize_trade(raw_trade: str | None) -> tuple[str | None, bool]:
    """
    Normalise a raw trade/sector label to a canonical trade taxonomy key.

    Returns ``(canonical_key, matched_known_synonym)``:
    - When ``raw_trade`` is blank/None -> ``(None, False)``
    - When ``raw_trade`` matches the synonym table -> ``(key, True)``
    - Otherwise returns snake_case candidate -> ``(snake_key, False)``
    """
    if not raw_trade or not raw_trade.strip():
        return None, False

    raw_lower = raw_trade.strip().lower()
    if raw_lower in _TRADE_SYNONYMS:
        return _TRADE_SYNONYMS[raw_lower], True

    cleaned = _clean_trade_token(raw_trade)
    if cleaned in _TRADE_SYNONYMS:
        return _TRADE_SYNONYMS[cleaned], True

    snake = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    if snake in _TRADE_SYNONYMS:
        return _TRADE_SYNONYMS[snake], True

    return (snake or cleaned), False


@dataclass(frozen=True)
class TaxonomyResolution:
    """Resolved trade taxonomy metadata + skill list for an extraction request."""

    trade_requested: str | None
    resolved_trade: str
    taxonomy_version: str
    fallback_used: bool
    from_db: bool
    skills: list[TaxonomySkill]


def _skills_from_json_rows(raw_rows: list[dict[str, Any]]) -> list[TaxonomySkill]:
    return [
        TaxonomySkill(
            name=str(item["name"]),
            category=str(item.get("category", "")),
            synonyms_en=tuple(str(s) for s in item.get("synonyms_en", [])),
            synonyms_ta=tuple(str(s) for s in item.get("synonyms_ta", [])),
        )
        for item in raw_rows
    ]


def _load_default_tailoring() -> tuple[list[TaxonomySkill], str]:
    path = Path(settings.SKILL_TAXONOMY_PATH)
    version = DEFAULT_TAXONOMY_VERSION
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        meta = raw.get("metadata") or {}
        if isinstance(meta, dict) and meta.get("version"):
            version = str(meta["version"])
    except OSError:
        pass
    return load_taxonomy(path), version


def resolve_taxonomy_for_trade(
    db: Session | None,
    *,
    trade: str | None = None,
) -> TaxonomyResolution:
    """
    Resolve the skill taxonomy for ``trade`` from active ``skill_taxonomies`` rows
    first, falling back to the tailoring taxonomy ONLY when the trade has no
    registered taxonomy (recording ``fallback_used=True`` whenever an explicit
    trade could not be resolved directly).
    """
    from app.modules.qualifications.pack_models import SkillTaxonomy

    norm_key, _matched_synonym = normalize_trade(trade)
    requested_clean = trade.strip() if trade and trade.strip() else None

    if db is not None and norm_key:
        row = db.scalar(
            select(SkillTaxonomy)
            .where(
                SkillTaxonomy.trade == norm_key,
                SkillTaxonomy.is_active.is_(True),
            )
            .order_by(SkillTaxonomy.created_at.desc(), SkillTaxonomy.id.desc())
            .limit(1)
        )
        if row is not None and row.skills_json:
            return TaxonomyResolution(
                trade_requested=requested_clean,
                resolved_trade=row.trade,
                taxonomy_version=row.version,
                fallback_used=False,
                from_db=True,
                skills=_skills_from_json_rows(list(row.skills_json)),
            )

    if norm_key == DEFAULT_TRADE_KEY or requested_clean is None:
        if db is not None:
            db_tailor = db.scalar(
                select(SkillTaxonomy)
                .where(
                    SkillTaxonomy.trade == DEFAULT_TRADE_KEY,
                    SkillTaxonomy.is_active.is_(True),
                )
                .order_by(SkillTaxonomy.created_at.desc(), SkillTaxonomy.id.desc())
                .limit(1)
            )
            if db_tailor is not None and db_tailor.skills_json:
                return TaxonomyResolution(
                    trade_requested=requested_clean,
                    resolved_trade=DEFAULT_TRADE_KEY,
                    taxonomy_version=db_tailor.version,
                    fallback_used=False,
                    from_db=True,
                    skills=_skills_from_json_rows(list(db_tailor.skills_json)),
                )
        skills, version = _load_default_tailoring()
        return TaxonomyResolution(
            trade_requested=requested_clean,
            resolved_trade=DEFAULT_TRADE_KEY,
            taxonomy_version=version,
            fallback_used=False,
            from_db=False,
            skills=skills,
        )

    # Unknown trade (no active taxonomy registered in DB for `norm_key`) -> explicit fallback.
    skills, version = _load_default_tailoring()
    return TaxonomyResolution(
        trade_requested=requested_clean,
        resolved_trade=DEFAULT_TRADE_KEY,
        taxonomy_version=version,
        fallback_used=True,
        from_db=False,
        skills=skills,
    )


def build_extractor_for_taxonomy(
    skills: list[TaxonomySkill],
    *,
    enable_sbert: bool | None = None,
) -> HybridSBERTSkillExtractor:
    """Construct a HybridSBERTSkillExtractor using the provided trade taxonomy."""
    use_sbert = settings.AI_ENABLE_SBERT if enable_sbert is None else enable_sbert
    return HybridSBERTSkillExtractor(skills, enable_sbert=use_sbert)
