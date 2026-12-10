"""Scheduler package: queue worker and deterministic ATS cooldown guard."""

from __future__ import annotations

from apply_os.scheduler.rate_guard import (
    AtsRateLimitGuard,
    AtsRateLimitState,
    AtsRateLimitStore,
    InMemoryAtsRateLimitStore,
    PostgresAtsRateLimitStore,
    build_ats_rate_limit_upsert_statement,
    compute_cooldown_seconds,
)
from apply_os.scheduler.worker import (
    ApplicationWorker,
    JobExecutionOutcome,
    SchedulerManager,
    WorkerTickResult,
)

__all__ = [
    "ApplicationWorker",
    "AtsRateLimitGuard",
    "AtsRateLimitState",
    "AtsRateLimitStore",
    "InMemoryAtsRateLimitStore",
    "JobExecutionOutcome",
    "PostgresAtsRateLimitStore",
    "SchedulerManager",
    "WorkerTickResult",
    "build_ats_rate_limit_upsert_statement",
    "compute_cooldown_seconds",
]
