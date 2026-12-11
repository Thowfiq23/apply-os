"""Live production wiring for the ApplyOS control plane.

Nothing in this module opens a socket at import time. :func:`build_production_container`
is an async context manager that creates the SQLAlchemy engine, the Windows-safe
LangGraph checkpointer, the Supabase Storage client, the browser ladder, and the
LangGraph runner only when the FastAPI lifespan starts. Every session-bound
repository is wrapped in a per-operation adapter because ``ApiContainer`` stores
are long-lived while SQLAlchemy sessions are not.

The wrappers also translate run outcomes into the typed SSE events the Next.js
control plane consumes. No secret, raw vault field, or trace payload is ever
placed in an event; only the documented schema fields are emitted.
"""

from __future__ import annotations

import asyncio
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Collection,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apply_os.agent.checkpointing import build_postgres_checkpointer
from apply_os.agent.graph import AgentRunResult, ApplicationAgent
from apply_os.agent.hitl import HitlReason, HitlResolution
from apply_os.agent.runtime import (
    AgentRuntime,
    JsonlTraceSink,
    QAMemoryMatch,
    ResumeArtifact,
    TraceSink,
)
from apply_os.agent.service import ApplicationRunNotFoundError, ApplicationRunService
from apply_os.api.deps import (
    AgentSession,
    ApiContainer,
    JobConversionRow,
    JobSortField,
    SchedulerManagerController,
)
from apply_os.api.errors import DuplicateJobError
from apply_os.api.sse import EventBus, SseEventName
from apply_os.browser.adapters import BrowserLadderRouter, BrowserSession
from apply_os.config import OtpMode
from apply_os.db.application_repo import (
    ApplicationRunRecord,
    PostgresApplicationLogStore,
    utc_day_start,
)
from apply_os.db.jobs_repo import PostgresJobQueueStore
from apply_os.db.models import ApplicationLog, JobCatalog
from apply_os.db.session import build_async_engine, build_session_factory
from apply_os.db.vault_repo import VaultRepository
from apply_os.discovery.jobspy_adapter import JobSpyFetcher
from apply_os.discovery.pipeline import (
    JobsIngestStore,
    PostgresJobsIngestStore,
    run_discovery_batch,
)
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    ExperienceCategory,
    ExperienceChunkModel,
    JobRecordModel,
    JobStatus,
    LlmProvider,
    ModelTier,
    QAMemoryModel,
    ResumeTrack,
    RunMode,
    TrackScope,
    UserVaultModel,
)
from apply_os.inbox.otp_listener import ImapOtpListener, OtpListenerError
from apply_os.llm.quota_ledger import (
    PostgresQuotaStore,
    QuotaBucketState,
    QuotaLedger,
    QuotaStore,
)
from apply_os.llm.router import LLMRouter
from apply_os.resume.compiler import TypstResumeCompiler
from apply_os.resume.selector import select_resume_plan
from apply_os.scheduler.rate_guard import (
    AtsRateLimitGuard,
    AtsRateLimitState,
    PostgresAtsRateLimitStore,
)
from apply_os.scheduler.worker import (
    ApplicationWorker,
    JobExecutionOutcome,
    SchedulerManager,
)
from apply_os.scoring.embeddings import EmbeddingProvider, FastEmbedProvider
from apply_os.storage import SupabaseArtifactStore

if TYPE_CHECKING:
    from langgraph.checkpoint.base import BaseCheckpointSaver
    from pydantic import JsonValue

    from apply_os.config import Settings
    from apply_os.discovery.models import DiscoveryRunSummary

__all__ = [
    "DirectoryTraceSink",
    "LedgerQuotaProbe",
    "PerRunAgentRunner",
    "PostgresDiscoveryService",
    "ProductionWiringError",
    "RepositoryQAMemoryCache",
    "ResumeTailoringService",
    "SessionScopedApplicationLogStore",
    "SessionScopedAtsRateLimitStore",
    "SessionScopedJobQueue",
    "SessionScopedJobStore",
    "SessionScopedJobsIngestStore",
    "SessionScopedQuotaStore",
    "SessionScopedVaultStore",
    "SseRunController",
    "SseTraceSink",
    "build_production_container",
]

logger = structlog.get_logger(__name__)

type SessionFactory = async_sessionmaker[AsyncSession]
type MetricValue = str | int | float | bool | None
type RunState = Mapping[str, Any]

_HITL_STATUSES = frozenset(
    {JobStatus.NEEDS_HITL, JobStatus.NEEDS_MANUAL_FINISH, JobStatus.PAUSED_QUOTA}
)
_DEFAULT_QUERIES: tuple[str, ...] = ("software engineer",)
_DEFAULT_JOBSPY_SITES: tuple[str, ...] = ("linkedin", "indeed", "google")
_WORKER_TICK_SECONDS = 60
_WORKER_MAX_ATTEMPTS = 3
_ALLOWED_JOBSPY_SITES = frozenset(_DEFAULT_JOBSPY_SITES) | {
    "glassdoor",
    "zip_recruiter",
    "bayt",
    "naukri",
}
_HITL_REASON_BY_ERROR: dict[ApplyErrorCode, HitlReason] = {
    ApplyErrorCode.CAPTCHA_HITL_REQUIRED: HitlReason.CAPTCHA,
    ApplyErrorCode.OTP_HITL_REQUIRED: HitlReason.OTP,
    ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED: HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED,
    ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED: HitlReason.LOW_CONFIDENCE_REVIEW,
    ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED: HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH,
}
_APP_OUTCOME_BY_STATUS: dict[JobStatus, str] = {
    JobStatus.APPLIED: "applied",
    JobStatus.DRY_RUN_PASSED: "dry_run_passed",
}


