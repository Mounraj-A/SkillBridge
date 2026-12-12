import re
import unicodedata

from app.ai.skill_extraction.base import ExtractedSkill, ExtractionOutput, TaxonomySkill
from app.ai.skill_extraction.normalizer import detect_language, normalize_text


class RuleBasedSkillExtractor:
    """Deterministic keyword and synonym matcher (also used as offline fallback)."""

    model_name = "rule-based-keyword-matcher"
    model_version = "1.0.0"

    def __init__(
        self,
        taxonomy: list[TaxonomySkill],
        *,
        default_threshold: float = 0.45,
    ) -> None:
        self.taxonomy = taxonomy
        self.default_threshold = default_threshold

    def match_candidates(
        self,
        *,
        original_text: str,
        normalized_text: str,
        language: str,
    ) -> dict[str, ExtractedSkill]:
        """Return best keyword/synonym match per canonical skill name."""
        nfc_original = unicodedata.normalize("NFC", original_text)
        matches: dict[str, ExtractedSkill] = {}

        for skill in self.taxonomy:
            candidates = self._candidate_phrases(skill, language)
            best_score = 0.0
            best_span = ""

            for phrase in candidates:
                norm_phrase = normalize_text(phrase, language)
                if not norm_phrase:
                    continue

                span = self._find_original_span(
                    nfc_original, normalized_text, norm_phrase, language
                )
                if span is None:
                    continue

                word_count = len(norm_phrase.split())
                score = 0.94 if word_count >= 2 else 0.84
                if norm_phrase == normalize_text(skill.name, "en"):
                    score = 0.96

                if score > best_score:
                    best_score = score
                    best_span = span

            if best_score > 0.0:
                matches[skill.name] = ExtractedSkill(
                    name=skill.name,
                    confidence=round(best_score, 4),
                    source_span=best_span,
                    matched_via="keyword",
                )

        return matches

    def extract(
        self,
        text: str,
        *,
        language: str | None = None,
        threshold: float | None = None,
    ) -> ExtractionOutput:
        detected = detect_language(text, hint=language)
        normalized = normalize_text(text, detected)
        cutoff = self.default_threshold if threshold is None else threshold

        matched = self.match_candidates(
            original_text=text,
            normalized_text=normalized,
            language=detected,
        )
        filtered = [item for item in matched.values() if item.confidence >= cutoff]
        filtered.sort(key=lambda s: (-s.confidence, s.name))

        return ExtractionOutput(
            detected_language=detected,
            normalized_text=normalized,
            skills=filtered,
            model_name=self.model_name,
            model_version=self.model_version,
            used_fallback=True,
        )

    @staticmethod
    def _candidate_phrases(skill: TaxonomySkill, language: str) -> list[str]:
        if language == "ta":
            return [*skill.synonyms_ta, skill.name, *skill.synonyms_en]
        return [skill.name, *skill.synonyms_en, *skill.synonyms_ta]

    @staticmethod
    def _find_original_span(
        original_text: str,
        normalized_text: str,
        norm_phrase: str,
        language: str,
    ) -> str | None:
        if language == "en" and norm_phrase.isascii():
            pattern = re.compile(rf"(?<!\w){re.escape(norm_phrase)}(?!\w)", re.IGNORECASE)
            hit = pattern.search(original_text)
            if hit:
                return hit.group(0)
            if pattern.search(normalized_text):
                return norm_phrase
            return None

        idx = original_text.find(norm_phrase)
        if idx != -1:
            return original_text[idx : idx + len(norm_phrase)]
        if norm_phrase in normalized_text:
            return norm_phrase
        return None
