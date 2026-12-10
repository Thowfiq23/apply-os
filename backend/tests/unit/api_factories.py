"""Offline control-plane harness for API unit tests.

Every store is in-memory, every service is a recording double, and the app is
built with an injected container so no test imports the database session, starts
APScheduler, or opens an outbound socket.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx

from apply_os.agent.hitl import HitlResolution
from apply_os.api.deps import AgentSession, ApiContainer
from apply_os.api.main import create_app
from apply_os.api.memory import (
    InMemoryDiscoveryTrigger,
    InMemoryJobApiStore,
    InMemoryVaultStore,
)
from apply_os.api.sse import EventBus
from apply_os.config import Settings
from apply_os.db.application_repo import ApplicationRunRecord, InMemoryApplicationLogStore
from apply_os.domain.models import (
    ExperienceCategory,
    ExperienceChunkModel,
    JobRecordModel,
    JobStatus,
    QAMemoryModel,
    ResumeTrack,
    RunMode,
    TrackScope,
)
from apply_os.llm.quota_ledger import InMemoryQuotaStore, QuotaBucketState, QuotaLedger
from apply_os.resume.compiler import CompiledResumeResult
from apply_os.scheduler.worker import JobExecutionOutcome
from apply_os.storage import InMemoryArtifactStore
from tests.unit.domain_factories import NOW, make_vault

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence
    from uuid import UUID

    from fastapi import FastAPI

    from apply_os.discovery.models import DiscoveryRunSummary

__all__ = [
    "ApiHarness",
    "FakeScheduler",
    "MutableClock",
    "RecordingResumeCompiler",
    "RecordingRunController",
    "RunCall",
    "api_client",
    "build_api_harness",
    "make_chunk",
    "make_qa_memory",
    "make_run_record",
]

_EMBEDDING = [0.0] * 384


class MutableClock:
    """Deterministic injectable clock that tests can advance explicitly."""

    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now = self.now + timedelta(**delta)


@dataclass(slots=True)
class FakeScheduler:
    """Scheduler lifecycle double that never spawns a thread or event loop."""

    running: bool = False
    starts: int = 0
    pauses: int = 0

    def start(self) -> None:
        self.running = True
        self.starts += 1

    def pause(self) -> None:
        self.running = False
        self.pauses += 1


@dataclass(slots=True)
class RunCall:
    """One captured agent execution or HITL resume request."""

    job_id: UUID
    run_mode: RunMode | None
    resolution: HitlResolution | None


class RecordingRunController:
    """Offline agent-run boundary that records inputs and returns a fixed outcome."""

    def __init__(
        self,
        *,
        outcome: JobExecutionOutcome | None = None,
        error: Exception | None = None,
    ) -> None:
        self.outcome = (
            outcome
            if outcome is not None
            else JobExecutionOutcome(
                status=JobStatus.APPLIED,
                resume_track_used=ResumeTrack.SWE_BACKEND,
            )
        )
        self.error = error
        self.calls: list[RunCall] = []

    async def execute_job(
        self,
        job: JobRecordModel,
        *,
        run_mode: RunMode = RunMode.DRY_RUN,
    ) -> JobExecutionOutcome:
        self.calls.append(RunCall(job_id=job.id, run_mode=run_mode, resolution=None))
        if self.error is not None:
            raise self.error
        return self.outcome

    async def resume_job(
        self,
        job_id: UUID,
        resolution: HitlResolution | dict[str, Any],
    ) -> JobExecutionOutcome:
        typed = resolution if isinstance(resolution, HitlResolution) else None
        self.calls.append(RunCall(job_id=job_id, run_mode=None, resolution=typed))
        if self.error is not None:
            raise self.error
        return self.outcome


class RecordingResumeCompiler:
    """Compile-surface double; never renders Jinja2 or invokes Typst."""

    def __init__(
        self,
        *,
        pdf_bytes: bytes = b"%PDF-1.7\n% offline preview\n",
        error: Exception | None = None,
    ) -> None:
        self.pdf_bytes = pdf_bytes
        self.error = error
        self.requests: list[tuple[Any, Any, list[ExperienceChunkModel]]] = []

    async def compile_async(
        self,
        vault: Any,
        plan: Any,
        chunks: Sequence[ExperienceChunkModel],
    ) -> CompiledResumeResult:
        self.requests.append((vault, plan, list(chunks)))
        if self.error is not None:
            raise self.error
        return CompiledResumeResult(
            resume_track=plan.resume_track,
            resume_variant_hash="b" * 64,
            selected_chunk_ids=list(plan.selected_chunk_ids),
            degree_legal_title=vault.profile_json.degree_legal_title,
            rendered_typst_source="= Resume",
            pdf_bytes=self.pdf_bytes,
            compile_duration_ms=1,
        )


@dataclass(slots=True)
class ApiHarness:
    """Bound app plus every injected double the assertions may inspect."""

    app: FastAPI
    container: ApiContainer
    settings: Settings
    clock: MutableClock
    vault: InMemoryVaultStore
    jobs: InMemoryJobApiStore
    runs: InMemoryApplicationLogStore
    artifacts: InMemoryArtifactStore
    quota_store: InMemoryQuotaStore
    run_controller: RecordingRunController
    compiler: RecordingResumeCompiler
    discovery: InMemoryDiscoveryTrigger
    scheduler: FakeScheduler
    events: EventBus
    agent: AgentSession


def make_chunk(
    *,
    category: ExperienceCategory = ExperienceCategory.PROJECT,
    title: str = "Offline project",
    content: str = "A verified project description.",
    track_tags: Sequence[ResumeTrack] = (ResumeTrack.SWE_BACKEND,),
    is_active: bool = True,
    created_at: datetime | None = NOW,
) -> ExperienceChunkModel:
    return ExperienceChunkModel(
        category=category,
        title=title,
        content=content,
        tech_stack=["Python"],
        track_tags=list(track_tags),
        embedding=list(_EMBEDDING),
        is_active=is_active,
        created_at=created_at,
        updated_at=created_at,
    )


def make_qa_memory(
    *,
    question: str = "Why do you want to join us?",
    answer: str = "Verified answer.",
    track_scope: TrackScope = TrackScope.ALL,
    approved_by_user: bool = False,
    usage_count: int = 1,
) -> QAMemoryModel:
    return QAMemoryModel(
        canonical_question=question,
        answer_text=answer,
        question_category="motivation",
        track_scope=track_scope,
        usage_count=usage_count,
        approved_by_user=approved_by_user,
        created_at=NOW,
        updated_at=NOW,
    )


def make_run_record(
    job_id: UUID,
    *,
    resume_track: ResumeTrack = ResumeTrack.SWE_BACKEND,
    outcome: str = "dry_run_passed",
    resume_storage_path: str | None = None,
    screenshot_storage_path: str | None = None,
    applied_at: datetime = NOW,
) -> ApplicationRunRecord:
    return ApplicationRunRecord(
        job_id=job_id,
        run_mode="DRY_RUN",
        browser_tier_used="TIER_1_LIGHTPANDA",
        resume_track=resume_track.value,
        resume_variant_hash="a" * 64,
        resume_storage_path=resume_storage_path,
        screenshot_storage_path=screenshot_storage_path,
        outcome=outcome,
        applied_at=applied_at,
    )


async def build_api_harness(
    *,
    vault: Any | None = None,
    seed_vault: bool = True,
    chunks: Sequence[ExperienceChunkModel] = (),
    qa_memories: Sequence[QAMemoryModel] = (),
    jobs: Sequence[JobRecordModel] = (),
    runs: Sequence[ApplicationRunRecord] = (),
    quota_buckets: Sequence[QuotaBucketState] = (),
    discovery_summary: DiscoveryRunSummary | None = None,
    run_controller: RecordingRunController | None = None,
    compiler: RecordingResumeCompiler | None = None,
    settings: Settings | None = None,
    clock: MutableClock | None = None,
) -> ApiHarness:
    """Build a fully offline app whose stores can be pre-seeded per test."""
    resolved_settings = settings if settings is not None else Settings(_env_file=None)
    resolved_clock = clock if clock is not None else MutableClock()
    vault_store = InMemoryVaultStore(
        vault=(vault if vault is not None else make_vault()) if seed_vault else None,
        chunks=chunks,
        qa_memories=qa_memories,
        clock=resolved_clock,
    )
    runs_store = InMemoryApplicationLogStore()
    for record in runs:
        await runs_store.record_run(record)
    jobs_store = InMemoryJobApiStore(logs=runs_store, jobs=jobs, clock=resolved_clock)
    artifact_store = InMemoryArtifactStore()
    quota_store = InMemoryQuotaStore(quota_buckets)
    scheduler = FakeScheduler()
    events = EventBus()
    agent = AgentSession(run_mode=resolved_settings.default_run_mode)
    controller = run_controller if run_controller is not None else RecordingRunController()
    resume_compiler = compiler if compiler is not None else RecordingResumeCompiler()
    trigger = InMemoryDiscoveryTrigger()
    if discovery_summary is not None:
        trigger.summary = discovery_summary

    container = ApiContainer(
        vault=vault_store,
        jobs=jobs_store,
        applications=runs_store,
        quota_store=quota_store,
        quota_ledger=QuotaLedger(quota_store, resolved_settings, clock=resolved_clock),
        artifacts=artifact_store,
        resume_compiler=resume_compiler,
        run_service=controller,
        discovery=trigger,
        scheduler=scheduler,
        events=events,
        agent=agent,
        clock=resolved_clock,
        daily_submits_cap=resolved_settings.max_daily_applications,
    )
    return ApiHarness(
        app=create_app(container=container, settings=resolved_settings),
        container=container,
        settings=resolved_settings,
        clock=resolved_clock,
        vault=vault_store,
        jobs=jobs_store,
        runs=runs_store,
        artifacts=artifact_store,
        quota_store=quota_store,
        run_controller=controller,
        compiler=resume_compiler,
        discovery=trigger,
        scheduler=scheduler,
        events=events,
        agent=agent,
    )


@asynccontextmanager
async def api_client(harness: ApiHarness) -> AsyncIterator[httpx.AsyncClient]:
    """Yield an in-process ASGI client that never opens a TCP socket."""
    transport = httpx.ASGITransport(app=harness.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