class ProductionWiringError(RuntimeError):
    """Typed fail-closed error raised when live wiring cannot build a run."""

    error_code: ApplyErrorCode = ApplyErrorCode.CRITIC_VALIDATION_FAILED


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _timestamp(value: datetime | None) -> float:
    return 0.0 if value is None else _as_utc(value).timestamp()


def _elapsed_ms(started_at: datetime, ended_at: datetime) -> int:
    return max(0, int((ended_at - started_at).total_seconds() * 1000))


def _json_safe(value: object) -> JsonValue:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return str(value)


# ---------------------------------------------------------------------------
# Jobs catalog: API CRM + queue worker over one session-scoped adapter
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _LatestRun:
    resume_track: ResumeTrack
    applied_at: datetime


def _job_to_model(row: JobCatalog) -> JobRecordModel:
    embedding = list(row.jd_embedding) if row.jd_embedding is not None else None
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
        jd_embedding=embedding,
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


def _job_column_values(job: JobRecordModel) -> dict[str, object]:
    return {
        "external_hash": job.external_hash,
        "source": job.source,
        "ats_provider": job.ats_provider.value,
        "company": job.company,
        "title": job.title,
        "domain_tag": job.domain_tag.value,
        "location": job.location,
        "is_remote": job.is_remote,
        "apply_url": job.apply_url,
        "jd_text": job.jd_text,
        "jd_embedding": job.jd_embedding or None,
        "posted_at": job.posted_at,
        "apply_deadline": job.apply_deadline,
        "is_starred": job.is_starred,
        "hard_filter_passed": job.hard_filter_passed,
        "hard_filter_reason": job.hard_filter_reason,
        "fit_score": job.fit_score,
        "estimated_tokens": job.estimated_tokens,
        "priority_score": job.priority_score,
        "status": job.status.value,
        "langgraph_thread_id": job.langgraph_thread_id,
        "last_error_code": (None if job.last_error_code is None else job.last_error_code.value),
        "last_error_detail": job.last_error_detail,
        "attempt_count": job.attempt_count,
        "updated_at": job.updated_at,
    }


