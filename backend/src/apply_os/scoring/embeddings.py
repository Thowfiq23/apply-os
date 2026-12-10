"""Local FastEmbed provider with strict pgvector invariants.

Importing this module never imports ONNX runtime or downloads model weights.
``FastEmbedProvider`` creates ``fastembed.TextEmbedding`` lazily on the first
embedding request, behind a process-wide lock, and every returned vector is
verified to be 384-dimensional and L2-normalized so pgvector cosine distance is
exact.
"""

from __future__ import annotations

import asyncio
import math
import threading
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Protocol

from apply_os.config import get_settings

if TYPE_CHECKING:
    from collections.abc import Iterable

    from apply_os.config import Settings

__all__ = [
    "EMBEDDING_DIMENSIONS",
    "EmbeddingDimensionError",
    "EmbeddingError",
    "EmbeddingProvider",
    "EmbeddingZeroVectorError",
    "FastEmbedProvider",
    "normalize_vector",
]

EMBEDDING_DIMENSIONS = 384
_UNIT_NORM_TOLERANCE = 1e-9


class EmbeddingError(RuntimeError):
    """Base error for deterministic local embedding failures."""


class EmbeddingDimensionError(EmbeddingError):
    """Raised when a provider returns a vector that is not 384-dimensional."""


class EmbeddingZeroVectorError(EmbeddingError):
    """Raised when a vector has zero (or non-positive) L2 norm."""


class EmbeddingProvider(Protocol):
    """Structural contract so repositories and scorers test without ONNX."""

    def embed_text(self, text: str) -> list[float]:
        """Return a normalized 384-dimensional embedding for one text."""
        ...

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        """Return normalized embeddings for a batch, preserving input order."""
        ...

    async def embed_text_async(self, text: str) -> list[float]:
        """Return one embedding without blocking the event loop."""
        ...


class _TextEmbeddingModel(Protocol):
    def embed(self, documents: list[str]) -> Iterable[object]: ...


def normalize_vector(
    vector: Sequence[float],
    *,
    dimensions: int = EMBEDDING_DIMENSIONS,
) -> list[float]:
    """Validate dimensions and return the L2 unit-normalized vector.

    Raises:
        EmbeddingDimensionError: The vector has the wrong size.
        EmbeddingError: The vector contains NaN/infinity.
        EmbeddingZeroVectorError: The vector has zero norm.
    """
    if len(vector) != dimensions:
        raise EmbeddingDimensionError(
            f"embedding must have exactly {dimensions} dimensions, got {len(vector)}"
        )

    values = [float(value) for value in vector]
    if not all(math.isfinite(value) for value in values):
        raise EmbeddingError("embedding must contain only finite values")

    norm = math.sqrt(math.fsum(value * value for value in values))
    if norm <= 0.0:
        raise EmbeddingZeroVectorError("embedding must not have zero L2 norm")

    normalized = [value / norm for value in values]
    normalized_norm = math.sqrt(math.fsum(value * value for value in normalized))
    if abs(normalized_norm - 1.0) > _UNIT_NORM_TOLERANCE:
        raise EmbeddingError(f"embedding normalization failed: norm={normalized_norm!r} is not 1.0")
    return normalized


def _to_float_list(raw: object) -> list[float]:
    """Convert a fastembed ``numpy.ndarray`` or sequence into plain floats."""
    tolist: Any = getattr(raw, "tolist", None)
    if callable(tolist):
        raw = tolist()
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise EmbeddingError(f"embedding model returned unsupported value: {type(raw)!r}")
    return [float(value) for value in raw]


class FastEmbedProvider:
    """Thread-safe lazy wrapper around ``fastembed.TextEmbedding``.

    The singleton is per-provider-instance and initialized on the first call,
    never during import or construction. All CPU inference is synchronous; use
    the ``*_async`` wrappers from async code so the event loop stays free.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        resolved = settings if settings is not None else get_settings()
        self._model_name = resolved.fastembed_model
        self._cache_dir = resolved.fastembed_cache_dir
        self._model: _TextEmbeddingModel | None = None
        self._model_lock = threading.Lock()

    @property
    def model_name(self) -> str:
        """Configured fastembed model identifier."""
        return self._model_name

    def _load_model(self) -> _TextEmbeddingModel:
        model = self._model
        if model is not None:
            return model

        with self._model_lock:
            if self._model is None:
                from fastembed import TextEmbedding

                self._model = TextEmbedding(
                    model_name=self._model_name,
                    cache_dir=str(self._cache_dir),
                )
            return self._model

    def embed_text(self, text: str) -> list[float]:
        """Embed one text synchronously (used by sync callers and threads)."""
        return self._embed_many([text])[0]

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed a batch in one model call, preserving input order."""
        if not texts:
            return []
        return self._embed_many(list(texts))

    def _embed_many(self, texts: list[str]) -> list[list[float]]:
        model = self._load_model()
        raw_vectors = list(model.embed(texts))
        if len(raw_vectors) != len(texts):
            raise EmbeddingError(
                f"embedding model returned {len(raw_vectors)} vectors for {len(texts)} texts"
            )
        return [normalize_vector(_to_float_list(raw)) for raw in raw_vectors]

    async def embed_text_async(self, text: str) -> list[float]:
        """Run one embedding in a worker thread, never on the event loop."""
        return await asyncio.to_thread(self.embed_text, text)

    async def embed_batch_async(self, texts: Sequence[str]) -> list[list[float]]:
        """Run a batch embedding in a worker thread, preserving order."""
        return await asyncio.to_thread(self.embed_batch, list(texts))
