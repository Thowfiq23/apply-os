"""Async repository for the user vault, experience chunks, Q&A memory, and jobs.

Repositories are the imperative shell: they own SQLAlchemy I/O and embedding
calls while the scoring/domain modules stay pure. Every chunk and Q&A embedding
is normalized before persistence so pgvector cosine distance stays exact.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, NamedTuple
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, Float, Select, case, func, select

from apply_os.db.models import ExperienceChunk, JobCatalog, QAMemory, UserVault
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    ExperienceCategory,
    ExperienceChunkModel,
    JobRecordModel,
    JobStatus,
    PreferencesJson,
    ProfileJson,
    QAMemoryModel,
    ResumeTrack,
    TrackScope,
    UserVaultModel,
)
from apply_os.scoring.embeddings import normalize_vector

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from apply_os.scoring.embeddings import EmbeddingProvider

__all__ = [
    "HYBRID_TEXT_WEIGHT",
    "HYBRID_VECTOR_WEIGHT",
    "MIN_QA_CACHE_SIMILARITY",
    "TRACK_MATCH_BOOST",
    "HybridJobMatch",
    "VaultNotFoundError",
    "VaultRepository",
    "build_chunk_embedding_text",
    "build_hybrid_jobs_statement",
]

type MetricValue = str | int | float | bool | None

MIN_QA_CACHE_SIMILARITY = 0.90
TRACK_MATCH_BOOST = 0.05
HYBRID_TEXT_WEIGHT = 0.40
HYBRID_VECTOR_WEIGHT = 0.60


class VaultNotFoundError(LookupError):
    """Raised when an update targets a vault row that does not exist."""


class HybridJobMatch(NamedTuple):
    """One ranked jobs_catalog row with its component and combined scores."""

    job: JobRecordModel
    text_rank: float
    vector_similarity: float
    hybrid_score: float


def _now() -> datetime:
    return datetime.now(UTC)


def _vault_to_model(row: UserVault) -> UserVaultModel:
    return UserVaultModel(
        id=row.id,
        full_name=row.full_name,
        email=row.email,
        phone=row.phone,
        location_city=row.location_city,
        location_country=row.location_country,
        profile_json=ProfileJson.model_validate(row.profile_json),
        preferences_json=PreferencesJson.model_validate(row.preferences_json),
        base_typst_template=row.base_typst_template,
        updated_at=row.updated_at,
    )


def _chunk_to_model(row: ExperienceChunk) -> ExperienceChunkModel:
    return ExperienceChunkModel(
        id=row.id,
        category=ExperienceCategory(row.category),
        title=row.title,
        organization=row.organization,
        date_range=row.date_range,
        tech_stack=list(row.tech_stack),
        track_tags=[ResumeTrack(tag) for tag in row.track_tags],
        content=row.content,
        metrics_json=[dict(metric) for metric in row.metrics_json],
        embedding=[float(value) for value in row.embedding],
        is_active=row.is_active,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _qa_to_model(row: QAMemory) -> QAMemoryModel:
    return QAMemoryModel(
        id=row.id,
        canonical_question=row.canonical_question,
        answer_text=row.answer_text,
        question_category=row.question_category,
        track_scope=TrackScope(row.track_scope),
        cited_chunk_ids=list(row.cited_chunk_ids),
        usage_count=row.usage_count,
        embedding=[float(value) for value in row.embedding],
        approved_by_user=row.approved_by_user,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _job_to_model(row: JobCatalog) -> JobRecordModel:
    return JobRecordModel(
        id=row.id,
        external_hash=row.external_hash,
        source=row.source,
        ats_provider=AtsProvider(row.ats_provider),
        company=row.company,
        title=row.title,
        domain_tag=DomainTag(row.domain_tag),
        location=row.location,
        is_remote=row.is_remote,
        apply_url=row.apply_url,
        jd_text=row.jd_text,
        posted_at=row.posted_at,
        apply_deadline=row.apply_deadline,
        is_starred=row.is_starred,
        hard_filter_passed=row.hard_filter_passed,
        hard_filter_reason=row.hard_filter_reason,
        fit_score=float(row.fit_score),
        estimated_tokens=row.estimated_tokens,
        priority_score=float(row.priority_score),
        status=JobStatus(row.status),
        langgraph_thread_id=row.langgraph_thread_id,
        last_error_code=(
            ApplyErrorCode(row.last_error_code) if row.last_error_code is not None else None
        ),
        last_error_detail=row.last_error_detail,
        attempt_count=row.attempt_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def build_chunk_embedding_text(
    *,
    title: str,
    tech_stack: Sequence[str],
    content: str,
    metrics_json: Sequence[Mapping[str, MetricValue]],
) -> str:
    """Build the canonical embedding text: title, tech, content, and metrics."""
    parts = [title.strip()]
    stack = [item.strip() for item in tech_stack if item.strip()]
    if stack:
        parts.append(f"Tech: {', '.join(stack)}")
    if content.strip():
        parts.append(content.strip())
    if metrics_json:
        metric_text = "; ".join(
            ", ".join(f"{key}={metric[key]}" for key in sorted(metric)) for metric in metrics_json
        )
        if metric_text:
            parts.append(f"Metrics: {metric_text}")
    return "\n".join(part for part in parts if part)


def build_hybrid_jobs_statement(
    *,
    query_text: str,
    embedding: Sequence[float],
    limit: int = 10,
    domain_tag: DomainTag | None = None,
) -> Select[Any]:
    """Build the FTS + pgvector ranking statement for ``jobs_catalog``.

    ``ts_rank_cd`` uses the generated ``jd_tsv`` column; cosine similarity uses
    pgvector's ``<=>`` operator. The hybrid score mirrors the
    ``0.4 * text + 0.6 * vector`` convention from the architecture docs.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")

    vector = list(embedding)
    text_rank = func.ts_rank_cd(
        JobCatalog.jd_tsv,
        func.plainto_tsquery("english", query_text),
    )
    vector_similarity = 1.0 - JobCatalog.jd_embedding.op("<=>", return_type=Float)(vector)
    hybrid_score = HYBRID_TEXT_WEIGHT * text_rank + HYBRID_VECTOR_WEIGHT * vector_similarity

    statement = (
        select(
            JobCatalog,
            text_rank.label("text_rank"),
            vector_similarity.label("vector_similarity"),
            hybrid_score.label("hybrid_score"),
        )
        .where(JobCatalog.jd_embedding.is_not(None))
        .order_by(
            hybrid_score.desc(),
            JobCatalog.created_at.desc(),
            JobCatalog.id.asc(),
        )
        .limit(limit)
    )
    if domain_tag is not None:
        statement = statement.where(JobCatalog.domain_tag == domain_tag.value)
    return statement


