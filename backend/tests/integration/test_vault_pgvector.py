"""Opt-in live integration test: real FastEmbed + Supabase pgvector.

Skipped unless ``RUN_INTEGRATION_TESTS=1`` and ``DATABASE_URL`` are set. The
test opens one transaction, inserts real chunks and Q&A memory, searches them,
and rolls the transaction back so no rows survive.
"""

from __future__ import annotations

import math
import os

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from apply_os.config import Settings, get_settings
from apply_os.db.session import build_async_engine
from apply_os.db.vault_repo import VaultRepository
from apply_os.domain.models import (
    ExperienceCategory,
    QAMemoryModel,
    ResumeTrack,
    TrackScope,
)
from apply_os.scoring.embeddings import EMBEDDING_DIMENSIONS, FastEmbedProvider

_INTEGRATION_ENABLED = os.environ.get("RUN_INTEGRATION_TESTS") == "1" and bool(
    os.environ.get("DATABASE_URL")
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not _INTEGRATION_ENABLED,
        reason="set RUN_INTEGRATION_TESTS=1 and DATABASE_URL to run live pgvector tests",
    ),
]


@pytest.mark.integration
async def test_fastembed_vault_round_trip_in_rolled_back_transaction() -> None:
    get_settings.cache_clear()
    settings = Settings()
    provider = FastEmbedProvider(settings)
    engine = build_async_engine(settings)

    probe = await provider.embed_text_async("Async Python backend APIs with FastAPI and PostgreSQL")
    assert len(probe) == EMBEDDING_DIMENSIONS
    assert math.sqrt(math.fsum(value * value for value in probe)) == pytest.approx(1.0)

    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            session = AsyncSession(bind=connection, expire_on_commit=False)
            try:
                repository = VaultRepository(session, provider)

                primary = await repository.create_chunk(
                    category=ExperienceCategory.PROJECT,
                    title="ApplyOS pgvector integration",
                    organization="ApplyOS",
                    date_range="2026",
                    tech_stack=["Python", "FastAPI", "pgvector"],
                    track_tags=[ResumeTrack.SWE_BACKEND],
                    content=(
                        "Built an async FastAPI backend with SQLAlchemy and pgvector "
                        "cosine search over experience chunks."
                    ),
                    metrics_json=[{"latency_ms": 35}],
                )
                secondary = await repository.create_chunk(
                    category=ExperienceCategory.PROJECT,
                    title="ApplyOS integration data pipeline",
                    tech_stack=["Spark", "Airflow"],
                    track_tags=[ResumeTrack.DATA_ENGINEERING],
                    content="Built ETL pipelines with Spark and Airflow.",
                    metrics_json=[],
                )

                assert len(primary.embedding) == EMBEDDING_DIMENSIONS
                assert primary.embedding != secondary.embedding

                matches = await repository.search_relevant_chunks(
                    "async FastAPI service with vector search",
                    resume_track=ResumeTrack.SWE_BACKEND,
                    limit=50,
                )
                match_ids = [chunk.id for chunk, _ in matches]
                assert primary.id in match_ids
                assert all(-1.05 <= score <= 1.05 for _, score in matches)

                memory = QAMemoryModel(
                    canonical_question="Why do you want to work on ApplyOS integration?",
                    answer_text="I want to build deterministic agentic systems.",
                    question_category="motivation",
                    track_scope=TrackScope.SWE_BACKEND,
                    cited_chunk_ids=[primary.id],
                )
                saved_memory = await repository.upsert_qa_memory(memory)

                cached = await repository.find_cached_qa_match(
                    "Why do you want to work on ApplyOS integration?",
                    ResumeTrack.SWE_BACKEND,
                )
                assert cached is not None
                cached_memory, similarity = cached
                assert cached_memory.id == saved_memory.id
                assert cached_memory.usage_count == 2
                assert similarity >= 0.90

                assert await repository.soft_delete_chunk(secondary.id) is True
                active_chunks = await repository.list_chunks(
                    category=ExperienceCategory.PROJECT,
                )
                active_ids = {chunk.id for chunk in active_chunks}
                assert primary.id in active_ids
                assert secondary.id not in active_ids
            finally:
                await session.close()
                await transaction.rollback()
    finally:
        await engine.dispose()
