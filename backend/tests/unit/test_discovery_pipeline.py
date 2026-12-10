"""Offline pipeline tests for discovery ingestion into jobs_catalog."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from apply_os.discovery.deduplicator import compute_external_hash
from apply_os.discovery.models import DiscoveredJob, DiscoveryRunSummary, FetcherError
from apply_os.discovery.pipeline import (
    InMemoryJobsIngestStore,
    ingest_discovered_jobs,
    run_discovery_batch,
)
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    JobRecordModel,
    JobStatus,
)
from apply_os.domain.priority import compute_priority_score
from tests.unit.discovery_factories import make_discovered_job, make_preferences, make_vault

_NOW = datetime(2025, 1, 5, 12, tzinfo=UTC)


class FakeEmbedder:
    """Deterministic two-dimensional embedder; no ONNX or network involved."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def _vector(self, text: str) -> list[float]:
        lowered = text.casefold()
        if "candidate:" in lowered or "backend" in lowered or "python" in lowered:
            return [1.0, 0.0]
        return [0.0, 1.0]

    def embed_text(self, text: str) -> list[float]:
        return self._vector(text)

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    async def embed_text_async(self, text: str) -> list[float]:
        self.calls.append(text)
        return self._vector(text)


def _strong_job(**overrides: Any) -> DiscoveredJob:
    values: dict[str, Any] = {
        "title": "Backend Engineer",
        "company": "Acme",
        "location": "Bengaluru",
        "jd_text": "Build FastAPI backend services with PostgreSQL and Python.",
        "posted_at": _NOW - timedelta(days=4),
        "apply_deadline": _NOW + timedelta(hours=12),
        "apply_url": "https://boards.greenhouse.io/acme/jobs/1",
    }
    values.update(overrides)
    return make_discovered_job(**values)


def _weak_job(**overrides: Any) -> DiscoveredJob:
    values: dict[str, Any] = {
        "title": "Mechanical Drafter",
        "company": "Widgets",
        "location": "Bengaluru",
        "jd_text": "Draft mechanical assemblies for industrial equipment.",
        "posted_at": _NOW - timedelta(days=10),
        "apply_deadline": None,
        "apply_url": "https://example.com/jobs/weak",
        "ats_provider_override": None,
    }
    values.update(overrides)
    return make_discovered_job(**values)


def _stored_record(job: DiscoveredJob) -> JobRecordModel:
    return JobRecordModel(
        external_hash=compute_external_hash(job.company, job.title, job.location),
        source=job.source,
        ats_provider=job.ats_provider_override or AtsProvider.GREENHOUSE,
        company=job.company,
        title=job.title,
        domain_tag=DomainTag.SWE_BACKEND,
        location=job.location,
        is_remote=job.is_remote,
        apply_url=job.apply_url,
        jd_text=job.jd_text,
        posted_at=job.posted_at,
        apply_deadline=job.apply_deadline,
        status=JobStatus.QUEUED,
    )


@pytest.mark.unit
async def test_pipeline_dedupes_existing_and_in_batch_jobs() -> None:
    existing_job = make_discovered_job(company="Existing Co", title="Existing Role")
    existing_record = _stored_record(existing_job)
    store = InMemoryJobsIngestStore([existing_record])
    strong = _strong_job()
    duplicate = _strong_job(
        company="ACME, Inc.",
        title="backend engineer",
        location=" Bengaluru ",
    )
    weak = _weak_job()
    embedder = FakeEmbedder()

    summary = await ingest_discovered_jobs(
        [existing_job, strong, duplicate, weak],
        make_vault(),
        [],
        embedder,
        store,
        _NOW,
    )

    assert summary.fetched_count == 4
    assert summary.deduped_count == 2
    assert summary.hard_rejected_count == 0
    assert summary.queued_count == 1
    assert summary.discovered_below_threshold_count == 1
    assert summary.errors == []
    assert len(store.jobs) == 3
    assert len(embedder.calls) == 3  # one profile embedding + two JD embeddings