class VaultRepository:
    """Async persistence facade with automatic local embeddings."""

    def __init__(self, session: AsyncSession, embedder: EmbeddingProvider) -> None:
        self._session = session
        self._embedder = embedder

    async def _embed(self, text: str) -> list[float]:
        return normalize_vector(await self._embedder.embed_text_async(text))

    # --- User vault ---------------------------------------------------------
    async def get_vault(self) -> UserVaultModel | None:
        result = await self._session.execute(
            select(UserVault).order_by(UserVault.updated_at.desc()).limit(1)
        )
        row = result.scalar_one_or_none()
        return _vault_to_model(row) if row is not None else None

    async def upsert_vault(self, vault: UserVaultModel) -> UserVaultModel:
        result = await self._session.execute(
            select(UserVault).order_by(UserVault.updated_at.desc()).limit(1)
        )
        row = result.scalar_one_or_none()
        now = _now()
        profile_json = vault.profile_json.model_dump(mode="json")
        preferences_json = vault.preferences_json.model_dump(mode="json")

        if row is None:
            row = UserVault(
                id=vault.id,
                full_name=vault.full_name,
                email=vault.email,
                phone=vault.phone,
                location_city=vault.location_city,
                location_country=vault.location_country,
                profile_json=profile_json,
                preferences_json=preferences_json,
                base_typst_template=vault.base_typst_template,
                updated_at=now,
            )
            self._session.add(row)
        else:
            row.full_name = vault.full_name
            row.email = vault.email
            row.phone = vault.phone
            row.location_city = vault.location_city
            row.location_country = vault.location_country
            row.profile_json = profile_json
            row.preferences_json = preferences_json
            row.base_typst_template = vault.base_typst_template
            row.updated_at = now

        await self._session.flush()
        return _vault_to_model(row)

    # --- Experience chunks --------------------------------------------------
    async def list_chunks(
        self,
        category: ExperienceCategory | None = None,
        track_tag: ResumeTrack | None = None,
        active_only: bool = True,
    ) -> list[ExperienceChunkModel]:
        statement = select(ExperienceChunk)
        if active_only:
            statement = statement.where(ExperienceChunk.is_active.is_(True))
        if category is not None:
            statement = statement.where(ExperienceChunk.category == category.value)
        if track_tag is not None:
            statement = statement.where(ExperienceChunk.track_tags.contains([track_tag.value]))
        statement = statement.order_by(
            ExperienceChunk.created_at.desc(),
            ExperienceChunk.title.asc(),
            ExperienceChunk.id.asc(),
        )

        result = await self._session.execute(statement)
        return [_chunk_to_model(row) for row in result.scalars().all()]

    async def create_chunk(
        self,
        *,
        category: ExperienceCategory,
        title: str,
        content: str,
        organization: str | None = None,
        date_range: str | None = None,
        tech_stack: Sequence[str] | None = None,
        track_tags: Sequence[ResumeTrack] | None = None,
        metrics_json: Sequence[Mapping[str, MetricValue]] | None = None,
    ) -> ExperienceChunkModel:
        if not title.strip():
            raise ValueError("chunk title must not be empty")
        if not content.strip():
            raise ValueError("chunk content must not be empty")

        stack = list(tech_stack or ())
        tags = list(track_tags or ())
        metrics = [dict(metric) for metric in metrics_json or ()]
        embedding_text = build_chunk_embedding_text(
            title=title,
            tech_stack=stack,
            content=content,
            metrics_json=metrics,
        )
        embedding = await self._embed(embedding_text)
        now = _now()

        row = ExperienceChunk(
            id=uuid4(),
            category=category.value,
            title=title,
            organization=organization,
            date_range=date_range,
            tech_stack=stack,
            track_tags=[tag.value for tag in tags],
            content=content,
            metrics_json=metrics,
            embedding=embedding,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        self._session.add(row)
        await self._session.flush()
        return _chunk_to_model(row)

    async def update_chunk(
        self,
        chunk_id: UUID,
        *,
        category: ExperienceCategory | None = None,
        title: str | None = None,
        content: str | None = None,
        organization: str | None = None,
        date_range: str | None = None,
        tech_stack: Sequence[str] | None = None,
        track_tags: Sequence[ResumeTrack] | None = None,
        metrics_json: Sequence[Mapping[str, MetricValue]] | None = None,
    ) -> ExperienceChunkModel:
        row = await self._session.get(ExperienceChunk, chunk_id)
        if row is None:
            raise VaultNotFoundError(f"experience chunk {chunk_id} does not exist")

        if category is not None:
            row.category = category.value
        if title is not None:
            if not title.strip():
                raise ValueError("chunk title must not be empty")
            row.title = title
        if content is not None:
            if not content.strip():
                raise ValueError("chunk content must not be empty")
            row.content = content
        if organization is not None:
            row.organization = organization
        if date_range is not None:
            row.date_range = date_range
        if tech_stack is not None:
            row.tech_stack = list(tech_stack)
        if track_tags is not None:
            row.track_tags = [tag.value for tag in track_tags]
        if metrics_json is not None:
            row.metrics_json = [dict(metric) for metric in metrics_json]

        row.embedding = await self._embed(
            build_chunk_embedding_text(
                title=row.title,
                tech_stack=row.tech_stack,
                content=row.content,
                metrics_json=row.metrics_json,
            )
        )
        row.updated_at = _now()
        await self._session.flush()
        return _chunk_to_model(row)

    async def soft_delete_chunk(self, chunk_id: UUID) -> bool:
        row = await self._session.get(ExperienceChunk, chunk_id)
        if row is None:
            return False
        row.is_active = False
        row.updated_at = _now()
        await self._session.flush()
        return True

    async def search_relevant_chunks(
        self,
        query_text: str,
        resume_track: ResumeTrack | None = None,
        limit: int = 3,
    ) -> list[tuple[ExperienceChunkModel, float]]:
        if limit < 1:
            raise ValueError("limit must be at least 1")

        vector = await self._embed(query_text)
        similarity: ColumnElement[Any] = 1.0 - ExperienceChunk.embedding.op(
            "<=>", return_type=Float
        )(vector)
        score: ColumnElement[Any] = similarity.label("similarity")
        if resume_track is not None:
            track_boost = case(
                (
                    ExperienceChunk.track_tags.contains([resume_track.value]),
                    TRACK_MATCH_BOOST,
                ),
                else_=0.0,
            )
            score = func.least(1.0, similarity + track_boost).label("score")

        statement = (
            select(ExperienceChunk, score)
            .where(ExperienceChunk.is_active.is_(True))
            .order_by(
                score.desc(),
                ExperienceChunk.title.asc(),
                ExperienceChunk.id.asc(),
            )
            .limit(limit)
        )
        result = await self._session.execute(statement)
        return [(_chunk_to_model(row), float(value)) for row, value in result.all()]

    # --- Q&A memory ---------------------------------------------------------
    async def list_qa_memory(
        self,
        track_scope: TrackScope | None = None,
    ) -> list[QAMemoryModel]:
        statement = select(QAMemory)
        if track_scope is not None:
            statement = statement.where(
                QAMemory.track_scope.in_([TrackScope.ALL.value, track_scope.value])
            )
        statement = statement.order_by(
            QAMemory.usage_count.desc(),
            QAMemory.updated_at.desc(),
            QAMemory.id.asc(),
        )

        result = await self._session.execute(statement)
        return [_qa_to_model(row) for row in result.scalars().all()]

    async def upsert_qa_memory(self, memory: QAMemoryModel) -> QAMemoryModel:
        row = await self._session.get(QAMemory, memory.id)
        embedding = await self._embed(memory.canonical_question)
        now = _now()
        cited_ids = list(memory.cited_chunk_ids)

        if row is None:
            row = QAMemory(
                id=memory.id,
                canonical_question=memory.canonical_question,
                answer_text=memory.answer_text,
                question_category=memory.question_category,
                track_scope=memory.track_scope.value,
                cited_chunk_ids=cited_ids,
                usage_count=memory.usage_count,
                embedding=embedding,
                approved_by_user=memory.approved_by_user,
                created_at=now,
                updated_at=now,
            )
            self._session.add(row)
        else:
            row.canonical_question = memory.canonical_question
            row.answer_text = memory.answer_text
            row.question_category = memory.question_category
            row.track_scope = memory.track_scope.value
            row.cited_chunk_ids = cited_ids
            row.usage_count = memory.usage_count
            row.embedding = embedding
            row.approved_by_user = memory.approved_by_user
            row.updated_at = now

        await self._session.flush()
        return _qa_to_model(row)

    async def delete_qa_memory(self, qa_id: UUID) -> bool:
        row = await self._session.get(QAMemory, qa_id)
        if row is None:
            return False
        await self._session.delete(row)
        await self._session.flush()
        return True

    async def increment_qa_usage(self, qa_id: UUID) -> bool:
        row = await self._session.get(QAMemory, qa_id)
        if row is None:
            return False
        self._bump_usage(row)
        await self._session.flush()
        return True

    @staticmethod
    def _bump_usage(row: QAMemory) -> None:
        row.usage_count += 1
        row.updated_at = _now()

    async def find_cached_qa_match(
        self,
        question_text: str,
        resume_track: ResumeTrack,
        min_similarity: float = MIN_QA_CACHE_SIMILARITY,
    ) -> tuple[QAMemoryModel, float] | None:
        if min_similarity < MIN_QA_CACHE_SIMILARITY or min_similarity > 1.0:
            raise ValueError(f"min_similarity must be between {MIN_QA_CACHE_SIMILARITY} and 1.0")

        vector = await self._embed(question_text)
        similarity: ColumnElement[Any] = 1.0 - QAMemory.embedding.op("<=>", return_type=Float)(
            vector
        )
        score = similarity.label("similarity")
        statement = (
            select(QAMemory, score)
            .where(
                QAMemory.approved_by_user.is_(True),
                QAMemory.track_scope.in_([TrackScope.ALL.value, resume_track.value]),
                similarity >= min_similarity,
            )
            .order_by(
                score.desc(),
                QAMemory.usage_count.desc(),
                QAMemory.id.asc(),
            )
            .limit(1)
        )

        result = await self._session.execute(statement)
        record = result.first()
        if record is None:
            return None

        row, value = record
        self._bump_usage(row)
        await self._session.flush()
        return _qa_to_model(row), float(value)

    # --- Hybrid job search --------------------------------------------------
    async def hybrid_search_jobs(
        self,
        query_text: str,
        *,
        limit: int = 10,
        domain_tag: DomainTag | None = None,
    ) -> list[HybridJobMatch]:
        if limit < 1:
            raise ValueError("limit must be at least 1")

        vector = await self._embed(query_text)
        statement = build_hybrid_jobs_statement(
            query_text=query_text,
            embedding=vector,
            limit=limit,
            domain_tag=domain_tag,
        )
        result = await self._session.execute(statement)
        return [
            HybridJobMatch(
                job=_job_to_model(row),
                text_rank=float(text_rank),
                vector_similarity=float(vector_similarity),
                hybrid_score=float(hybrid_score),
            )
            for row, text_rank, vector_similarity, hybrid_score in result.all()
        ]
