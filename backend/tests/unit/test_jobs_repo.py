"""Offline tests for the transactional job-queue repository."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.dialects import postgresql

from apply_os.db.jobs_repo import (
    InMemoryJobQueueStore,
    build_claim_next_job_statement,
)
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    JobStatus,
)
from tests.unit.queue_factories import make_job_record

_NOW = datetime(2025, 1, 5, 12, tzinfo=UTC)


@pytest.mark.unit
def test_claim_statement_compiles_with_skip_locked_and_single_row_limit() -> None:
    statement = build_claim_next_job_statement(_NOW, blocked_providers={AtsProvider.WORKDAY})
    sql = str(
        statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "LIMIT 1" in sql
    assert "ORDER BY" in sql
    assert "'queued'" in sql
    assert "hard_filter_passed IS true" in sql
    assert "workday" in sql


@pytest.mark.unit
def test_claim_statement_omits_provider_filter_when_no_providers_are_blocked() -> None:
    statement = build_claim_next_job_statement(_NOW, blocked_providers=())
    sql = str(
        statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

    assert "workday" not in sql
    assert "FOR UPDATE SKIP LOCKED" in sql


@pytest.mark.unit
def test_claim_statement_includes_paused_quota_only_when_requested() -> None:
    default_sql = str(
        build_claim_next_job_statement(_NOW).compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    paused_sql = str(
        build_claim_next_job_statement(_NOW, include_paused_quota=True).compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

    assert "'paused_quota'" not in default_sql
    assert "'queued'" in default_sql
    assert "'paused_quota'" in paused_sql
    assert "'queued'" in paused_sql


@pytest.mark.unit
async def test_in_memory_claim_requires_quota_availability_for_paused_jobs() -> None:
    job = make_job_record(status=JobStatus.PAUSED_QUOTA)
    store = InMemoryJobQueueStore([job])

    assert await store.claim_next_job(_NOW) is None

    claimed = await store.claim_next_job(_NOW, include_paused_quota=True)

    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status is JobStatus.RUNNING


@pytest.mark.unit
async def test_in_memory_store_prefers_critical_lane_then_priority() -> None:
    urgent = make_job_record(
        id="11111111-1111-4111-8111-111111111111",
        external_hash="1" * 64,
        priority_score=50.0,
        apply_deadline=_NOW + timedelta(hours=12),
        created_at=_NOW - timedelta(hours=3),
    )
    starred = make_job_record(
        id="22222222-2222-4222-8222-222222222222",
        external_hash="2" * 64,
        priority_score=10.0,
        is_starred=True,
        created_at=_NOW - timedelta(hours=2),
    )
    high_fit_but_not_critical = make_job_record(
        id="33333333-3333-4333-8333-333333333333",
        external_hash="3" * 64,
        priority_score=99.0,
        apply_deadline=_NOW + timedelta(days=3),
        created_at=_NOW - timedelta(hours=1),
    )
    store = InMemoryJobQueueStore([high_fit_but_not_critical, starred, urgent])

    first = await store.claim_next_job(_NOW)
    second = await store.claim_next_job(_NOW)
    third = await store.claim_next_job(_NOW)

    assert first is not None
    assert first.id == urgent.id
    assert second is not None
    assert second.id == starred.id
    assert third is not None
    assert third.id == high_fit_but_not_critical.id
    assert await store.claim_next_job(_NOW) is None


@pytest.mark.unit
async def test_claim_honors_created_at_tiebreak_within_same_lane() -> None:
    older = make_job_record(
        id="11111111-1111-4111-8111-111111111111",
        external_hash="1" * 64,
        priority_score=80.0,
        created_at=_NOW - timedelta(hours=5),
    )
    newer = make_job_record(
        id="22222222-2222-4222-8222-222222222222",
        external_hash="2" * 64,
        priority_score=80.0,
        created_at=_NOW - timedelta(hours=1),
    )
    store = InMemoryJobQueueStore([newer, older])

    claimed = await store.claim_next_job(_NOW)

    assert claimed is not None
    assert claimed.id == older.id


@pytest.mark.unit
async def test_claim_skips_blocked_provider_unpassed_filters_and_expired_deadlines() -> None:
    blocked = make_job_record(
        id="11111111-1111-4111-8111-111111111111",
        external_hash="1" * 64,
        ats_provider=AtsProvider.WORKDAY,
    )
    filtered_out = make_job_record(
        id="22222222-2222-4222-8222-222222222222",
        external_hash="2" * 64,
        hard_filter_passed=False,
    )
    expired = make_job_record(
        id="33333333-3333-4333-8333-333333333333",
        external_hash="3" * 64,
        apply_deadline=_NOW - timedelta(seconds=1),
    )
    eligible = make_job_record(
        id="44444444-4444-4444-8444-444444444444",
        external_hash="4" * 64,
        ats_provider=AtsProvider.LEVER,
    )
    store = InMemoryJobQueueStore([blocked, filtered_out, expired, eligible])

    while_blocked = await store.claim_next_job(_NOW, blocked_providers={AtsProvider.WORKDAY})
    after_unblock = await store.claim_next_job(_NOW)

    assert while_blocked is not None
    assert while_blocked.id == eligible.id
    assert after_unblock is not None
    assert after_unblock.id == blocked.id


@pytest.mark.unit
async def test_claim_transitions_to_running_and_increments_attempts() -> None:
    job = make_job_record()
    store = InMemoryJobQueueStore([job])

    claimed = await store.claim_next_job(_NOW)

    assert claimed is not None
    assert claimed.status is JobStatus.RUNNING
    assert claimed.attempt_count == 1
    assert claimed.updated_at == _NOW
    stored = await store.get_job(job.id)
    assert stored is not None
    assert stored.status is JobStatus.RUNNING
    assert stored.attempt_count == 1


@pytest.mark.unit
async def test_expire_stale_jobs_only_transitions_queued_and_discovered_rows() -> None:
    expired_queued = make_job_record(
        external_hash="1" * 64,
        apply_deadline=_NOW - timedelta(minutes=1),
    )
    expired_discovered = make_job_record(
        external_hash="2" * 64,
        status=JobStatus.DISCOVERED,
        apply_deadline=_NOW,
    )
    still_queued = make_job_record(
        external_hash="3" * 64,
        apply_deadline=_NOW + timedelta(hours=1),
    )
    no_deadline = make_job_record(external_hash="4" * 64)
    already_applied = make_job_record(
        external_hash="5" * 64,
        status=JobStatus.APPLIED,
        apply_deadline=_NOW - timedelta(days=1),
    )
    store = InMemoryJobQueueStore(
        [expired_queued, expired_discovered, still_queued, no_deadline, already_applied]
    )

    count = await store.expire_stale_jobs(_NOW)

    assert count == 2
    expired = await store.get_job(expired_queued.id)
    assert expired is not None
    assert expired.status is JobStatus.EXPIRED
    assert expired.updated_at == _NOW
    discovered = await store.get_job(expired_discovered.id)
    assert discovered is not None
    assert discovered.status is JobStatus.EXPIRED
    queued = await store.get_job(still_queued.id)
    assert queued is not None
    assert queued.status is JobStatus.QUEUED
    applied = await store.get_job(already_applied.id)
    assert applied is not None
    assert applied.status is JobStatus.APPLIED


@pytest.mark.unit
async def test_transition_job_status_records_error_thread_and_timestamp() -> None:
    job = make_job_record()
    store = InMemoryJobQueueStore([job])

    failed = await store.transition_job_status(
        job.id,
        JobStatus.FAILED,
        error_code=ApplyErrorCode.NETWORK_TIMEOUT,
        now=_NOW,
    )

    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.last_error_code is ApplyErrorCode.NETWORK_TIMEOUT
    assert failed.updated_at == _NOW

    submitted = await store.transition_job_status(
        job.id,
        JobStatus.SUBMITTED,
        langgraph_thread_id="thread-1",
        now=_NOW + timedelta(seconds=5),
    )

    assert submitted is not None
    assert submitted.status is JobStatus.APPLIED
    assert submitted.langgraph_thread_id == "thread-1"
    assert submitted.last_error_code is None

    hitl = await store.transition_job_status(job.id, JobStatus.HITL_PAUSED, now=_NOW)
    assert hitl is not None
    assert hitl.status is JobStatus.NEEDS_HITL


@pytest.mark.unit
async def test_transition_unknown_job_returns_none() -> None:
    store = InMemoryJobQueueStore()
    missing = make_job_record().id

    assert await store.transition_job_status(missing, JobStatus.FAILED, now=_NOW) is None
    assert await store.get_job(missing) is None


@pytest.mark.unit
async def test_list_jobs_applies_optional_filters_and_pagination() -> None:
    first = make_job_record(
        id="11111111-1111-4111-8111-111111111111",
        external_hash="1" * 64,
        status=JobStatus.QUEUED,
        ats_provider=AtsProvider.GREENHOUSE,
        domain_tag=DomainTag.SWE_BACKEND,
        fit_score=90.0,
        is_starred=True,
    )
    second = make_job_record(
        id="22222222-2222-4222-8222-222222222222",
        external_hash="2" * 64,
        status=JobStatus.DISCOVERED,
        ats_provider=AtsProvider.LEVER,
        domain_tag=DomainTag.FULLSTACK,
        fit_score=60.0,
    )
    third = make_job_record(
        id="33333333-3333-4333-8333-333333333333",
        external_hash="3" * 64,
        status=JobStatus.QUEUED,
        ats_provider=AtsProvider.LEVER,
        domain_tag=DomainTag.FULLSTACK,
        fit_score=40.0,
    )
    store = InMemoryJobQueueStore([first, second, third])

    queued = await store.list_jobs(status=JobStatus.QUEUED)
    lever = await store.list_jobs(ats_provider=AtsProvider.LEVER)
    fullstack = await store.list_jobs(domain_tag=DomainTag.FULLSTACK)
    high_fit = await store.list_jobs(min_fit_score=70.0)
    starred = await store.list_jobs(is_starred=True)
    page = await store.list_jobs(limit=2, offset=1)

    assert {job.id for job in queued} == {first.id, third.id}
    assert {job.id for job in lever} == {second.id, third.id}
    assert {job.id for job in fullstack} == {second.id, third.id}
    assert [job.id for job in high_fit] == [first.id]
    assert [job.id for job in starred] == [first.id]
    assert len(page) == 2
    assert await store.list_jobs(limit=0) == []


@pytest.mark.unit
async def test_list_jobs_rejects_negative_pagination() -> None:
    store = InMemoryJobQueueStore()

    with pytest.raises(ValueError):
        await store.list_jobs(limit=-1)
    with pytest.raises(ValueError):
        await store.list_jobs(offset=-1)