@pytest.mark.unit
async def test_hard_rejected_job_skips_embeddings_and_is_persisted() -> None:
    blocked = _strong_job(company="BadCorp")
    store = InMemoryJobsIngestStore()
    embedder = FakeEmbedder()
    vault = make_vault(
        preferences_json=make_preferences(blocked_companies=["BadCorp"]),
    )

    summary = await ingest_discovered_jobs([blocked], vault, [], embedder, store, _NOW)

    assert summary.fetched_count == 1
    assert summary.hard_rejected_count == 1
    assert summary.queued_count == 0
    assert summary.discovered_below_threshold_count == 0
    assert embedder.calls == []
    record = store.jobs[0]
    assert record.status is JobStatus.REJECTED_FILTER
    assert record.hard_filter_passed is False
    assert record.hard_filter_reason is not None
    assert "blocked company" in record.hard_filter_reason
    assert record.jd_embedding is None


@pytest.mark.unit
async def test_pipeline_assigns_queue_status_domain_and_priority() -> None:
    strong = _strong_job(
        ats_provider_override=AtsProvider.ASHBY,
        source="ashby",
    )
    weak = _weak_job()
    store = InMemoryJobsIngestStore()
    embedder = FakeEmbedder()

    summary = await ingest_discovered_jobs(
        [strong, weak],
        make_vault(),
        [],
        embedder,
        store,
        _NOW,
    )

    assert summary.queued_count == 1
    assert summary.discovered_below_threshold_count == 1
    queued = next(record for record in store.jobs if record.status is JobStatus.QUEUED)
    discovered = next(record for record in store.jobs if record.status is JobStatus.DISCOVERED)

    assert queued.title == "Backend Engineer"
    assert queued.ats_provider is AtsProvider.ASHBY
    assert queued.domain_tag is DomainTag.SWE_BACKEND
    assert queued.fit_score >= 50.0
    assert queued.jd_embedding == [1.0, 0.0]
    assert queued.priority_score == compute_priority_score(queued, _NOW)

    assert discovered.title == "Mechanical Drafter"
    assert discovered.ats_provider is AtsProvider.OTHER
    assert discovered.domain_tag is DomainTag.SWE_GENERAL
    assert discovered.fit_score < 50.0
    assert discovered.jd_embedding == [0.0, 1.0]
    assert discovered.priority_score == compute_priority_score(discovered, _NOW)


class _FakeFetcher:
    def __init__(
        self,
        source: str,
        *,
        jobs: list[DiscoveredJob] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.source = source
        self._jobs = jobs or []
        self._error = error

    async def fetch(self) -> list[DiscoveredJob]:
        if self._error is not None:
            raise self._error
        return list(self._jobs)


@pytest.mark.unit
async def test_run_discovery_batch_isolates_per_source_failures() -> None:
    store = InMemoryJobsIngestStore()
    embedder = FakeEmbedder()
    good = _FakeFetcher("greenhouse", jobs=[_strong_job()])
    typed_failure = _FakeFetcher(
        "lever",
        error=FetcherError(
            error_code=ApplyErrorCode.NETWORK_TIMEOUT,
            target="https://api.lever.co/v0/postings/acme?mode=json",
            detail="HTTP 503",
        ),
    )
    unexpected_failure = _FakeFetcher("ashby", error=RuntimeError("unexpected payload"))

    summary = await run_discovery_batch(
        [good, typed_failure, unexpected_failure],
        make_vault(),
        [],
        embedder,
        store,
        _NOW,
    )

    assert isinstance(summary, DiscoveryRunSummary)
    assert summary.fetched_count == 1
    assert summary.queued_count == 1
    assert summary.discovered_below_threshold_count == 0
    assert len(summary.errors) == 2
    by_source = {error.source: error for error in summary.errors}
    assert by_source["lever"].error_code is ApplyErrorCode.NETWORK_TIMEOUT
    assert by_source["lever"].target.endswith("?mode=json")
    assert by_source["ashby"].error_code is ApplyErrorCode.NETWORK_TIMEOUT
    assert "unexpected payload" in by_source["ashby"].detail
    assert len(store.jobs) == 1


@pytest.mark.unit
async def test_run_discovery_batch_with_empty_sources_returns_zero_summary() -> None:
    summary = await run_discovery_batch(
        [],
        make_vault(),
        [],
        FakeEmbedder(),
        InMemoryJobsIngestStore(),
        _NOW,
    )

    assert summary == DiscoveryRunSummary(
        fetched_count=0,
        deduped_count=0,
        hard_rejected_count=0,
        queued_count=0,
        discovered_below_threshold_count=0,
        errors=[],
    )