class SessionScopedJobStore:
    """Open one session per CRM operation over the shared engine."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock

    async def get_job(self, job_id: UUID) -> JobRecordModel | None:
        async with self._session_factory() as session:
            return await PostgresJobQueueStore(session).get_job(job_id)

    async def create_job(self, job: JobRecordModel) -> JobRecordModel:
        async with self._session_factory() as session:
            row = JobCatalog(id=job.id, **_job_column_values(job))
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise DuplicateJobError("job with this external_hash already exists") from exc
            await session.refresh(row)
            return _job_to_model(row)

    async def update_job(self, job: JobRecordModel) -> JobRecordModel | None:
        async with self._session_factory() as session:
            row = await session.get(JobCatalog, job.id)
            if row is None:
                return None
            for column, value in _job_column_values(job).items():
                setattr(row, column, value)
            await session.commit()
            await session.refresh(row)
            return _job_to_model(row)

    async def list_jobs(
        self,
        *,
        company: str | None = None,
        domain_tag: DomainTag | None = None,
        resume_track: ResumeTrack | None = None,
        ats_provider: AtsProvider | None = None,
        statuses: Sequence[JobStatus] = (),
        min_fit_score: float | None = None,
        sort_by: JobSortField = JobSortField.PRIORITY_SCORE,
        limit: int = 50,
        offset: int = 0,
    ) -> list[JobRecordModel]:
        if limit < 0:
            raise ValueError("limit must be non-negative")
        if offset < 0:
            raise ValueError("offset must be non-negative")

        async with self._session_factory() as session:
            statement = select(JobCatalog)
            if company is not None and company.strip():
                statement = statement.where(JobCatalog.company.ilike(f"%{company.strip()}%"))
            if domain_tag is not None:
                statement = statement.where(JobCatalog.domain_tag == domain_tag.value)
            if ats_provider is not None:
                statement = statement.where(JobCatalog.ats_provider == ats_provider.value)
            if statuses:
                statement = statement.where(
                    JobCatalog.status.in_([status.value for status in statuses])
                )
            if min_fit_score is not None:
                statement = statement.where(JobCatalog.fit_score >= min_fit_score)

            result = await session.execute(statement)
            jobs = [_job_to_model(row) for row in result.scalars().all()]
            latest = (
                await self._latest_runs(session, [job.id for job in jobs])
                if resume_track is not None or sort_by is JobSortField.APPLIED_AT
                else {}
            )

        rows: list[tuple[JobRecordModel, _LatestRun | None]] = []
        for job in jobs:
            run = latest.get(job.id)
            if resume_track is not None and (run is None or run.resume_track is not resume_track):
                continue
            rows.append((job, run))

        rows.sort(key=lambda row: self._sort_key(row, sort_by))
        window = rows[offset : offset + limit]
        return [job for job, _run in window]

    @staticmethod
    async def _latest_runs(
        session: AsyncSession,
        job_ids: Sequence[UUID],
    ) -> dict[UUID, _LatestRun]:
        if not job_ids:
            return {}
        statement = (
            select(
                ApplicationLog.job_id,
                ApplicationLog.resume_track,
                ApplicationLog.applied_at,
            )
            .where(ApplicationLog.job_id.in_(list(job_ids)))
            .distinct(ApplicationLog.job_id)
            .order_by(
                ApplicationLog.job_id.asc(),
                ApplicationLog.applied_at.desc(),
                ApplicationLog.id.asc(),
            )
        )
        result = await session.execute(statement)
        latest: dict[UUID, _LatestRun] = {}
        for row in result.all():
            job_id = cast("UUID", row[0])
            latest[job_id] = _LatestRun(
                resume_track=ResumeTrack(str(row[1])),
                applied_at=cast("datetime", row[2]),
            )
        return latest

    @staticmethod
    def _sort_key(
        row: tuple[JobRecordModel, _LatestRun | None],
        sort_by: JobSortField,
    ) -> tuple[float, ...]:
        job, latest = row
        created = _timestamp(job.created_at)
        if sort_by is JobSortField.FIT_SCORE:
            return (-job.fit_score, -created)
        if sort_by is JobSortField.APPLY_DEADLINE:
            deadline_missing = 0.0 if job.apply_deadline is not None else 1.0
            return (deadline_missing, _timestamp(job.apply_deadline), -job.priority_score)
        if sort_by is JobSortField.APPLIED_AT:
            applied_missing = 0.0 if latest is not None else 1.0
            applied = 0.0 if latest is None else _timestamp(latest.applied_at)
            return (applied_missing, -applied, -created)
        return (-job.priority_score, created)

    async def conversion_rows(self) -> list[JobConversionRow]:
        async with self._session_factory() as session:
            result = await session.execute(select(JobCatalog))
            jobs = [_job_to_model(row) for row in result.scalars().all()]
            latest = await self._latest_runs(session, [job.id for job in jobs])
        return [
            JobConversionRow(
                job_id=job.id,
                domain_tag=job.domain_tag,
                ats_provider=job.ats_provider,
                resume_track=(None if job.id not in latest else latest[job.id].resume_track),
                status=job.status,
            )
            for job in jobs
        ]

    async def list_jobs_created_since(self, since: datetime) -> list[JobRecordModel]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(JobCatalog)
                .where(JobCatalog.created_at >= since)
                .order_by(JobCatalog.created_at.asc(), JobCatalog.id.asc())
                .limit(100)
            )
            return [_job_to_model(row) for row in result.scalars().all()]


class SessionScopedJobQueue:
    """Open one session per queue operation for the worker and run service."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def expire_stale_jobs(self, now: datetime) -> int:
        async with self._session_factory() as session:
            return await PostgresJobQueueStore(session).expire_stale_jobs(now)

    async def claim_next_job(
        self,
        now: datetime,
        blocked_providers: Collection[AtsProvider] = (),
        *,
        include_paused_quota: bool = False,
    ) -> JobRecordModel | None:
        async with self._session_factory() as session:
            return await PostgresJobQueueStore(session).claim_next_job(
                now,
                blocked_providers,
                include_paused_quota=include_paused_quota,
            )

    async def transition_job_status(
        self,
        job_id: UUID,
        status: JobStatus,
        *,
        error_code: ApplyErrorCode | None = None,
        langgraph_thread_id: str | None = None,
        resume_track_used: ResumeTrack | None = None,
        resume_variant_hash: str | None = None,
        now: datetime,
    ) -> JobRecordModel | None:
        async with self._session_factory() as session:
            return await PostgresJobQueueStore(session).transition_job_status(
                job_id,
                status,
                error_code=error_code,
                langgraph_thread_id=langgraph_thread_id,
                resume_track_used=resume_track_used,
                resume_variant_hash=resume_variant_hash,
                now=now,
            )

    async def get_job(self, job_id: UUID) -> JobRecordModel | None:
        async with self._session_factory() as session:
            return await PostgresJobQueueStore(session).get_job(job_id)

    async def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        ats_provider: AtsProvider | None = None,
        domain_tag: DomainTag | None = None,
        min_fit_score: float | None = None,
        is_starred: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[JobRecordModel]:
        async with self._session_factory() as session:
            return await PostgresJobQueueStore(session).list_jobs(
                status=status,
                ats_provider=ats_provider,
                domain_tag=domain_tag,
                min_fit_score=min_fit_score,
                is_starred=is_starred,
                limit=limit,
                offset=offset,
            )


# ---------------------------------------------------------------------------
# Vault, audit, quota, ATS pacing, and ingestion adapters
# ---------------------------------------------------------------------------


