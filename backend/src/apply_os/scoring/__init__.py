"""Local embeddings, domain classification, and hybrid scoring."""

from apply_os.scoring.embeddings import (
    EMBEDDING_DIMENSIONS,
    EmbeddingDimensionError,
    EmbeddingError,
    EmbeddingProvider,
    EmbeddingZeroVectorError,
    FastEmbedProvider,
    normalize_vector,
)
from apply_os.scoring.matcher import (
    build_profile_summary_text,
    classify_domain_tag,
    compute_hybrid_fit_score,
)

__all__ = [
    "EMBEDDING_DIMENSIONS",
    "EmbeddingDimensionError",
    "EmbeddingError",
    "EmbeddingProvider",
    "EmbeddingZeroVectorError",
    "FastEmbedProvider",
    "build_profile_summary_text",
    "classify_domain_tag",
    "compute_hybrid_fit_score",
    "normalize_vector",
]
