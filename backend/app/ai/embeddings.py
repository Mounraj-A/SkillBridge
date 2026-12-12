from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from app.core.config import settings

EMBEDDING_DIMENSION = 384
CRITERION_EMBEDDING_TEXT_FORMAT = "{nos_title}: {criterion_description}"


def format_criterion_embedding_text(nos_title: str, criterion_description: str) -> str:
    """Format canonical criterion text: '<NOS title>: <criterion description>'."""
    return f"{nos_title.strip()}: {criterion_description.strip()}"


def load_sbert_model(
    *,
    model_name: str = settings.SBERT_MODEL_NAME,
    cache_dir: str | Path = settings.AI_MODEL_CACHE_DIR,
    offline_only: bool = settings.AI_OFFLINE_ONLY,
) -> Any:
    """Load the shared multilingual Sentence-BERT model using offline cache first."""
    from sentence_transformers import SentenceTransformer

    hf_cache = Path(cache_dir) / "hf"
    hf_cache.mkdir(parents=True, exist_ok=True)
    try:
        return SentenceTransformer(
            model_name,
            cache_folder=str(hf_cache),
            local_files_only=True,
        )
    except Exception:
        if offline_only:
            raise
        return SentenceTransformer(
            model_name,
            cache_folder=str(hf_cache),
            local_files_only=False,
        )


@lru_cache(maxsize=2)
def _get_cached_sbert_model(
    model_name: str, cache_dir: str, offline_only: bool
) -> Any:
    return load_sbert_model(
        model_name=model_name,
        cache_dir=cache_dir,
        offline_only=offline_only,
    )


def encode_normalized_texts(
    texts: list[str],
    *,
    model_name: str = settings.SBERT_MODEL_NAME,
    cache_dir: str | Path = settings.AI_MODEL_CACHE_DIR,
    offline_only: bool = settings.AI_OFFLINE_ONLY,
) -> list[list[float]]:
    """Compute L2-normalized 384-d embeddings with the shared Sentence-BERT model."""
    if not texts:
        return []
    model = _get_cached_sbert_model(model_name, str(cache_dir), offline_only)
    vectors = np.asarray(model.encode(texts, normalize_embeddings=True), dtype=np.float32)
    if vectors.ndim != 2 or vectors.shape[1] != EMBEDDING_DIMENSION:
        raise ValueError(
            f"Expected ({len(texts)}, {EMBEDDING_DIMENSION}) embeddings, got {vectors.shape}"
        )
    return [[float(v) for v in row] for row in vectors]