class SessionScopedVaultStore:
    """One session per vault/chunk/Q&A operation with explicit commits."""

    def __init__(self, session_factory: SessionFactory, embedder: EmbeddingProvider) -> None:
        self._session_factory = session_factory
        self._embedder = embedder

    async def get_vault(self) -> UserVaultModel | None:
        async with self._session_factory() as session:
            return await VaultRepository(session, self._embedder).get_vault()

    async def upsert_vault(self, vault: UserVaultModel) -> UserVaultModel:
        async with self._session_factory() as session:
            stored = await VaultRepository(session, self._embedder).upsert_vault(vault)
            await session.commit()
            return stored

    async def list_chunks(
        self,
        category: ExperienceCategory | None = None,
        track_tag: ResumeTrack | None = None,
        active_only: bool = True,
    ) -> list[ExperienceChunkModel]:
        async with self._session_factory() as session:
            return await VaultRepository(session, self._embedder).list_chunks(
                category,
                track_tag,
                active_only,
            )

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
        async with self._session_factory() as session:
            chunk = await VaultRepository(session, self._embedder).create_chunk(
                category=category,
                title=title,
                content=content,
                organization=organization,
                date_range=date_range,
                tech_stack=tech_stack,
                track_tags=track_tags,
                metrics_json=metrics_json,
            )
            await session.commit()
            return chunk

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
        async with self._session_factory() as session:
            chunk = await VaultRepository(session, self._embedder).update_chunk(
                chunk_id,
                category=category,
                title=title,
                content=content,
                organization=organization,
                date_range=date_range,
                tech_stack=tech_stack,
                track_tags=track_tags,
                metrics_json=metrics_json,
            )
            await session.commit()
            return chunk

    async def soft_delete_chunk(self, chunk_id: UUID) -> bool:
        async with self._session_factory() as session:
            deleted = await VaultRepository(session, self._embedder).soft_delete_chunk(chunk_id)
            await session.commit()
            return deleted

    async def list_qa_memory(
        self,
        track_scope: TrackScope | None = None,
    ) -> list[QAMemoryModel]:
        async with self._session_factory() as session:
            return await VaultRepository(session, self._embedder).list_qa_memory(track_scope)

    async def upsert_qa_memory(self, memory: QAMemoryModel) -> QAMemoryModel:
        async with self._session_factory() as session:
            stored = await VaultRepository(session, self._embedder).upsert_qa_memory(memory)
            await session.commit()
            return stored

    async def delete_qa_memory(self, qa_id: UUID) -> bool:
        async with self._session_factory() as session:
            deleted = await VaultRepository(session, self._embedder).delete_qa_memory(qa_id)
            await session.commit()
            return deleted

    async def find_cached_qa_match(
        self,
        question_text: str,
        resume_track: ResumeTrack,
        min_similarity: float,
    ) -> tuple[QAMemoryModel, float] | None:
        async with self._session_factory() as session:
            match = await VaultRepository(
                session,
                self._embedder,
            ).find_cached_qa_match(question_text, resume_track, min_similarity)
            if match is not None:
                await session.commit()
            return match


class SessionScopedApplicationLogStore:
    """Per-operation audit store; the repository commits each insert itself."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def record_run(self, record: ApplicationRunRecord) -> ApplicationRunRecord:
        async with self._session_factory() as session:
            return await PostgresApplicationLogStore(session).record_run(record)

    async def list_runs(
        self,
        job_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ApplicationRunRecord]:
        async with self._session_factory() as session:
            return await PostgresApplicationLogStore(session).list_runs(
                job_id,
                limit=limit,
                offset=offset,
            )

    async def count_applied_since(self, since: datetime) -> int:
        async with self._session_factory() as session:
            return await PostgresApplicationLogStore(session).count_applied_since(since)


class SessionScopedQuotaStore:
    """Per-operation quota store; writes commit so the ledger survives restarts."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def get(
        self,
        provider: LlmProvider,
        model_tier: ModelTier,
    ) -> QuotaBucketState | None:
        async with self._session_factory() as session:
            return await PostgresQuotaStore(session).get(provider, model_tier)

    async def upsert(self, bucket: QuotaBucketState) -> None:
        async with self._session_factory() as session:
            await PostgresQuotaStore(session).upsert(bucket)
            await session.commit()

    async def list_all(self) -> list[QuotaBucketState]:
        async with self._session_factory() as session:
            return await PostgresQuotaStore(session).list_all()


class SessionScopedAtsRateLimitStore:
    """Per-operation ATS cooldown store; ``upsert_state`` commits internally."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def get_state(self, ats_provider: AtsProvider) -> AtsRateLimitState | None:
        async with self._session_factory() as session:
            return await PostgresAtsRateLimitStore(session).get_state(ats_provider)

    async def upsert_state(self, state: AtsRateLimitState) -> AtsRateLimitState:
        async with self._session_factory() as session:
            return await PostgresAtsRateLimitStore(session).upsert_state(state)

    async def active_cooldowns(
        self,
        now: datetime,
    ) -> dict[AtsProvider, datetime]:
        async with self._session_factory() as session:
            return await PostgresAtsRateLimitStore(session).active_cooldowns(now)


class SessionScopedJobsIngestStore:
    """Per-operation discovery ingestion store."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def existing_hashes(self, external_hashes: Sequence[str]) -> set[str]:
        async with self._session_factory() as session:
            return await PostgresJobsIngestStore(session).existing_hashes(external_hashes)

    async def insert_jobs(self, jobs: Sequence[JobRecordModel]) -> int:
        async with self._session_factory() as session:
            return await PostgresJobsIngestStore(session).insert_jobs(jobs)


# ---------------------------------------------------------------------------
# Agent runtime adapters
# ---------------------------------------------------------------------------


class ResumeTailoringService:
    """Resolve the requested track, compile Typst, and persist the PDF."""

    def __init__(self, compiler: TypstResumeCompiler) -> None:
        self._compiler = compiler

    async def tailor(
        self,
        *,
        vault: UserVaultModel,
        track: ResumeTrack,
        chunks: Sequence[ExperienceChunkModel],
        output_dir: Path,
        jd_text: str,
    ) -> ResumeArtifact:
        plan = select_resume_plan(
            vault,
            chunks,
            DomainTag(track.value),
            jd_text=jd_text,
        )
        result = await self._compiler.compile_async(vault, plan, chunks)
        path = self._compiler.save_pdf(result, Path(output_dir))
        return ResumeArtifact(
            resume_track=result.resume_track,
            resume_variant_hash=result.resume_variant_hash,
            pdf_path=str(path),
            resume_text=result.rendered_typst_source,
            selected_chunk_ids=result.selected_chunk_ids,
        )


