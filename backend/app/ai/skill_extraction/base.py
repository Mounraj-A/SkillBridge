import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class TaxonomySkill:
    """Single canonical skill entry loaded from the tailoring taxonomy."""

    name: str
    category: str
    synonyms_en: tuple[str, ...]
    synonyms_ta: tuple[str, ...]


@dataclass(frozen=True)
class ExtractedSkill:
    """Single skill extracted from worker text with confidence and source span."""

    name: str
    confidence: float
    source_span: str
    matched_via: str


@dataclass(frozen=True)
class ExtractionOutput:
    """Complete output from a SkillExtractionProvider."""

    detected_language: str
    normalized_text: str
    skills: list[ExtractedSkill]
    model_name: str
    model_version: str
    used_fallback: bool


class SkillExtractionProvider(Protocol):
    """Swappable interface for skill extraction engines."""

    def extract(
        self,
        text: str,
        *,
        language: str | None = None,
        threshold: float | None = None,
    ) -> ExtractionOutput:
        """Extract candidate skills from worker text."""
        ...


def load_taxonomy(path: str | Path) -> list[TaxonomySkill]:
    """Load tailoring skills taxonomy JSON from disk."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    skills: list[TaxonomySkill] = []
    for item in raw.get("skills", []):
        skills.append(
            TaxonomySkill(
                name=str(item["name"]),
                category=str(item.get("category", "")),
                synonyms_en=tuple(str(s) for s in item.get("synonyms_en", [])),
                synonyms_ta=tuple(str(s) for s in item.get("synonyms_ta", [])),
            )
        )
    return skills
