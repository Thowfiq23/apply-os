"""Offline unit tests for the async vault repository.

A deterministic fake embedder and mocked ``AsyncSession`` keep these tests free
of any database socket or ONNX model download. SQL is compiled against the
PostgreSQL dialect so pgvector/FTS operators are verified without a server.
"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from sqlalchemy import Float
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from apply_os.db.models import ExperienceChunk, JobCatalog, QAMemory, UserVault
from apply_os.db.vault_repo import (
    MIN_QA_CACHE_SIMILARITY,
    HybridJobMatch,
    VaultNotFoundError,
    VaultRepository,
    build_chunk_embedding_text,
)
from apply_os.domain.models import (
    DomainTag,
    ExperienceCategory,
    QAMemoryModel,
    ResumeTrack,
    TrackScope,
    UserVaultModel,
)
from tests.unit.domain_factories import NOW, make_preferences, make_profile, make_vault

_FAKE_VECTOR = [0.6, 0.8] + [0.0] * 382


class FakeEmbedder:
    """Deterministic, network-free ``EmbeddingProvider`` test double."""

    def __init__(self, vector: list[float] | None = None) -> None:
        self._vector = list(vector or _FAKE_VECTOR)
        self.calls: list[str] = []

    def embed_text(self, text: str) -> list[float]:
        self.calls.append(text)
        return list(self._vector)

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_text(text) for text in texts]

    async def embed_text_async(self, text: str) -> list[float]:
        return self.embed_text(text)


def _make_session() -> AsyncMock:
    session = AsyncMock(spec=AsyncSession)
    session.add = MagicMock()
    session.delete = AsyncMock()
    session.flush = AsyncMock()
    session.get = AsyncMock(return_value=None)
    session.execute = AsyncMock()
    return session


def _make_result(
    *,
    rows: list[Any] | None = None,
    scalar: Any = None,
    first: Any = None,
) -> MagicMock:
    result = MagicMock()
    result.all.return_value = rows if rows is not None else []
    result.scalars.return_value.all.return_value = rows if rows is not None else []
    result.scalar_one_or_none.return_value = scalar
    result.first.return_value = first
    return result


def _make_vault_row(vault: UserVaultModel | None = None) -> UserVault:
    model = vault or make_vault()
    return UserVault(
        id=model.id,
        full_name=model.full_name,
        email=model.email,
        phone=model.phone,
        location_city=model.location_city,
        location_country=model.location_country,
        profile_json=model.profile_json.model_dump(mode="json"),
        preferences_json=model.preferences_json.model_dump(mode="json"),
        base_typst_template=model.base_typst_template,
        updated_at=NOW,
    )


def _make_chunk_row(
    *,
    chunk_id: UUID | None = None,
    title: str = "Backend Project",
    content: str = "Built APIs",
    tech_stack: list[str] | None = None,
    track_tags: list[str] | None = None,
    is_active: bool = True,
) -> ExperienceChunk:
    return ExperienceChunk(
        id=chunk_id or UUID(int=1),
        category="project",
        title=title,
        organization="Acme",
        date_range="2025",
        tech_stack=tech_stack or ["Python"],
        track_tags=track_tags or ["swe_backend"],
        content=content,
        metrics_json=[{"latency_ms": 120}],
        embedding=list(_FAKE_VECTOR),
        is_active=is_active,
        created_at=NOW,
        updated_at=NOW,
    )


def _make_qa_row(
    *,
    qa_id: UUID | None = None,
    usage_count: int = 3,
    track_scope: str = "all",
) -> QAMemory:
    return QAMemory(
        id=qa_id or UUID(int=2),
        canonical_question="Why do you want this role?",
        answer_text="I want to build deterministic systems.",
        question_category="motivation",
        track_scope=track_scope,
        cited_chunk_ids=[],
        usage_count=usage_count,
        embedding=list(_FAKE_VECTOR),
        approved_by_user=True,
        created_at=NOW,
        updated_at=NOW,
    )


def _make_job_row() -> JobCatalog:
    return JobCatalog(
        id=UUID(int=3),
        external_hash="a" * 64,
        source="greenhouse",
        ats_provider="greenhouse",
        company="Acme",
        title="Backend Engineer",
        domain_tag="swe_backend",
        location="Bengaluru",
        is_remote=False,
        apply_url="https://example.com/jobs/1",
        jd_text="Build REST APIs.",
        jd_embedding=list(_FAKE_VECTOR),
        posted_at=NOW,
        apply_deadline=None,
        is_starred=False,
        hard_filter_passed=True,
        hard_filter_reason=None,
        fit_score=Decimal("80.00"),
        estimated_tokens=1500,
        priority_score=Decimal("50.00"),
        status="queued",
        langgraph_thread_id=None,
        last_error_code=None,
        last_error_detail=None,
        attempt_count=0,
        created_at=NOW,
        updated_at=NOW,
    )


def _compile(statement: object) -> str:
    return str(statement.compile(dialect=postgresql.dialect()))


def _statement(session: AsyncMock) -> Any:
    return session.execute.await_args.args[0]


def _norm(vector: list[float]) -> float:
    return math.sqrt(math.fsum(value * value for value in vector))


@pytest.mark.unit
def test_build_chunk_embedding_text_is_canonical_and_deterministic() -> None:
    text = build_chunk_embedding_text(
        title="Backend API",
        tech_stack=["Python", "FastAPI"],
        content="Built APIs.",
        metrics_json=[{"throughput": 5, "latency_ms": 120}],
    )

    assert (
        text
        == "Backend API\nTech: Python, FastAPI\nBuilt APIs.\nMetrics: latency_ms=120, throughput=5"
    )


@pytest.mark.unit
def test_build_chunk_embedding_text_omits_empty_sections() -> None:
    assert (
        build_chunk_embedding_text(
            title="Certification",
            tech_stack=[],
            content="AWS Cloud Practitioner.",
            metrics_json=[],
        )
        == "Certification\nAWS Cloud Practitioner."
    )


@pytest.mark.unit
async def test_create_chunk_auto_embeds_and_persists_a_unit_vector() -> None:
    session = _make_session()
    embedder = FakeEmbedder()
    repository = VaultRepository(session, embedder)

    created = await repository.create_chunk(
        category=ExperienceCategory.PROJECT,
        title="Backend API",
        content="Built APIs.",
        tech_stack=["Python", "FastAPI"],
        track_tags=[ResumeTrack.SWE_BACKEND],
        metrics_json=[{"latency_ms": 120}],
    )

    assert embedder.calls == [
        "Backend API\nTech: Python, FastAPI\nBuilt APIs.\nMetrics: latency_ms=120"
    ]
    session.add.assert_called_once()
    added = session.add.call_args.args[0]
    assert isinstance(added, ExperienceChunk)
    assert len(added.embedding) == 384
    assert _norm(added.embedding) == pytest.approx(1.0)
    assert created.id == added.id
    assert created.tech_stack == ["Python", "FastAPI"]
    assert created.track_tags == [ResumeTrack.SWE_BACKEND]
    session.flush.assert_awaited_once()


@pytest.mark.unit
async def test_update_chunk_rebuilds_the_embedding() -> None:
    session = _make_session()
    row = _make_chunk_row(content="Old content")
    session.get.return_value = row
    embedder = FakeEmbedder()
    repository = VaultRepository(session, embedder)

    updated = await repository.update_chunk(row.id, content="Rebuilt APIs.")

    assert embedder.calls == [
        "Backend Project\nTech: Python\nRebuilt APIs.\nMetrics: latency_ms=120"
    ]
    assert updated.content == "Rebuilt APIs."
    assert row.content == "Rebuilt APIs."
    assert _norm(row.embedding) == pytest.approx(1.0)
    session.flush.assert_awaited_once()


@pytest.mark.unit
async def test_update_chunk_can_replace_tags_metrics_and_tech_stack() -> None:
    session = _make_session()
    row = _make_chunk_row()
    session.get.return_value = row
    repository = VaultRepository(session, FakeEmbedder())

    updated = await repository.update_chunk(
        row.id,
        title="Data Pipeline",
        tech_stack=["Spark"],
        track_tags=[ResumeTrack.DATA_ENGINEERING],
        metrics_json=[],
    )

    assert updated.title == "Data Pipeline"
    assert updated.tech_stack == ["Spark"]
    assert updated.track_tags == [ResumeTrack.DATA_ENGINEERING]
    assert updated.metrics_json == []


@pytest.mark.unit
async def test_update_chunk_raises_for_unknown_id() -> None:
    session = _make_session()
    repository = VaultRepository(session, FakeEmbedder())

    with pytest.raises(VaultNotFoundError):
        await repository.update_chunk(UUID(int=99), content="Nope")


@pytest.mark.unit
async def test_soft_delete_chunk_deactivates_without_deleting() -> None:
    session = _make_session()
    row = _make_chunk_row()
    session.get.return_value = row
    repository = VaultRepository(session, FakeEmbedder())

    assert await repository.soft_delete_chunk(row.id) is True
    assert row.is_active is False
    session.delete.assert_not_awaited()
    session.flush.assert_awaited_once()


@pytest.mark.unit
async def test_soft_delete_chunk_returns_false_for_unknown_id() -> None:
    session = _make_session()
    repository = VaultRepository(session, FakeEmbedder())

    assert await repository.soft_delete_chunk(UUID(int=99)) is False


@pytest.mark.unit
async def test_list_chunks_applies_active_category_and_track_filters() -> None:
    session = _make_session()
    row = _make_chunk_row()
    session.execute.return_value = _make_result(rows=[row])
    repository = VaultRepository(session, FakeEmbedder())

    chunks = await repository.list_chunks(
        category=ExperienceCategory.PROJECT,
        track_tag=ResumeTrack.SWE_BACKEND,
    )

    assert [chunk.id for chunk in chunks] == [row.id]
    sql = _compile(_statement(session))
    assert "experience_chunks.category" in sql
    assert "experience_chunks.is_active IS true" in sql
    assert "track_tags @>" in sql


@pytest.mark.unit
async def test_list_chunks_can_disable_all_filters() -> None:
    session = _make_session()
    session.execute.return_value = _make_result(rows=[])
    repository = VaultRepository(session, FakeEmbedder())

    assert await repository.list_chunks(active_only=False) == []
    assert "WHERE" not in _compile(_statement(session))


@pytest.mark.unit
async def test_search_relevant_chunks_uses_pgvector_cosine_and_track_boost() -> None:
    session = _make_session()
    row = _make_chunk_row()
    session.execute.return_value = _make_result(rows=[(row, 0.87)])
    embedder = FakeEmbedder()
    repository = VaultRepository(session, embedder)

    matches = await repository.search_relevant_chunks(
        "async backend APIs",
        resume_track=ResumeTrack.SWE_BACKEND,
        limit=2,
    )

    assert embedder.calls == ["async backend APIs"]
    assert len(matches) == 1
    assert matches[0][0].id == row.id
    assert matches[0][1] == pytest.approx(0.87)
    sql = _compile(_statement(session))
    assert "<=>" in sql
    assert "CASE" in sql
    assert "track_tags @>" in sql
    assert "least(" in sql
    assert "LIMIT" in sql
    compiled = _statement(session).compile(dialect=postgresql.dialect())
    assert any(
        isinstance(bind.type, Float) and bind.value == 1.0 for bind in compiled.binds.values()
    )


@pytest.mark.unit
async def test_search_relevant_chunks_skips_boost_without_a_track() -> None:
    session = _make_session()
    session.execute.return_value = _make_result(rows=[(_make_chunk_row(), 0.5)])
    repository = VaultRepository(session, FakeEmbedder())

    await repository.search_relevant_chunks("query")

    sql = _compile(_statement(session))
    assert "CASE" not in sql
    assert "least(" not in sql


@pytest.mark.unit
async def test_search_relevant_chunks_rejects_non_positive_limit() -> None:
    session = _make_session()
    embedder = FakeEmbedder()
    repository = VaultRepository(session, embedder)

    with pytest.raises(ValueError, match="limit"):
        await repository.search_relevant_chunks("query", limit=0)

    assert embedder.calls == []
    session.execute.assert_not_awaited()


@pytest.mark.unit
async def test_list_qa_memory_includes_global_and_track_scoped_answers() -> None:
    session = _make_session()
    row = _make_qa_row()
    session.execute.return_value = _make_result(rows=[row])
    repository = VaultRepository(session, FakeEmbedder())

    memories = await repository.list_qa_memory(TrackScope.SWE_BACKEND)

    assert [memory.id for memory in memories] == [row.id]
    assert "qa_memory.track_scope IN" in _compile(_statement(session))


@pytest.mark.unit
async def test_list_qa_memory_without_scope_returns_every_track() -> None:
    session = _make_session()
    session.execute.return_value = _make_result(rows=[])
    repository = VaultRepository(session, FakeEmbedder())

    assert await repository.list_qa_memory() == []
    assert "track_scope IN" not in _compile(_statement(session))


@pytest.mark.unit
async def test_upsert_qa_memory_inserts_and_auto_embeds_the_question() -> None:
    session = _make_session()
    embedder = FakeEmbedder()
    repository = VaultRepository(session, embedder)
    memory = QAMemoryModel(
        canonical_question="Why this company?",
        answer_text="Because the mission fits my verified projects.",
        question_category="motivation",
        track_scope=TrackScope.AI_ML_AGENTIC,
    )

    saved = await repository.upsert_qa_memory(memory)

    assert embedder.calls == ["Why this company?"]
    session.add.assert_called_once()
    added = session.add.call_args.args[0]
    assert isinstance(added, QAMemory)
    assert _norm(added.embedding) == pytest.approx(1.0)
    assert saved.track_scope is TrackScope.AI_ML_AGENTIC
    assert saved.canonical_question == "Why this company?"


@pytest.mark.unit
async def test_upsert_qa_memory_updates_an_existing_row() -> None:
    session = _make_session()
    row = _make_qa_row()
    session.get.return_value = row
    repository = VaultRepository(session, FakeEmbedder())
    memory = QAMemoryModel(
        id=row.id,
        canonical_question="Updated question?",
        answer_text="Updated answer.",
        question_category="behavioral",
        track_scope=TrackScope.ALL,
    )

    saved = await repository.upsert_qa_memory(memory)

    assert saved.canonical_question == "Updated question?"
    assert saved.answer_text == "Updated answer."
    assert row.question_category == "behavioral"
    session.add.assert_not_called()
    session.flush.assert_awaited_once()


@pytest.mark.unit
async def test_delete_qa_memory_hard_deletes_and_reports_missing() -> None:
    session = _make_session()
    row = _make_qa_row()
    session.get.return_value = row
    repository = VaultRepository(session, FakeEmbedder())

    assert await repository.delete_qa_memory(row.id) is True
    session.delete.assert_awaited_once_with(row)

    session.get.return_value = None
    assert await repository.delete_qa_memory(UUID(int=99)) is False


@pytest.mark.unit
async def test_find_cached_qa_match_filters_and_increments_usage() -> None:
    session = _make_session()
    row = _make_qa_row(usage_count=3)
    session.execute.return_value = _make_result(first=(row, 0.93))
    embedder = FakeEmbedder()
    repository = VaultRepository(session, embedder)

    match = await repository.find_cached_qa_match(
        "Why do you want this role?", ResumeTrack.SWE_BACKEND
    )

    assert match is not None
    memory, similarity = match
    assert similarity == pytest.approx(0.93)
    assert memory.usage_count == 4
    assert row.usage_count == 4
    assert embedder.calls == ["Why do you want this role?"]
    session.flush.assert_awaited_once()

    sql = _compile(_statement(session))
    statement = _statement(session)
    compiled = statement.compile(dialect=postgresql.dialect())
    assert "<=>" in sql
    assert "approved_by_user IS true" in sql
    assert "track_scope IN" in sql
    assert MIN_QA_CACHE_SIMILARITY in compiled.params.values()
    assert any(
        isinstance(bind.type, Float) and bind.value == 1.0 for bind in compiled.binds.values()
    )


@pytest.mark.unit
async def test_find_cached_qa_match_rejects_unsafe_similarity_thresholds() -> None:
    session = _make_session()
    embedder = FakeEmbedder()
    repository = VaultRepository(session, embedder)

    with pytest.raises(ValueError, match=r"0\.9"):
        await repository.find_cached_qa_match(
            "question", ResumeTrack.SWE_BACKEND, min_similarity=0.5
        )

    assert embedder.calls == []
    session.execute.assert_not_awaited()


@pytest.mark.unit
async def test_find_cached_qa_match_returns_none_when_nothing_passes() -> None:
    session = _make_session()
    session.execute.return_value = _make_result(first=None)
    repository = VaultRepository(session, FakeEmbedder())

    assert await repository.find_cached_qa_match("question", ResumeTrack.SWE_BACKEND) is None
    session.flush.assert_not_awaited()


@pytest.mark.unit
async def test_get_vault_returns_none_when_empty() -> None:
    session = _make_session()
    session.execute.return_value = _make_result(scalar=None)
    repository = VaultRepository(session, FakeEmbedder())

    assert await repository.get_vault() is None


@pytest.mark.unit
async def test_get_vault_parses_jsonb_into_strict_domain_models() -> None:
    session = _make_session()
    session.execute.return_value = _make_result(scalar=_make_vault_row())
    repository = VaultRepository(session, FakeEmbedder())

    vault = await repository.get_vault()

    assert vault is not None
    assert vault.full_name == "Ada Lovelace"
    assert vault.profile_json.degree_legal_title == (
        "B.Tech in Artificial Intelligence and Data Science"
    )
    assert vault.preferences_json.target_domains == [DomainTag.SWE_BACKEND]


@pytest.mark.unit
async def test_upsert_vault_inserts_a_new_row() -> None:
    session = _make_session()
    session.execute.return_value = _make_result(scalar=None)
    repository = VaultRepository(session, FakeEmbedder())

    saved = await repository.upsert_vault(make_vault(full_name="Grace Hopper"))

    assert saved.full_name == "Grace Hopper"
    session.add.assert_called_once()
    added = session.add.call_args.args[0]
    assert isinstance(added, UserVault)
    assert added.profile_json["degree_legal_title"] == (
        "B.Tech in Artificial Intelligence and Data Science"
    )
    assert added.updated_at is not None
    session.flush.assert_awaited_once()


@pytest.mark.unit
async def test_upsert_vault_updates_an_existing_row() -> None:
    session = _make_session()
    row = _make_vault_row()
    session.execute.return_value = _make_result(scalar=row)
    repository = VaultRepository(session, FakeEmbedder())

    saved = await repository.upsert_vault(
        make_vault(full_name="Grace Hopper", preferences=make_preferences(target_domains=[]))
    )

    assert saved.full_name == "Grace Hopper"
    assert row.full_name == "Grace Hopper"
    assert row.preferences_json["target_domains"] == []
    assert row.profile_json == make_profile().model_dump(mode="json")
    session.add.assert_not_called()
    session.flush.assert_awaited_once()


@pytest.mark.unit
async def test_hybrid_search_jobs_builds_fts_and_pgvector_sql() -> None:
    session = _make_session()
    job_row = _make_job_row()
    session.execute.return_value = _make_result(rows=[(job_row, 0.42, 0.81, 0.654)])
    embedder = FakeEmbedder()
    repository = VaultRepository(session, embedder)

    matches = await repository.hybrid_search_jobs(
        "remote backend engineer",
        domain_tag=DomainTag.SWE_BACKEND,
        limit=5,
    )

    assert embedder.calls == ["remote backend engineer"]
    assert len(matches) == 1
    match = matches[0]
    assert isinstance(match, HybridJobMatch)
    assert match.job.id == job_row.id
    assert match.job.fit_score == 80.0
    assert match.text_rank == pytest.approx(0.42)
    assert match.vector_similarity == pytest.approx(0.81)
    assert match.hybrid_score == pytest.approx(0.654)

    sql = _compile(_statement(session))
    assert "ts_rank_cd" in sql
    assert "plainto_tsquery" in sql
    assert "<=>" in sql
    assert "jd_tsv" in sql
    assert "jobs_catalog.domain_tag" in sql
    assert "LIMIT" in sql
    compiled = _statement(session).compile(dialect=postgresql.dialect())
    assert any(
        isinstance(bind.type, Float) and bind.value == 1.0 for bind in compiled.binds.values()
    )


@pytest.mark.unit
async def test_hybrid_search_jobs_omits_domain_filter_when_not_requested() -> None:
    session = _make_session()
    session.execute.return_value = _make_result(rows=[])
    repository = VaultRepository(session, FakeEmbedder())

    assert await repository.hybrid_search_jobs("query") == []

    sql = _compile(_statement(session))
    assert "domain_tag = " not in sql
    assert "jd_embedding IS NOT NULL" in sql