class RepositoryQAMemoryCache:
    """Approved Q&A cosine cache backed by ``VaultRepository``."""

    def __init__(self, vault_store: SessionScopedVaultStore) -> None:
        self._vault_store = vault_store

    async def lookup(
        self,
        *,
        question: str,
        track: ResumeTrack,
        min_similarity: float = 0.90,
    ) -> QAMemoryMatch | None:
        found = await self._vault_store.find_cached_qa_match(
            question,
            track,
            min_similarity,
        )
        if found is None:
            return None
        memory, similarity = found
        return QAMemoryMatch(
            canonical_question=memory.canonical_question,
            answer_text=memory.answer_text,
            similarity=max(0.0, min(1.0, similarity)),
            cited_chunk_ids=list(memory.cited_chunk_ids),
            track_scope=memory.track_scope.value,
        )


class LedgerQuotaProbe:
    """Cheap pre-LLM probe that asks the shared ledger about any provider."""

    def __init__(
        self,
        ledger: QuotaLedger,
        *,
        estimated_tokens: int = 1_500,
    ) -> None:
        self._ledger = ledger
        self._estimated_tokens = estimated_tokens

    async def can_spend(self, *, is_critical: bool = False) -> bool:
        for provider in LlmProvider:
            for model_tier in ModelTier:
                if await self._ledger.can_spend(
                    provider,
                    model_tier,
                    self._estimated_tokens,
                    is_critical=is_critical,
                ):
                    return True
        return False


class DirectoryTraceSink:
    """Append each run to ``{trace_dir}/{run_id}.jsonl`` without leaking paths."""

    def __init__(self, directory: Path) -> None:
        self._directory = Path(directory)
        self._sinks: dict[str, JsonlTraceSink] = {}

    async def write(self, record: Mapping[str, Any]) -> None:
        run_id = record.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            raise ValueError("trace records must carry a run_id")
        safe_id = "".join(
            character if character.isalnum() or character in {"-", "_"} else "_"
            for character in run_id
        )
        sink = self._sinks.get(safe_id)
        if sink is None:
            sink = JsonlTraceSink(self._directory / f"{safe_id}.jsonl")
            self._sinks[safe_id] = sink
        await sink.write(record)


