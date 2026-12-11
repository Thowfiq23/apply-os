"""Offline tests for the priority worker and APScheduler registration."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from apply_os.db.jobs_repo import InMemoryJobQueueStore
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    JobRecordModel,
    JobStatus,
)
from apply_os.scheduler.rate_guard import (
    AtsRateLimitGuard,
    InMemoryAtsRateLimitStore,
)
from apply_os.scheduler.worker import (
    ApplicationWorker,
    JobExecutionOutcome,
    SchedulerManager,
    WorkerTickResult,
)
from tests.unit.queue_factories import make_job_record

_NOW = datetime(2025, 1, 5, 12, tzinfo=UTC)


class FakeClock:
    """Manually advanced UTC clock; never touches the system clock."""

    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: float) -> None:
        self.current += timedelta(**kwargs)


async def _never_called(_: JobRecordModel) -> JobExecutionOutcome:
    raise AssertionError("executor must not be called for an idle queue")


def _make_worker(
    store: InMemoryJobQueueStore,
    guard: AtsRateLimitGuard,
    executor: Any,
    *,
    clock: FakeClock | None = None,
    max_attempts: int = 3,
    admission: Any = None,
    paused_quota_available: Any = None,
) -> ApplicationWorker:
    return ApplicationWorker(
        job_store=store,
        rate_guard=guard,
        executor=executor,
        max_attempts=max_attempts,
        clock=clock or FakeClock(_NOW),
        admission=admission,
        paused_quota_available=paused_quota_available,
    )


@pytest.mark.unit
async def test_idle_queue_returns_empty_tick_result() -> None:
    store = InMemoryJobQueueStore()
    guard = AtsRateLimitGuard(InMemoryAtsRateLimitStore(), rng=None)
    worker = _make_worker(store, guard, _never_called)

    result = await worker.run_once()

    assert isinstance(result, WorkerTickResult)
    assert result.expired_count == 0
    assert result.claimed_job_id is None
    assert result.final_status is None
    assert result.error_code is None
    assert result.duration_ms >= 0


@pytest.mark.unit
async def test_admission_guard_skips_claims_when_the_daily_cap_is_reached() -> None:
    job = make_job_record()
    store = InMemoryJobQueueStore([job])
    guard = AtsRateLimitGuard(InMemoryAtsRateLimitStore(), rng=None)

    async def deny(_: datetime) -> bool:
        return False

    worker = _make_worker(store, guard, _never_called, admission=deny)

    result = await worker.run_once()

    assert result.claimed_job_id is None
    stored = await store.get_job(job.id)
    assert stored is not None
    assert stored.status is JobStatus.QUEUED
    assert stored.attempt_count == 0


@pytest.mark.unit
async def test_paused_quota_jobs_are_claimed_only_when_quota_is_available() -> None:
    job = make_job_record(status=JobStatus.PAUSED_QUOTA)
    store = InMemoryJobQueueStore([job])
    guard = AtsRateLimitGuard(InMemoryAtsRateLimitStore(), rng=None)

    async def unavailable() -> bool:
        return False

    blocked = _make_worker(
        store,
        guard,
        _never_called,
        paused_quota_available=unavailable,
    )

    assert (await blocked.run_once()).claimed_job_id is None

    async def available() -> bool:
        return True

    async def executor(claimed: JobRecordModel) -> JobExecutionOutcome:
        assert claimed.id == job.id
        return JobExecutionOutcome(status=JobStatus.SUBMITTED)

    worker = _make_worker(
        store,
        guard,
        executor,
        paused_quota_available=available,
    )

    result = await worker.run_once()

    assert result.claimed_job_id == job.id
    stored = await store.get_job(job.id)
    assert stored is not None
    assert stored.status is JobStatus.APPLIED


@pytest.mark.unit
async def test_successful_submit_transitions_to_applied() -> None:
    job = make_job_record()
    store = InMemoryJobQueueStore([job])
    rate_store = InMemoryAtsRateLimitStore()
    guard = AtsRateLimitGuard(rate_store, rng=None)

    async def executor(claimed: JobRecordModel) -> JobExecutionOutcome:
        assert claimed.status is JobStatus.RUNNING
        assert claimed.attempt_count == 1
        return JobExecutionOutcome(
            status=JobStatus.SUBMITTED,
            langgraph_thread_id="thread-42",
        )

    worker = _make_worker(store, guard, executor)

    result = await worker.run_once()

    assert result.claimed_job_id == job.id
    assert result.final_status is JobStatus.APPLIED
    assert result.error_code is None
    stored = await store.get_job(job.id)
    assert stored is not None
    assert stored.status is JobStatus.APPLIED
    assert stored.attempt_count == 1
    assert stored.langgraph_thread_id == "thread-42"
    state = await rate_store.get_state(AtsProvider.GREENHOUSE)
    assert state is not None
    assert state.last_attempt_at == _NOW
    assert state.consecutive_429s == 0


@pytest.mark.unit
async def test_hitl_outcome_pauses_the_job() -> None:
    job = make_job_record()
    store = InMemoryJobQueueStore([job])
    guard = AtsRateLimitGuard(InMemoryAtsRateLimitStore(), rng=None)

    async def executor(_: JobRecordModel) -> JobExecutionOutcome:
        return JobExecutionOutcome(
            status=JobStatus.HITL_PAUSED,
            error_code=ApplyErrorCode.CAPTCHA_HITL_REQUIRED,
        )

    worker = _make_worker(store, guard, executor)

    result = await worker.run_once()

    assert result.final_status is JobStatus.NEEDS_HITL
    stored = await store.get_job(job.id)
    assert stored is not None
    assert stored.status is JobStatus.NEEDS_HITL
    assert stored.last_error_code is ApplyErrorCode.CAPTCHA_HITL_REQUIRED


@pytest.mark.unit
async def test_transient_failure_requeues_until_max_attempts_then_fails() -> None:
    job = make_job_record()
    store = InMemoryJobQueueStore([job])
    guard = AtsRateLimitGuard(InMemoryAtsRateLimitStore(), rng=None)
    clock = FakeClock(_NOW)

    async def executor(_: JobRecordModel) -> JobExecutionOutcome:
        return JobExecutionOutcome(
            status=JobStatus.FAILED,
            error_code=ApplyErrorCode.NETWORK_TIMEOUT,
            retryable=True,
        )

    worker = _make_worker(store, guard, executor, clock=clock, max_attempts=3)

    first = await worker.run_once()
    assert first.final_status is JobStatus.QUEUED
    first_job = await store.get_job(job.id)
    assert first_job is not None
    assert first_job.attempt_count == 1

    clock.advance(minutes=10)
    second = await worker.run_once()
    assert second.final_status is JobStatus.QUEUED
    second_job = await store.get_job(job.id)
    assert second_job is not None
    assert second_job.attempt_count == 2

    clock.advance(minutes=10)
    third = await worker.run_once()
    assert third.final_status is JobStatus.FAILED
    final_job = await store.get_job(job.id)
    assert final_job is not None
    assert final_job.attempt_count == 3
    assert final_job.status is JobStatus.FAILED
    assert final_job.last_error_code is ApplyErrorCode.NETWORK_TIMEOUT


@pytest.mark.unit
async def test_retryable_failure_at_max_attempts_is_terminal() -> None:
    job = make_job_record(attempt_count=2)
    store = InMemoryJobQueueStore([job])
    guard = AtsRateLimitGuard(InMemoryAtsRateLimitStore(), rng=None)

    async def executor(_: JobRecordModel) -> JobExecutionOutcome:
        return JobExecutionOutcome(
            status=JobStatus.FAILED,
            error_code=ApplyErrorCode.NETWORK_TIMEOUT,
            retryable=True,
        )

    worker = _make_worker(store, guard, executor, max_attempts=3)

    result = await worker.run_once()

    assert result.final_status is JobStatus.FAILED
    stored = await store.get_job(job.id)
    assert stored is not None
    assert stored.attempt_count == 3
    assert stored.status is JobStatus.FAILED


@pytest.mark.unit
async def test_rate_limited_outcome_records_backoff_cooldown() -> None:
    job = make_job_record()
    store = InMemoryJobQueueStore([job])
    rate_store = InMemoryAtsRateLimitStore()
    guard = AtsRateLimitGuard(rate_store, rng=None)

    async def executor(_: JobRecordModel) -> JobExecutionOutcome:
        return JobExecutionOutcome(
            status=JobStatus.FAILED,
            error_code=ApplyErrorCode.ATS_RATE_LIMITED,
        )

    worker = _make_worker(store, guard, executor)

    result = await worker.run_once()

    assert result.final_status is JobStatus.FAILED
    assert result.error_code is ApplyErrorCode.ATS_RATE_LIMITED
    state = await rate_store.get_state(AtsProvider.GREENHOUSE)
    assert state is not None
    assert state.consecutive_429s == 1
    assert state.cooldown_until is not None
    assert (state.cooldown_until - _NOW).total_seconds() >= 360.0
    active = await guard.get_active_cooldowns(_NOW)
    assert AtsProvider.GREENHOUSE in active


@pytest.mark.unit
async def test_unexpected_executor_exception_maps_to_retryable_failure() -> None:
    job = make_job_record()
    store = InMemoryJobQueueStore([job])
    guard = AtsRateLimitGuard(InMemoryAtsRateLimitStore(), rng=None)

    async def executor(_: JobRecordModel) -> JobExecutionOutcome:
        raise RuntimeError("adapter exploded")

    worker = _make_worker(store, guard, executor)

    result = await worker.run_once()

    assert result.final_status is JobStatus.QUEUED
    assert result.error_code is ApplyErrorCode.NETWORK_TIMEOUT
    stored = await store.get_job(job.id)
    assert stored is not None
    assert stored.attempt_count == 1
    assert stored.status is JobStatus.QUEUED
    assert stored.last_error_code is ApplyErrorCode.NETWORK_TIMEOUT


@pytest.mark.unit
async def test_scheduler_manager_registers_jobs_without_starting() -> None:
    store = InMemoryJobQueueStore()
    guard = AtsRateLimitGuard(InMemoryAtsRateLimitStore(), rng=None)
    worker = _make_worker(store, guard, _never_called)
    manager = SchedulerManager()

    manager.configure_jobs(worker, tick_interval_seconds=30)

    tick_job = manager.scheduler.get_job("worker_tick")
    assert tick_job is not None
    assert isinstance(tick_job.trigger, IntervalTrigger)
    assert tick_job.trigger.interval == timedelta(seconds=30)
    assert manager.scheduler.running is False

    reset_at = _NOW + timedelta(hours=2)
    manager.schedule_quota_wakeup(reset_at)

    quota_job = manager.scheduler.get_job("quota_wakeup")
    assert quota_job is not None
    assert isinstance(quota_job.trigger, DateTrigger)
    assert quota_job.trigger.run_date == reset_at
    assert manager.scheduler.running is False


@pytest.mark.unit
def test_application_worker_rejects_invalid_max_attempts() -> None:
    store = InMemoryJobQueueStore()
    guard = AtsRateLimitGuard(InMemoryAtsRateLimitStore(), rng=None)

    with pytest.raises(ValueError):
        ApplicationWorker(
            job_store=store,
            rate_guard=guard,
            executor=_never_called,
            max_attempts=0,
        )
