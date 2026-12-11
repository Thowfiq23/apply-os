"""Deterministic in-memory adapters for the local control plane.

The API is always built around injected stores. These implementations keep the
default app factory and the entire unit-test suite free of database, network, and
scheduler side effects while preserving the repository contracts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from apply_os.db.application_repo import InMemoryApplicationLogStore
from apply_os.db.vault_repo import VaultNotFoundError
from apply_os.discovery.models import DiscoveryRunSummary
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    ExperienceCategory,
    ExperienceChunkModel,
    JobRecordModel,
    JobStatus,
    QAMemoryModel,
    ResumeTrack,
    RunMode,
    TrackScope,
    UserVaultModel,
)
from apply_os.domain.priority import is_critical_lane
from apply_os.llm.quota_ledger import InMemoryQuotaStore, QuotaLedger
from apply_os.resume.compiler import TypstResumeCompiler
from apply_os.scheduler.worker import JobExecutionOutcome, SchedulerManager
from apply_os.storage import InMemoryArtifactStore

from .deps import (
    AgentExecutionUnavailableError,
    AgentSession,
    ApiContainer,
    JobConversionRow,
    JobSortField,
    SchedulerManagerController,
)
from .errors import DuplicateJobError
from .sse import EventBus

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence

    from apply_os.agent.hitl import HitlResolution
    from apply_os.config import Settings
    from apply_os.db.application_repo import ApplicationLogStore, ApplicationRunRecord

__all__ = [
    "InMemoryDiscoveryTrigger",
    "InMemoryJobApiStore",
    "InMemoryVaultStore",
    "UnavailableRunController",
    "build_in_memory_container",
]

_EMBEDDING_DIMENSIONS = 384
_EXPIRABLE_STATUSES = frozenset({JobStatus.QUEUED.value, JobStatus.DISCOVERED.value})
type MetricValue = str | int | float | bool | None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _timestamp(value: datetime | None) -> float:
    return 0.0 if value is None else _as_utc(value).timestamp()


def _empty_embedding() -> list[float]:
    return [0.0] * _EMBEDDING_DIMENSIONS


class InMemoryVaultStore:
    """Offline vault/chunk/Q&A store mirroring repository ordering semantics."""

    def __init__(
        self,
        *,
        vault: UserVaultModel | None = None,
        chunks: Sequence[ExperienceChunkModel] = (),
        qa_memories: Sequence[QAMemoryModel] = (),
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._clock = clock if clock is not None else (lambda: datetime.now(UTC))
        self._vault = None if vault is None else vault.model_copy(deep=True)
        self._chunks: dict[UUID, ExperienceChunkModel] = {
            chunk.id: chunk.model_copy(deep=True) for chunk in chunks
        }
        self._qa_memory: dict[UUID, QAMemoryModel] = {
            memory.id: memory.model_copy(deep=True) for memory in qa_memories
        }

    async def get_vault(self) -> UserVaultModel | None:
        return None if self._vault is None else self._vault.model_copy(deep=True)

    async def upsert_vault(self, vault: UserVaultModel) -> UserVaultModel:
        now = self._clock()
        if self._vault is None:
            stored = vault.model_copy(update={"updated_at": now}, deep=True)
        else:
            stored = vault.model_copy(update={"id": self._vault.id, "updated_at": now}, deep=True)
        self._vault = stored
        return stored.model_copy(deep=True)

    async def list_chunks(
        self,
        category: ExperienceCategory | None = None,
        track_tag: ResumeTrack | None = None,
        active_only: bool = True,
    ) -> list[ExperienceChunkModel]:
        matching = [
            chunk
            for chunk in self._chunks.values()
            if (not active_only or chunk.is_active)
            and (category is None or chunk.category is category)
            and (track_tag is None or track_tag in chunk.track_tags)
        ]
        matching.sort(
            key=lambda chunk: (
                -_timestamp(chunk.created_at),
                chunk.title.casefold(),
                str(chunk.id),
            )
        )
        return [chunk.model_copy(deep=True) for chunk in matching]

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
        now = self._clock()
        chunk = ExperienceChunkModel(
            id=uuid4(),
            category=category,
            title=title,
            organization=organization,
            date_range=date_range,
            tech_stack=list(tech_stack or ()),
            track_tags=list(track_tags or ()),
            content=content,
            metrics_json=[dict(metric) for metric in metrics_json or ()],
            embedding=_empty_embedding(),
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        self._chunks[chunk.id] = chunk.model_copy(deep=True)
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
        chunk = self._chunks.get(chunk_id)
        if chunk is None:
            raise VaultNotFoundError(f"experience chunk {chunk_id} does not exist")
        updates: dict[str, object] = {}
        if category is not None:
            updates["category"] = category
        if title is not None:
            if not title.strip():
                raise ValueError("chunk title must not be empty")
            updates["title"] = title
        if content is not None:
            if not content.strip():
                raise ValueError("chunk content must not be empty")
            updates["content"] = content
        if organization is not None:
            updates["organization"] = organization
        if date_range is not None:
            updates["date_range"] = date_range
        if tech_stack is not None:
            updates["tech_stack"] = list(tech_stack)
        if track_tags is not None:
            updates["track_tags"] = list(track_tags)
        if metrics_json is not None:
            updates["metrics_json"] = [dict(metric) for metric in metrics_json]
        updates["embedding"] = _empty_embedding()
        updates["updated_at"] = self._clock()
        updated = chunk.model_copy(update=updates)
        self._chunks[chunk_id] = updated.model_copy(deep=True)
        return updated

    async def soft_delete_chunk(self, chunk_id: UUID) -> bool:
        chunk = self._chunks.get(chunk_id)
        if chunk is None:
            return False
        self._chunks[chunk_id] = chunk.model_copy(
            update={"is_active": False, "updated_at": self._clock()}
        )
        return True

    async def list_qa_memory(
        self,
        track_scope: TrackScope | None = None,
    ) -> list[QAMemoryModel]:
        matching = [
            memory
            for memory in self._qa_memory.values()
            if track_scope is None
            or memory.track_scope is TrackScope.ALL
            or memory.track_scope is track_scope
        ]
        matching.sort(
            key=lambda memory: (
                -memory.usage_count,
                -_timestamp(memory.updated_at),
                str(memory.id),
            )
        )
        return [memory.model_copy(deep=True) for memory in matching]

    async def upsert_qa_memory(self, memory: QAMemoryModel) -> QAMemoryModel:
        now = self._clock()
        existing = self._qa_memory.get(memory.id)
        created_at = now if existing is None else existing.created_at
        stored = memory.model_copy(
            update={
                "created_at": created_at,
                "updated_at": now,
                "embedding": _empty_embedding(),
            },
            deep=True,
        )
        self._qa_memory[stored.id] = stored
        return stored.model_copy(deep=True)

    async def delete_qa_memory(self, qa_id: UUID) -> bool:
        return self._qa_memory.pop(qa_id, None) is not None


class InMemoryJobApiStore:
    """Job CRM and queue adapter with rich filtering and deterministic sorting."""

    def __init__(
        self,
        *,
        logs: ApplicationLogStore,
        jobs: Sequence[JobRecordModel] = (),
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._logs = logs
        self._clock = clock if clock is not None else (lambda: datetime.now(UTC))
        self._jobs: dict[UUID, JobRecordModel] = {job.id: job.model_copy(deep=True) for job in jobs}

    async def get_job(self, job_id: UUID) -> JobRecordModel | None:
        job = self._jobs.get(job_id)
        return None if job is None else job.model_copy(deep=True)

    async def create_job(self, job: JobRecordModel) -> JobRecordModel:
        now = self._clock()
        created = job.model_copy(
            update={
                "created_at": job.created_at if job.created_at is not None else now,
                "updated_at": now,
            },
            deep=True,
        )
        if any(existing.external_hash == created.external_hash for existing in self._jobs.values()):
            raise DuplicateJobError("job with this external_hash already exists")
        self._jobs[created.id] = created
        return created.model_copy(deep=True)

    async def update_job(self, job: JobRecordModel) -> JobRecordModel | None:
        if job.id not in self._jobs:
            return None
        updated = job.model_copy(update={"updated_at": self._clock()}, deep=True)
        self._jobs[job.id] = updated
        return updated.model_copy(deep=True)

    async def _latest_run(self, job_id: UUID) -> ApplicationRunRecord | None:
        runs = await self._logs.list_runs(job_id, limit=1)
        return runs[0] if runs else None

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

        company_token = None if company is None else company.strip().casefold()
        status_set = set(statuses)
        rows: list[tuple[JobRecordModel, ApplicationRunRecord | None]] = []
        for job in self._jobs.values():
            if company_token and company_token not in job.company.casefold():
                continue
            if domain_tag is not None and job.domain_tag is not domain_tag:
                continue
            if ats_provider is not None and job.ats_provider is not ats_provider:
                continue
            if status_set and job.status not in status_set:
                continue
            if min_fit_score is not None and job.fit_score < min_fit_score:
                continue
            latest = (
                await self._latest_run(job.id)
                if resume_track is not None or sort_by is JobSortField.APPLIED_AT
                else None
            )
            if resume_track is not None and (
                latest is None or ResumeTrack(latest.resume_track) is not resume_track
            ):
                continue
            rows.append((job, latest))

        rows.sort(key=lambda row: self._sort_key(row, sort_by))
        window = rows[offset : offset + limit]
        return [job.model_copy(deep=True) for job, _ in window]

    @staticmethod
    def _sort_key(
        row: tuple[JobRecordModel, ApplicationRunRecord | None],
        sort_by: JobSortField,
    ) -> tuple[float, ...]:
        job, latest = row
        created = _timestamp(job.created_at)
        if sort_by is JobSortField.FIT_SCORE:
            return (-job.fit_score, -created)
        if sort_by is JobSortField.APPLY_DEADLINE:
            deadline_missing = 0.0 if job.apply_deadline is not None else 1.0
            deadline = _timestamp(job.apply_deadline)
            return (deadline_missing, deadline, -job.priority_score)
        if sort_by is JobSortField.APPLIED_AT:
            applied_missing = 0.0 if latest is not None else 1.0
            applied = 0.0 if latest is None else _timestamp(latest.applied_at)
            return (applied_missing, -applied, -created)
        return (-job.priority_score, created)

    async def conversion_rows(self) -> list[JobConversionRow]:
        rows: list[JobConversionRow] = []
        for job in self._jobs.values():
            latest = await self._latest_run(job.id)
            rows.append(
                JobConversionRow(
                    job_id=job.id,
                    domain_tag=job.domain_tag,
                    ats_provider=job.ats_provider,
                    resume_track=(None if latest is None else ResumeTrack(latest.resume_track)),
                    status=job.status,
                )
            )
        return rows

    async def expire_stale_jobs(self, now: datetime) -> int:
        expired = 0
        for job in self._jobs.values():
            if job.status.value not in _EXPIRABLE_STATUSES:
                continue
            if job.apply_deadline is None or _as_utc(job.apply_deadline) > _as_utc(now):
                continue
            self._jobs[job.id] = job.model_copy(
                update={"status": JobStatus.EXPIRED, "updated_at": now}
            )
            expired += 1
        return expired

    async def claim_next_job(
        self,
        now: datetime,
        blocked_providers: Collection[AtsProvider] = (),
    ) -> JobRecordModel | None:
        blocked = set(blocked_providers)
        eligible = [
            job
            for job in self._jobs.values()
            if job.status is JobStatus.QUEUED
            and job.hard_filter_passed
            and job.ats_provider not in blocked
            and (job.apply_deadline is None or _as_utc(job.apply_deadline) > _as_utc(now))
        ]
        if not eligible:
            return None
        claimed = min(eligible, key=lambda job: self._claim_sort_key(job, now))
        claimed_update = claimed.model_copy(
            update={
                "status": JobStatus.RUNNING,
                "attempt_count": claimed.attempt_count + 1,
                "updated_at": now,
            }
        )
        self._jobs[claimed.id] = claimed_update
        return claimed_update.model_copy(deep=True)

    @staticmethod
    def _claim_sort_key(job: JobRecordModel, now: datetime) -> tuple[int, float, float]:
        return (
            0 if is_critical_lane(job, now) else 1,
            -job.priority_score,
            _timestamp(job.created_at),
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
        del resume_track_used, resume_variant_hash
        job = self._jobs.get(job_id)
        if job is None:
            return None
        updates: dict[str, object] = {"status": status, "updated_at": now}
        if error_code is not None:
            updates["last_error_code"] = error_code
        if langgraph_thread_id is not None:
            updates["langgraph_thread_id"] = langgraph_thread_id
        updated = job.model_copy(update=updates)
        self._jobs[job_id] = updated
        return updated.model_copy(deep=True)


@dataclass(slots=True)
class InMemoryDiscoveryTrigger:
    """No-network discovery trigger returning a deterministic summary."""

    summary: DiscoveryRunSummary = field(
        default_factory=lambda: DiscoveryRunSummary(
            fetched_count=0,
            deduped_count=0,
            hard_rejected_count=0,
            queued_count=0,
            discovered_below_threshold_count=0,
            errors=[],
        )
    )
    calls: list[tuple[tuple[str, ...] | None, tuple[str, ...] | None]] = field(default_factory=list)

    async def run(
        self,
        *,
        sources: Sequence[str] | None = None,
        queries: Sequence[str] | None = None,
    ) -> DiscoveryRunSummary:
        self.calls.append(
            (
                None if sources is None else tuple(sources),
                None if queries is None else tuple(queries),
            )
        )
        return self.summary


class UnavailableRunController:
    """Fail closed until a real LangGraph runtime is wired by the runtime layer."""

    async def execute_job(
        self,
        job: JobRecordModel,
        *,
        run_mode: RunMode = RunMode.DRY_RUN,
    ) -> JobExecutionOutcome:
        del job, run_mode
        raise AgentExecutionUnavailableError()

    async def resume_job(
        self,
        job_id: UUID,
        resolution: HitlResolution | Mapping[str, object],
    ) -> JobExecutionOutcome:
        del job_id, resolution
        raise AgentExecutionUnavailableError()


def build_in_memory_container(
    settings: Settings,
    *,
    clock: Callable[[], datetime] | None = None,
) -> ApiContainer:
    """Build a fully offline container used by local dev and app-factory defaults."""
    resolved_clock = clock if clock is not None else (lambda: datetime.now(UTC))
    application_logs = InMemoryApplicationLogStore()
    jobs = InMemoryJobApiStore(logs=application_logs, clock=resolved_clock)
    quota_store = InMemoryQuotaStore()
    return ApiContainer(
        vault=InMemoryVaultStore(clock=resolved_clock),
        jobs=jobs,
        applications=application_logs,
        quota_store=quota_store,
        quota_ledger=QuotaLedger(quota_store, settings, clock=resolved_clock),
        artifacts=InMemoryArtifactStore(),
        resume_compiler=TypstResumeCompiler(),
        run_service=UnavailableRunController(),
        discovery=InMemoryDiscoveryTrigger(),
        scheduler=SchedulerManagerController(SchedulerManager()),
        events=EventBus(),
        agent=AgentSession(run_mode=settings.default_run_mode),
        clock=resolved_clock,
        daily_submits_cap=settings.max_daily_applications,
    )
