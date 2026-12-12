import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from app.ai.embeddings import load_sbert_model
from app.ai.skill_extraction.base import (
    ExtractedSkill,
    ExtractionOutput,
    TaxonomySkill,
    load_taxonomy,
)
from app.ai.skill_extraction.normalizer import (
    detect_language,
    normalize_text,
    split_candidate_spans,
)
from app.ai.skill_extraction.rule_based import RuleBasedSkillExtractor
from app.core.config import settings

logger = logging.getLogger("skillbridge.ai.skill_extraction")


class HybridSBERTSkillExtractor:
    """Hybrid keyword + multilingual Sentence-BERT extractor with offline cache & fallback."""

    model_version = "1.0.0"

    def __init__(
        self,
        taxonomy: list[TaxonomySkill],
        *,
        model_name: str = settings.SBERT_MODEL_NAME,
        cache_dir: str = settings.AI_MODEL_CACHE_DIR,
        default_threshold: float = settings.SKILL_EXTRACTION_THRESHOLD,
        enable_sbert: bool = settings.AI_ENABLE_SBERT,
        offline_only: bool = settings.AI_OFFLINE_ONLY,
    ) -> None:
        self.taxonomy = taxonomy
        self.model_name = model_name
        self.cache_dir = Path(cache_dir)
        self.default_threshold = default_threshold
        self.enable_sbert = enable_sbert
        self.offline_only = offline_only

        self._rule_extractor = RuleBasedSkillExtractor(
            taxonomy,
            default_threshold=default_threshold,
        )
        self._sbert_model: Any | None = None
        self._sbert_load_failed = False
        self._phrase_embeddings: np.ndarray | None = None
        self._phrase_skill_indices: list[int] = []

    def _ensure_model_loaded(self) -> bool:
        if not self.enable_sbert or self._sbert_load_failed:
            return False
        if self._sbert_model is not None and self._phrase_embeddings is not None:
            return True

        try:
            model = load_sbert_model(
                model_name=self.model_name,
                cache_dir=self.cache_dir,
                offline_only=self.offline_only,
            )

            phrase_texts: list[str] = []
            phrase_skill_indices: list[int] = []
            for skill_idx, skill in enumerate(self.taxonomy):
                for phrase in (skill.name, *skill.synonyms_en, *skill.synonyms_ta):
                    cleaned = phrase.strip()
                    if cleaned:
                        phrase_texts.append(cleaned)
                        phrase_skill_indices.append(skill_idx)

            embeddings = model.encode(phrase_texts, normalize_embeddings=True)
            self._sbert_model = model
            self._phrase_embeddings = np.asarray(embeddings, dtype=np.float32)
            self._phrase_skill_indices = phrase_skill_indices
            return True
        except Exception as exc:
            logger.warning(
                "Sentence-BERT unavailable; falling back to rule-based skill extraction",
                exc_info=exc,
            )
            self._sbert_load_failed = True
            return False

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

        keyword_matches = self._rule_extractor.match_candidates(
            original_text=text,
            normalized_text=normalized,
            language=detected,
        )

        if not self._ensure_model_loaded():
            filtered = [item for item in keyword_matches.values() if item.confidence >= cutoff]
            filtered.sort(key=lambda s: (-s.confidence, s.name))
            return ExtractionOutput(
                detected_language=detected,
                normalized_text=normalized,
                skills=filtered,
                model_name=self._rule_extractor.model_name,
                model_version=self._rule_extractor.model_version,
                used_fallback=True,
            )

        assert self._sbert_model is not None
        assert self._phrase_embeddings is not None

        spans = split_candidate_spans(text)
        semantic_best: dict[str, tuple[float, str]] = {}

        if spans:
            span_embeddings = np.asarray(
                self._sbert_model.encode(spans, normalize_embeddings=True),
                dtype=np.float32,
            )
            # Cosine similarity matrix: shape (num_spans, num_phrases)
            sim_matrix = span_embeddings @ self._phrase_embeddings.T

            # Compute per-(span, skill) max similarity first, then apply anisotropy margin
            # above each span's median skill similarity so script-level baseline similarity
            # (especially in Tamil MiniLM embeddings) does not trigger false positives.
            num_spans = len(spans)
            num_skills = len(self.taxonomy)
            skill_sim = np.zeros((num_spans, num_skills), dtype=np.float32)
            for phrase_idx, skill_idx in enumerate(self._phrase_skill_indices):
                skill_sim[:, skill_idx] = np.maximum(
                    skill_sim[:, skill_idx],
                    sim_matrix[:, phrase_idx],
                )

            span_medians = np.median(skill_sim, axis=1)
            for skill_idx, skill in enumerate(self.taxonomy):
                col = skill_sim[:, skill_idx]
                best_span_idx = int(np.argmax(col))
                raw_sim = float(max(0.0, min(1.0, col[best_span_idx])))
                margin = float(col[best_span_idx] - span_medians[best_span_idx])
                # Calibrate SBERT-only score: requires both high similarity and distinctiveness.
                calibrated = raw_sim if (raw_sim >= 0.78 and margin >= 0.14) else raw_sim * 0.50
                semantic_best[skill.name] = (
                    float(max(0.0, min(1.0, calibrated))),
                    spans[best_span_idx],
                )

        merged: list[ExtractedSkill] = []
        for skill in self.taxonomy:
            kw = keyword_matches.get(skill.name)
            sem_score, sem_span = semantic_best.get(skill.name, (0.0, ""))

            if kw is not None:
                combined = max(kw.confidence, min(0.99, 0.75 * kw.confidence + 0.25 * sem_score))
                via = "hybrid" if sem_score >= cutoff else "keyword"
                span = kw.source_span
            elif sem_score >= cutoff:
                combined = sem_score
                via = "sbert"
                span = sem_span
            else:
                continue

            confidence = round(float(combined), 4)
            if confidence >= cutoff:
                merged.append(
                    ExtractedSkill(
                        name=skill.name,
                        confidence=confidence,
                        source_span=span,
                        matched_via=via,
                    )
                )

        merged.sort(key=lambda s: (-s.confidence, s.name))
        return ExtractionOutput(
            detected_language=detected,
            normalized_text=normalized,
            skills=merged,
            model_name=self.model_name,
            model_version=self.model_version,
            used_fallback=False,
        )


@lru_cache(maxsize=1)
def get_skill_extractor() -> HybridSBERTSkillExtractor:
    """Return cached hybrid SBERT skill extractor loaded from configured taxonomy."""
    taxonomy = load_taxonomy(settings.SKILL_TAXONOMY_PATH)
    return HybridSBERTSkillExtractor(taxonomy)
