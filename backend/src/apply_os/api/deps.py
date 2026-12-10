"""Typed dependency container and FastAPI dependencies for the control plane.

Stores are injected rather than imported as globals so every route can run
entirely offline against in-memory doubles. The container never opens a database
connection or starts a scheduler by itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, Protocol, cast

from fastapi import Depends, Request

from apply_os.config import Settings
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    JobRecordModel,
    JobStatus,
    ResumeTrack,
    RunMode,
    StrictModel,
    UUIDValue,
)
from apply_os.storage import ArtifactStore

from .errors import ApiError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from datetime import datetime
    from uuid import UUID

    from apply_os.agent.hitl import HitlResolution
    from apply_os.db.application_repo import ApplicationLogStore
    from apply_os.discovery.models import DiscoveryRunSummary
    from apply_os.domain.models import (
        ExperienceCategory,
        ExperienceChunkModel,
        QAMemoryModel,
        TrackScope,
        UserVaultModel,
    )
    from apply_os.llm.quota_ledger import QuotaLedger, QuotaStore
    from apply_os.resume.compiler import CompiledResumeResult
    from apply_os.resume.selector import TailoredResumePlan
    from apply_os.scheduler.worker import JobExecutionOutcome, SchedulerManager

    from .sse import EventBus

__all__ = [
    "AgentExecutionUnavailableError",
    "AgentRunController",
    "AgentSession",
    "ApiContainer",
    "ArtifactStoreWithUrls",
    "ContainerDep",
    "DiscoveryTrigger",
    "JobApiStore",
    "JobConversionRow",
    "JobSortField",
    "ResumeCompiler",
    "SchedulerController",
    "SchedulerManagerController",
    "SettingsDep",
    "VaultStore",
    "get_app_settings",
    "get_container",
]

type MetricValue = str | int | float | bool | None


class JobSortField(StrEnum):
    """Canonical ``sort_by`` values from ``docs/API_CONTRACTS.md``."""

    PRIORITY_SCORE = "priority_score"
    FIT_SCORE = "fit_score"
    APPLY_DEADLINE = "apply_deadline"
    APPLIED_AT = "applied_at"


class VaultStore(Protocol):
    """Vault, chunk, and Q&A persistence boundary."""

    async def get_vault(self) -> UserVaultModel | None: ...

    async def upsert_vault(self, vault: UserVaultModel) -> UserVaultModel: ...

    async def list_chunks(
        self,
        category: ExperienceCategory | None = None,
        track_tag: ResumeTrack | None = None,
        active_only: bool = True,
    ) -> list[ExperienceChunkModel]: ...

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
    ) -> ExperienceChunkModel: ...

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
    ) -> ExperienceChunkModel: ...

    async def soft_delete_chunk(self, chunk_id: UUID) -> bool: ...

    async def list_qa_memory(
        self,
        track_scope: TrackScope | None = None,
    ) -> list[QAMemoryModel]: ...

    async def upsert_qa_memory(self, memory: QAMemoryModel) -> QAMemoryModel: ...

    async def delete_qa_memory(self, qa_id: UUID) -> bool: ...


class JobConversionRow(StrictModel):
    """One job plus its latest resume track, used by conversion analytics."""

    job_id: UUIDValue
    domain_tag: DomainTag
    ats_provider: AtsProvider
    resume_track: ResumeTrack | None = None
    status: JobStatus


class JobApiStore(Protocol):
    """CRM read/write boundary with rich list filtering and sorting."""

    async def get_job(self, job_id: UUID) -> JobRecordModel | None: ...

    async def create_job(self, job: JobRecordModel) -> JobRecordModel: ...

    async def update_job(self, job: JobRecordModel) -> JobRecordModel | None: ...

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
    ) -> list[JobRecordModel]: ...

    async def conversion_rows(self) -> list[JobConversionRow]: ...


class AgentRunController(Protocol):
    """Graph orchestration surface used by manual run and HITL resume routes."""

    async def execute_job(
        self,
        job: JobRecordModel,
        *,
        run_mode: RunMode = RunMode.DRY_RUN,
    ) -> JobExecutionOutcome: ...

    async def resume_job(
        self,
        job_id: UUID,
        resolution: HitlResolution | Mapping[str, Any],
    ) -> JobExecutionOutcome: ...


class DiscoveryTrigger(Protocol):
    """Async discovery entry point injected by the scheduler/runtime layer."""

    async def run(
        self,
        *,
        sources: Sequence[str] | None = None,
        queries: Sequence[str] | None = None,
    ) -> DiscoveryRunSummary: ...


class SchedulerController(Protocol):
    """Minimal explicit lifecycle surface; never auto-started by the app."""

    @property
    def running(self) -> bool: ...

    def start(self) -> None: ...

    def pause(self) -> None: ...


class ResumeCompiler(Protocol):
    """Off-loop Typst compilation surface used by the preview endpoint."""

    async def compile_async(
        self,
        vault: UserVaultModel,
        plan: TailoredResumePlan,
        chunks: Sequence[ExperienceChunkModel],
    ) -> CompiledResumeResult: ...


class ArtifactStoreWithUrls(ArtifactStore, Protocol):
    """Artifact upload plus short-lived signed URL generation."""

    async def create_signed_url(
        self,
        path: str,
        *,
        expires_in_seconds: int = 900,
    ) -> str: ...


class SchedulerManagerController:
    """Adapt :class:`SchedulerManager` to the API lifecycle protocol."""

    def __init__(self, manager: SchedulerManager) -> None:
        self._manager = manager

    @property
    def running(self) -> bool:
        return self._manager.running

    def start(self) -> None:
        if not self._manager.running:
            self._manager.start()

    def pause(self) -> None:
        if self._manager.running:
            self._manager.shutdown(wait=False)


class AgentExecutionUnavailableError(ApiError):
    """Raised when no graph runtime was wired into the API container."""

    def __init__(self) -> None:
        super().__init__(
            status_code=503,
            error_code=ApplyErrorCode.BROWSER_LIGHTPANDA_UNAVAILABLE,
            detail="agent runtime is not configured",
        )


@dataclass(slots=True)
class AgentSession:
    """Mutable per-process agent control state surfaced by ``/agent/status``."""

    run_mode: RunMode = RunMode.DRY_RUN
    active_job_id: UUID | None = None
    daily_submits_used: int = 0


@dataclass(slots=True)
class ApiContainer:
    """All injectable stores and services required by the API routes."""

    vault: VaultStore
    jobs: JobApiStore
    applications: ApplicationLogStore
    quota_store: QuotaStore
    quota_ledger: QuotaLedger
    artifacts: ArtifactStoreWithUrls
    resume_compiler: ResumeCompiler
    run_service: AgentRunController
    discovery: DiscoveryTrigger
    scheduler: SchedulerController
    events: EventBus
    agent: AgentSession
    clock: Callable[[], datetime]
    daily_submits_cap: int = 25


def get_container(request: Request) -> ApiContainer:
    """Return the container bound by the app factory."""
    return cast("ApiContainer", request.app.state.container)


def get_app_settings(request: Request) -> Settings:
    """Return the settings bound by the app factory."""
    return cast("Settings", request.app.state.settings)


ContainerDep = Annotated[ApiContainer, Depends(get_container)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