class SseTraceSink:
    """Persist JSONL first, then publish the document-safe step event."""

    def __init__(
        self,
        sink: TraceSink,
        events: EventBus,
        *,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._sink = sink
        self._events = events
        self._clock = clock

    async def write(self, record: Mapping[str, Any]) -> None:
        await self._sink.write(record)
        run_id = record.get("run_id")
        job_id = record.get("job_id")
        if not isinstance(run_id, str) or not run_id:
            return
        if not isinstance(job_id, str) or not job_id:
            return
        node = record.get("node")
        track_raw = record.get("resume_track")
        try:
            resume_track = ResumeTrack(str(track_raw))
        except ValueError:
            resume_track = ResumeTrack.SWE_BACKEND
        timestamp = record.get("at")
        await self._events.emit(
            SseEventName.AGENT_STEP,
            {
                "run_id": run_id,
                "job_id": job_id,
                "node": node if isinstance(node, str) else "unknown",
                "browser_tier": str(
                    record.get("browser_tier", record.get("tier", "TIER_2_PATCHRIGHT"))
                ),
                "resume_track": resume_track.value,
                "message": f"{node if isinstance(node, str) else 'agent'} completed",
                "timestamp": (
                    timestamp
                    if isinstance(timestamp, str) and timestamp
                    else self._clock().isoformat()
                ),
            },
        )


class _AgentRunSource(Protocol):
    @property
    def last_state(self) -> RunState | None: ...

    @property
    def last_interrupt(self) -> dict[str, Any] | None: ...


class PerRunAgentRunner:
    """Open one browser per run while reusing the shared checkpoint saver.

    A paused run keeps its browser session alive so ``Command(resume=...)`` sees
    the already-filled form. If the process restarted and the cached session is
    gone, the runner re-opens the job URL and resumes from the checkpoint.
    """

    def __init__(
        self,
        *,
        runtime_factory: Callable[[BrowserSession], Awaitable[AgentRuntime]],
        browser_router: BrowserLadderRouter,
        job_loader: Callable[[UUID], Awaitable[JobRecordModel | None]],
        checkpointer: BaseCheckpointSaver[Any],
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._runtime_factory = runtime_factory
        self._browser_router = browser_router
        self._job_loader = job_loader
        self._checkpointer = checkpointer
        self._clock = clock
        self._lock = asyncio.Lock()
        self._browsers: dict[str, BrowserSession] = {}
        self._last_state: RunState | None = None
        self._last_interrupt: dict[str, Any] | None = None

    @property
    def last_state(self) -> RunState | None:
        return self._last_state

    @property
    def last_interrupt(self) -> dict[str, Any] | None:
        return self._last_interrupt

    async def start(self, state: dict[str, Any]) -> AgentRunResult:
        thread_id = str(state.get("thread_id", ""))
        provider = AtsProvider(str(state["ats_provider"]))
        url = str(state["apply_url"])
        async with self._lock:
            browser = await self._browser_router.open(provider, url)
            try:
                agent = await self._build_agent(browser)
                result = await agent.start(state)
            except BaseException:
                await browser.close()
                raise
            await self._record(result, thread_id, browser)
            return result

    async def resume(self, thread_id: str, value: Any) -> AgentRunResult:
        async with self._lock:
            browser = self._browsers.pop(thread_id, None)
            if browser is None:
                job = await self._job_loader(self._job_id_from_thread(thread_id))
                if job is None:
                    raise ApplicationRunNotFoundError(f"job for thread {thread_id} does not exist")
                browser = await self._browser_router.open(
                    job.ats_provider,
                    job.apply_url,
                )
            try:
                agent = await self._build_agent(browser)
                result = await agent.resume(thread_id, value)
            except BaseException:
                await browser.close()
                raise
            await self._record(result, thread_id, browser)
            return result

    async def _build_agent(self, browser: BrowserSession) -> ApplicationAgent:
        runtime = await self._runtime_factory(browser)
        return ApplicationAgent(runtime, checkpointer=self._checkpointer)

    async def _record(
        self,
        result: AgentRunResult,
        thread_id: str,
        browser: BrowserSession,
    ) -> None:
        self._last_state = cast("RunState", result.state)
        self._last_interrupt = result.interrupt
        if result.interrupt is None:
            self._browsers.pop(thread_id, None)
            await browser.close()
        else:
            self._browsers[thread_id] = browser

    @staticmethod
    def _job_id_from_thread(thread_id: str) -> UUID:
        raw = thread_id.split("_", 1)[0]
        try:
            return UUID(raw)
        except ValueError as exc:
            raise ApplicationRunNotFoundError(
                f"thread {thread_id} does not carry a job id"
            ) from exc

    async def aclose(self) -> None:
        async with self._lock:
            browsers = list(self._browsers.values())
            self._browsers.clear()
        for browser in browsers:
            await browser.close()


class SseRunController:
    """Serialize graph runs and translate outcomes into typed SSE events."""

    def __init__(
        self,
        *,
        service: ApplicationRunService,
        events: EventBus,
        quota_store: QuotaStore,
        ceiling_ratio: float,
        run_source: _AgentRunSource,
        job_loader: Callable[[UUID], Awaitable[JobRecordModel | None]],
        clock: Callable[[], datetime] = _utc_now,
        quota_ledger: QuotaLedger | None = None,
        on_quota_pause: Callable[[datetime], None] | None = None,
    ) -> None:
        self._service = service
        self._events = events
        self._quota_store = quota_store
        self._ceiling_ratio = ceiling_ratio
        self._run_source = run_source
        self._job_loader = job_loader
        self._clock = clock
        self._quota_ledger = quota_ledger
        self._on_quota_pause = on_quota_pause
        self._lock = asyncio.Lock()

    async def execute_job(
        self,
        job: JobRecordModel,
        *,
        run_mode: RunMode = RunMode.DRY_RUN,
    ) -> JobExecutionOutcome:
        async with self._lock:
            started_at = self._clock()
            outcome = await self._service.execute_job(job, run_mode=run_mode)
            await self._emit(job, outcome, started_at)
            return outcome

    async def resume_job(
        self,
        job_id: UUID,
        resolution: HitlResolution | Mapping[str, Any],
    ) -> JobExecutionOutcome:
        async with self._lock:
            job = await self._job_loader(job_id)
            if job is None:
                raise ApplicationRunNotFoundError(f"job {job_id} does not exist")
            started_at = self._clock()
            outcome = await self._service.resume_job(job_id, resolution)
            await self._emit(job, outcome, started_at)
            return outcome

    async def _emit(
        self,
        job: JobRecordModel,
        outcome: JobExecutionOutcome,
        started_at: datetime,
    ) -> None:
        state = self._run_source.last_state or {}
        run_id = state.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            return
        ended_at = self._clock()
        duration_ms = _elapsed_ms(started_at, ended_at)

        if outcome.status in _HITL_STATUSES:
            reason = (
                HitlReason.CO_PILOT_SUBMIT_APPROVAL
                if outcome.error_code is None
                else _HITL_REASON_BY_ERROR.get(
                    outcome.error_code,
                    HitlReason.CO_PILOT_SUBMIT_APPROVAL,
                )
            )
            await self._events.emit(
                SseEventName.AGENT_HITL_REQUIRED,
                {
                    "run_id": run_id,
                    "job_id": str(job.id),
                    "company": job.company,
                    "reason": reason.value,
                    "payload": _json_safe(
                        self._run_source.last_interrupt
                        or (
                            {
                                "reason": reason.value,
                                "run_id": run_id,
                                "job_id": str(job.id),
                                "detail": (
                                    "quota ceiling reached; the job will resume automatically "
                                    "after the provider reset"
                                ),
                                "auto_resume": True,
                            }
                            if outcome.status is JobStatus.PAUSED_QUOTA
                            else {}
                        )
                    ),
                },
            )
        else:
            await self._emit_field_fills(run_id, state)
            resume_track = self._resume_track(state, outcome)
            await self._events.emit(
                SseEventName.JOB_COMPLETED,
                {
                    "run_id": run_id,
                    "job_id": str(job.id),
                    "status": outcome.status.value,
                    "resume_track": resume_track.value,
                    "outcome": _APP_OUTCOME_BY_STATUS.get(outcome.status, "failed"),
                    "total_tokens_used": int(state.get("total_tokens_used", 0)),
                    "duration_ms": duration_ms,
                },
            )
        if outcome.status is JobStatus.PAUSED_QUOTA:
            await self._schedule_quota_wakeup()
        await self._emit_quota()

    async def _schedule_quota_wakeup(self) -> None:
        if self._on_quota_pause is None:
            return
        reset_at: datetime | None = None
        if self._quota_ledger is not None:
            reset_at = await self._quota_ledger.earliest_reset_at(self._clock())
        if reset_at is None:
            try:
                buckets = await self._quota_store.list_all()
            except Exception as exc:
                logger.warning(
                    "quota_wakeup_lookup_failed",
                    error_type=type(exc).__name__,
                    error_code=ApplyErrorCode.NETWORK_TIMEOUT.value,
                )
                return
            reset_at = min((bucket.resets_at for bucket in buckets), default=None)
        if reset_at is not None:
            self._on_quota_pause(reset_at)

    async def _emit_field_fills(self, run_id: str, state: RunState) -> None:
        entries = state.get("qa_transcript", [])
        if not isinstance(entries, list):
            return
        job_id = state.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            return
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            label = entry.get("field_label")
            tier = entry.get("tier_used")
            confidence = entry.get("confidence")
            if (
                not isinstance(label, str)
                or not label
                or not isinstance(tier, int)
                or not 0 <= tier <= 2
                or not isinstance(confidence, int | float)
            ):
                continue
            await self._events.emit(
                SseEventName.AGENT_FIELD_FILLED,
                {
                    "run_id": run_id,
                    "job_id": job_id,
                    "field_label": label,
                    "tier_used": tier,
                    "confidence": max(0.0, min(1.0, float(confidence))),
                    "cache_hit": bool(entry.get("cache_hit", False)),
                },
            )

    async def _emit_quota(self) -> None:
        try:
            buckets = await self._quota_store.list_all()
        except Exception as exc:
            logger.warning(
                "quota_event_emit_failed",
                error_type=type(exc).__name__,
                error_code=ApplyErrorCode.NETWORK_TIMEOUT.value,
            )
            return
        for bucket in buckets:
            used_ratio = min(1.0, max(0.0, bucket.usage_ratio()))
            await self._events.emit(
                SseEventName.QUOTA_UPDATED,
                {
                    "provider": bucket.provider.value,
                    "model_tier": bucket.model_tier.value,
                    "used_ratio": used_ratio,
                    "reserve_mode_active": used_ratio >= self._ceiling_ratio,
                    "resets_at": bucket.resets_at.isoformat(),
                },
            )

    @staticmethod
    def _resume_track(
        state: RunState,
        outcome: JobExecutionOutcome,
    ) -> ResumeTrack:
        raw = state.get("resume_track")
        if isinstance(raw, str):
            try:
                return ResumeTrack(raw)
            except ValueError:
                pass
        if outcome.resume_track_used is not None:
            return outcome.resume_track_used
        return ResumeTrack.SWE_BACKEND


class PostgresDiscoveryService:
    """Run JobSpy discovery and emit one ``job.discovered`` event per new row."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory,
        job_store: SessionScopedJobStore,
        vault_store: SessionScopedVaultStore,
        embedder: EmbeddingProvider,
        events: EventBus,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._ingest_store: JobsIngestStore = SessionScopedJobsIngestStore(session_factory)
        self._job_store = job_store
        self._vault_store = vault_store
        self._embedder = embedder
        self._events = events
        self._clock = clock

    async def run(
        self,
        *,
        sources: Sequence[str] | None = None,
        queries: Sequence[str] | None = None,
    ) -> DiscoveryRunSummary:
        vault = await self._vault_store.get_vault()
        if vault is None:
            raise ProductionWiringError("user_vault must be seeded before discovery")
        chunks = await self._vault_store.list_chunks(active_only=True)
        resolved_queries = (
            tuple(query.strip() for query in (queries or _DEFAULT_QUERIES) if query.strip())
            or _DEFAULT_QUERIES
        )
        sites = (
            tuple(
                source
                for source in (sources or _DEFAULT_JOBSPY_SITES)
                if source in _ALLOWED_JOBSPY_SITES
            )
            or _DEFAULT_JOBSPY_SITES
        )
        location = ", ".join(part for part in (vault.location_city, vault.location_country) if part)
        fetchers = [
            JobSpyFetcher(
                search_term=query,
                location=location or None,
                sites=sites,
                results_wanted=25,
                hours_old=72,
            )
            for query in resolved_queries
        ]
        started_at = self._clock()
        summary = await run_discovery_batch(
            fetchers,
            vault,
            chunks,
            self._embedder,
            self._ingest_store,
            started_at,
        )
        for job in await self._job_store.list_jobs_created_since(started_at):
            await self._events.emit(
                SseEventName.JOB_DISCOVERED,
                {
                    "job_id": str(job.id),
                    "company": job.company,
                    "title": job.title,
                    "domain_tag": job.domain_tag.value,
                    "ats_provider": job.ats_provider.value,
                    "fit_score": job.fit_score,
                    "hard_filter_passed": job.hard_filter_passed,
                },
            )
        return summary


# ---------------------------------------------------------------------------
# Container factory
# ---------------------------------------------------------------------------


@asynccontextmanager
async def build_production_container(settings: Settings) -> AsyncIterator[ApiContainer]:
    """Open all live resources, yield the container, then release everything.

    The context manager is entered by the FastAPI lifespan, never at import
    time. Every long-lived adapter delegates to a per-operation SQLAlchemy
    session, so request handlers never share a stale session or transaction.
    """
    clock = _utc_now
    engine = build_async_engine(settings)
    llm_router: LLMRouter | None = None
    try:
        session_factory = build_session_factory(engine)
        events = EventBus()
        embedder = FastEmbedProvider(settings)
        quota_store = SessionScopedQuotaStore(session_factory)
        quota_ledger = QuotaLedger(quota_store, settings, clock=clock)
        provider_router = LLMRouter(settings, quota_ledger, clock=clock)
        llm_router = provider_router
        artifacts = SupabaseArtifactStore.from_settings(settings)
        compiler = TypstResumeCompiler()
        resume_service = ResumeTailoringService(compiler)
        vault_store = SessionScopedVaultStore(session_factory, embedder)
        application_logs = SessionScopedApplicationLogStore(session_factory)
        job_store = SessionScopedJobStore(session_factory, clock=clock)
        job_queue = SessionScopedJobQueue(session_factory)
        qa_cache = RepositoryQAMemoryCache(vault_store)
        quota_probe = LedgerQuotaProbe(quota_ledger)
        trace_sink = SseTraceSink(
            DirectoryTraceSink(Path(settings.trace_dir)),
            events,
            clock=clock,
        )
        artifact_dir = Path(settings.resume_output_dir)
        screenshot_dir = Path(settings.screenshot_dir)

        otp_provider: ImapOtpListener | None = None
        if settings.otp_mode is OtpMode.LOCAL_IMAP:
            try:
                otp_provider = ImapOtpListener.from_settings(settings, clock=clock)
            except OtpListenerError as exc:
                logger.warning(
                    "otp_listener_unavailable",
                    error_code=exc.error_code.value,
                )

        async def runtime_factory(browser: BrowserSession) -> AgentRuntime:
            vault = await vault_store.get_vault()
            if vault is None:
                raise ProductionWiringError(
                    "user_vault must be seeded before running an application"
                )
            chunks = await vault_store.list_chunks(active_only=True)
            return AgentRuntime(
                vault=vault,
                chunks=chunks,
                resume_service=resume_service,
                qa_cache=qa_cache,
                llm=provider_router,
                quota_probe=quota_probe,
                browser=browser,
                trace_sink=trace_sink,
                artifact_dir=artifact_dir,
                screenshot_dir=screenshot_dir,
                otp_provider=otp_provider,
                clock=clock,
            )

        async with build_postgres_checkpointer(settings) as checkpointer:
            runner = PerRunAgentRunner(
                runtime_factory=runtime_factory,
                browser_router=BrowserLadderRouter(),
                job_loader=job_store.get_job,
                checkpointer=checkpointer,
                clock=clock,
            )
            service = ApplicationRunService(
                runner=runner,
                job_store=job_queue,
                artifact_store=artifacts,
                application_logs=application_logs,
                clock=clock,
            )
            agent_session = AgentSession(run_mode=settings.default_run_mode)
            manager = SchedulerManager()
            run_controller = SseRunController(
                service=service,
                events=events,
                quota_store=quota_store,
                ceiling_ratio=settings.quota_normal_ceiling_ratio,
                run_source=runner,
                job_loader=job_store.get_job,
                clock=clock,
                quota_ledger=quota_ledger,
                on_quota_pause=manager.schedule_quota_wakeup,
            )

            rate_guard = AtsRateLimitGuard(
                SessionScopedAtsRateLimitStore(session_factory),
                min_cooldown_seconds=settings.ats_min_cooldown_seconds,
                max_cooldown_seconds=settings.ats_max_cooldown_seconds,
            )

            async def execute_claimed_job(job: JobRecordModel) -> JobExecutionOutcome:
                return await run_controller.execute_job(
                    job,
                    run_mode=agent_session.run_mode,
                )

            async def admission(now: datetime) -> bool:
                if agent_session.run_mode is not RunMode.AUTO_SUBMIT:
                    return True
                used = await application_logs.count_applied_since(utc_day_start(now))
                return used < settings.max_daily_applications

            worker = ApplicationWorker(
                job_queue,
                rate_guard,
                execute_claimed_job,
                max_attempts=_WORKER_MAX_ATTEMPTS,
                clock=clock,
                admission=admission,
                paused_quota_available=quota_probe.can_spend,
            )

            async def on_quota_reset() -> None:
                await worker.run_once()

            manager.configure_jobs(
                worker,
                tick_interval_seconds=_WORKER_TICK_SECONDS,
                on_quota_reset=on_quota_reset,
            )

            discovery = PostgresDiscoveryService(
                session_factory=session_factory,
                job_store=job_store,
                vault_store=vault_store,
                embedder=embedder,
                events=events,
                clock=clock,
            )
            container = ApiContainer(
                vault=vault_store,
                jobs=job_store,
                applications=application_logs,
                quota_store=quota_store,
                quota_ledger=quota_ledger,
                artifacts=artifacts,
                resume_compiler=compiler,
                run_service=run_controller,
                discovery=discovery,
                scheduler=SchedulerManagerController(manager),
                events=events,
                agent=agent_session,
                clock=clock,
                daily_submits_cap=settings.max_daily_applications,
            )
            try:
                yield container
            finally:
                if manager.running:
                    manager.shutdown(wait=False)
                await runner.aclose()
    finally:
        if llm_router is not None:
            await llm_router.aclose()
        await engine.dispose()
