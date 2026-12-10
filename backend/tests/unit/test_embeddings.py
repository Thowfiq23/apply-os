"""Offline unit tests for the local FastEmbed provider.

The real ONNX model is never downloaded here: ``fastembed.TextEmbedding`` is
monkeypatched with a deterministic fake before the provider is constructed.
"""

from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import ClassVar

import fastembed
import numpy as np
import pytest

from apply_os.config import Settings
from apply_os.scoring.embeddings import (
    EMBEDDING_DIMENSIONS,
    EmbeddingDimensionError,
    EmbeddingError,
    EmbeddingZeroVectorError,
    FastEmbedProvider,
    normalize_vector,
)


class FakeTextEmbedding:
    """Deterministic stand-in for ``fastembed.TextEmbedding``."""

    instances: ClassVar[list[FakeTextEmbedding]] = []
    vectors: ClassVar[dict[str, list[float]]] = {}

    def __init__(self, model_name: str, cache_dir: str) -> None:
        self.model_name = model_name
        self.cache_dir = cache_dir
        self.thread_ids: list[int] = []
        FakeTextEmbedding.instances.append(self)

    def embed(self, documents: list[str]) -> list[np.ndarray]:
        self.thread_ids.append(threading.get_ident())
        vectors = []
        for document in documents:
            payload = FakeTextEmbedding.vectors.get(document, [3.0, 4.0] + [0.0] * 382)
            vectors.append(np.asarray(payload, dtype=np.float32))
        return vectors


@pytest.fixture(autouse=True)
def _reset_fake_text_embedding() -> None:
    FakeTextEmbedding.instances.clear()
    FakeTextEmbedding.vectors.clear()


@pytest.fixture
def patched_fastembed(monkeypatch: pytest.MonkeyPatch) -> type[FakeTextEmbedding]:
    monkeypatch.setattr(fastembed, "TextEmbedding", FakeTextEmbedding)
    return FakeTextEmbedding


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        fastembed_model="test/bge-small",
        fastembed_cache_dir=Path("data/test-models"),
    )


def _unit_norm(vector: list[float]) -> float:
    return math.sqrt(math.fsum(value * value for value in vector))


@pytest.mark.unit
def test_normalize_vector_produces_unit_l2_norm() -> None:
    normalized = normalize_vector([3.0, 4.0] + [0.0] * 382)

    assert normalized[0] == pytest.approx(0.6)
    assert normalized[1] == pytest.approx(0.8)
    assert len(normalized) == EMBEDDING_DIMENSIONS
    assert _unit_norm(normalized) == pytest.approx(1.0)


@pytest.mark.unit
def test_normalize_vector_rejects_wrong_dimensions() -> None:
    with pytest.raises(EmbeddingDimensionError, match="384"):
        normalize_vector([1.0, 0.0, 0.0])


@pytest.mark.unit
def test_normalize_vector_rejects_zero_norm() -> None:
    with pytest.raises(EmbeddingZeroVectorError):
        normalize_vector([0.0] * EMBEDDING_DIMENSIONS)


@pytest.mark.unit
def test_normalize_vector_rejects_non_finite_values() -> None:
    with pytest.raises(EmbeddingError, match="finite"):
        normalize_vector([math.inf] + [0.0] * 383)


@pytest.mark.unit
def test_provider_does_not_initialize_model_at_construction(
    patched_fastembed: type[FakeTextEmbedding], settings: Settings
) -> None:
    provider = FastEmbedProvider(settings)

    assert patched_fastembed.instances == []
    assert provider.model_name == "test/bge-small"


@pytest.mark.unit
def test_provider_lazily_initializes_a_single_model(
    patched_fastembed: type[FakeTextEmbedding], settings: Settings
) -> None:
    provider = FastEmbedProvider(settings)

    first = provider.embed_text("first")
    second = provider.embed_text("second")

    assert len(patched_fastembed.instances) == 1
    model = patched_fastembed.instances[0]
    assert model.model_name == "test/bge-small"
    assert model.cache_dir == str(settings.fastembed_cache_dir)
    assert first == second
    assert _unit_norm(first) == pytest.approx(1.0)


@pytest.mark.unit
def test_provider_rejects_wrong_dimension_output(
    patched_fastembed: type[FakeTextEmbedding], settings: Settings
) -> None:
    patched_fastembed.vectors["bad"] = [0.1] * 383
    provider = FastEmbedProvider(settings)

    with pytest.raises(EmbeddingDimensionError):
        provider.embed_text("bad")


@pytest.mark.unit
def test_provider_rejects_zero_vector_output(
    patched_fastembed: type[FakeTextEmbedding], settings: Settings
) -> None:
    patched_fastembed.vectors["zero"] = [0.0] * EMBEDDING_DIMENSIONS
    provider = FastEmbedProvider(settings)

    with pytest.raises(EmbeddingZeroVectorError):
        provider.embed_text("zero")


@pytest.mark.unit
def test_batch_embedding_normalizes_every_vector_in_one_call(
    patched_fastembed: type[FakeTextEmbedding], settings: Settings
) -> None:
    patched_fastembed.vectors["a"] = [3.0, 4.0] + [0.0] * 382
    patched_fastembed.vectors["b"] = [0.0, 5.0] + [0.0] * 382
    provider = FastEmbedProvider(settings)

    vectors = provider.embed_batch(["a", "b"])

    assert len(vectors) == 2
    assert vectors[0][0] == pytest.approx(0.6)
    assert vectors[1][1] == pytest.approx(1.0)
    assert all(_unit_norm(vector) == pytest.approx(1.0) for vector in vectors)
    assert len(patched_fastembed.instances[0].thread_ids) == 1


@pytest.mark.unit
def test_empty_batch_does_not_load_the_model(
    patched_fastembed: type[FakeTextEmbedding], settings: Settings
) -> None:
    provider = FastEmbedProvider(settings)

    assert provider.embed_batch([]) == []
    assert patched_fastembed.instances == []


@pytest.mark.unit
async def test_embed_text_async_offloads_cpu_work_to_a_worker_thread(
    patched_fastembed: type[FakeTextEmbedding], settings: Settings
) -> None:
    provider = FastEmbedProvider(settings)
    main_thread = threading.get_ident()

    vector = await provider.embed_text_async("async text")

    assert _unit_norm(vector) == pytest.approx(1.0)
    model = patched_fastembed.instances[0]
    assert model.thread_ids
    assert all(thread_id != main_thread for thread_id in model.thread_ids)


@pytest.mark.unit
async def test_embed_batch_async_normalizes_and_returns_all_vectors(
    patched_fastembed: type[FakeTextEmbedding], settings: Settings
) -> None:
    provider = FastEmbedProvider(settings)
    main_thread = threading.get_ident()

    vectors = await provider.embed_batch_async(["one", "two", "three"])

    assert len(vectors) == 3
    assert all(len(vector) == EMBEDDING_DIMENSIONS for vector in vectors)
    assert all(_unit_norm(vector) == pytest.approx(1.0) for vector in vectors)
    assert all(thread_id != main_thread for thread_id in patched_fastembed.instances[0].thread_ids)
