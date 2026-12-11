"""Deadline-aware queue worker and APScheduler lifecycle manager.

Worker ticks are deterministic: the clock is injected, the queue claim is
atomic, and every outcome maps to a typed :class:`JobStatus` plus a structured
log event. The scheduler never starts itself; callers must opt in explicitly.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore[import-untyped]
from apscheduler.triggers.date import DateTrigger  # type: ignore[import-untyped]
from pydantic import Field

from apply_os.domain.models import (
    ApplyErrorCode,
    ApplyErrorCodeValue,
    JobRecordModel,
    JobStatus,
    JobStatusValue,
    ResumeTrackValue,
    StrictModel,
    UUIDValue,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from apply_os.db.jobs_repo import JobQueueStore
    from apply_os.scheduler.rate_guard import AtsRateLimitGuard

__all__ = [
    "ApplicationWorker",
    "JobExecutionOutcome",
    "SchedulerManager",
    "WorkerTickResult",
]

logger = structlog.get_logger(__name__)


class JobExecutionOutcome(StrictModel):
    """Typed result returned by the application executor."""

    status: JobStatusValue
    error_code: ApplyErrorCodeValue | None = None
    langgraph_thread_id: str | None = None
    resume_track_used: ResumeTrackValue | None = None
    resume_variant_hash: str | None = None
    retryable: bool = False


class WorkerTickResult(StrictModel):
    """Deterministic summary of one scheduler tick."""

    expired_count: int = Field(ge=0)
    claimed_job_id: UUIDValue | None = None
    final_status: JobStatusValue | None = None
    error_code: ApplyErrorCodeValue | None = None
    duration_ms: int = Field(ge=0)


def _elapsed_ms(started_at: float) -> int:
    return max(0, int((time.perf_counter() - started_at) * 1000))


class ApplicationWorker:
    """Claim, execute, and persist exactly one job per tick."""

    def __init__(
        self,
        job_store: JobQueueStore,
        rate_guard: AtsRateLimitGuard,
        executor: Callable[[JobRecordModel], Awaitable[JobExecutionOutcome]],
        max_attempts: int = 3,
        clock: Callable[[], datetime] | None = None,
        admission: Callable[[datetime], Awaitable[bool]] | None = None,
        paused_quota_available: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._job_store = job_store
        self._rate_guard = rate_guard
        self._executor = executor
        self._max_attempts = max_attempts
        self._clock = clock if clock is not None else (lambda: datetime.now(UTC))
        self._admission = admission
        self._paused_quota_available = paused_quota_available

    async def run_once(self) -> WorkerTickResult:
        """Run one expiry sweep, claim, execution, and status transition."""
        started_at = time.perf_counter()
        now = self._clock()

        expired_count = await self._job_store.expire_stale_jobs(now)
        if self._admission is not None and not await self._admission(now):
            duration_ms = _elapsed_ms(started_at)
            logger.info(
                "worker_tick_blocked",
                reason="daily_submit_cap",
                expired_count=expired_count,
                duration_ms=duration_ms,
            )
            return WorkerTickResult(
                expired_count=expired_count,
                duration_ms=duration_ms,
            )
        cooldowns = await self._rate_guard.get_active_cooldowns(now)
        include_paused_quota = (
            await self._paused_quota_available()
            if self._paused_quota_available is not None
            else False
        )
        job = await self._job_store.claim_next_job(
            now,
            blocked_providers=tuple(cooldowns),
            include_paused_quota=include_paused_quota,
        )
        if job is None:
            duration_ms = _elapsed_ms(started_at)
            logger.info(
                "worker_tick_idle",
                expired_count=expired_count,
                blocked_providers=[provider.value for provider in cooldowns],
                duration_ms=duration_ms,
            )
            return WorkerTickResult(
                expired_count=expired_count,
                duration_ms=duration_ms,
            )

        outcome = await self._execute(job)
        await self._rate_guard.record_attempt(
            job.ats_provider,
            now,
            was_rate_limited=outcome.error_code is ApplyErrorCode.ATS_RATE_LIMITED,
        )
        final_status = self._resolve_final_status(job, outcome)
        await self._job_store.transition_job_status(
            job.id,
            final_status,
            error_code=outcome.error_code,
            langgraph_thread_id=outcome.langgraph_thread_id,
            resume_track_used=outcome.resume_track_used,
            resume_variant_hash=outcome.resume_variant_hash,
            now=now,
        )

        duration_ms = _elapsed_ms(started_at)
        logger.info(
            "worker_job_finished",
            job_id=str(job.id),
            ats_provider=job.ats_provider.value,
            status=final_status.value,
            error_code=(None if outcome.error_code is None else outcome.error_code.value),
            duration_ms=duration_ms,
        )
        return WorkerTickResult(
            expired_count=expired_count,
            claimed_job_id=job.id,
            final_status=final_status,
            error_code=outcome.error_code,
            duration_ms=duration_ms,
        )

    async def _execute(self, job: JobRecordModel) -> JobExecutionOutcome:
        try:
            return await self._executor(job)
        except Exception as exc:
            logger.warning(
                "worker_executor_failed",
                job_id=str(job.id),
                ats_provider=job.ats_provider.value,
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            return JobExecutionOutcome(
                status=JobStatus.FAILED,
                error_code=ApplyErrorCode.NETWORK_TIMEOUT,
                retryable=True,
            )

    def _resolve_final_status(
        self,
        job: JobRecordModel,
        outcome: JobExecutionOutcome,
    ) -> JobStatus:
        if outcome.retryable and outcome.status is JobStatus.FAILED:
            if job.attempt_count < self._max_attempts:
                return JobStatus.QUEUED
            return JobStatus.FAILED
        return outcome.status


class SchedulerManager:
    """Own an ``AsyncIOScheduler`` without ever starting it implicitly."""

    def __init__(self, scheduler: AsyncIOScheduler | None = None) -> None:
        self._scheduler = scheduler if scheduler is not None else AsyncIOScheduler()
        self._worker: ApplicationWorker | None = None
        self._on_quota_reset: Callable[[], Awaitable[None]] | None = None

    @property
    def scheduler(self) -> AsyncIOScheduler:
        return self._scheduler

    @property
    def running(self) -> bool:
        return bool(self._scheduler.running)

    def configure_jobs(
        self,
        worker: ApplicationWorker,
        *,
        tick_interval_seconds: int = 60,
        on_quota_reset: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """Register the periodic worker tick; does not start the scheduler."""
        if tick_interval_seconds <= 0:
            raise ValueError("tick_interval_seconds must be positive")
        self._worker = worker
        self._on_quota_reset = on_quota_reset
        self._scheduler.add_job(
            self._run_worker_tick,
            "interval",
            seconds=tick_interval_seconds,
            id="worker_tick",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

    def schedule_quota_wakeup(self, reset_at: datetime) -> None:
        """Register a one-shot wake-up for the next free-tier quota reset."""
        self._scheduler.add_job(
            self._run_quota_wakeup,
            trigger=DateTrigger(run_date=reset_at),
            id="quota_wakeup",
            replace_existing=True,
            max_instances=1,
        )

    def start(self) -> None:
        """Explicitly start the scheduler; call from a running event loop."""
        self._scheduler.start()

    def shutdown(self, *, wait: bool = False) -> None:
        """Stop the scheduler and release its job store resources."""
        self._scheduler.shutdown(wait=wait)

    async def _run_worker_tick(self) -> WorkerTickResult:
        if self._worker is None:
            raise RuntimeError("configure_jobs() must be called before start()")
        return await self._worker.run_once()

    async def _run_quota_wakeup(self) -> None:
        if self._on_quota_reset is not None:
            await self._on_quota_reset()
