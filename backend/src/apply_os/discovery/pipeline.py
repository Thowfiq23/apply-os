"""Discovery ingestion pipeline into ``jobs_catalog``.

The pipeline is offline-testable through ``InMemoryJobsIngestStore`` and an
injected embedding provider. Only ``PostgresJobsIngestStore`` touches Postgres.
"""

from __future__ import annotations

import asyncio
import math
import re
from typing import TYPE_CHECKING, Protocol

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from apply_os.db.models import JobCatalog
from apply_os.discovery.ats_detector import detect_ats_provider
from apply_os.discovery.deduplicator import compute_external_hash
from apply_os.discovery.models import (
    DiscoveredJob,
    DiscoveryRunSummary,
    DiscoverySourceError,
    FetcherError,
)
from apply_os.domain.hard_filter import evaluate_hard_filters
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    ExperienceChunkModel,
    JobRecordModel,
    JobStatus,
    UserVaultModel,
)
from apply_os.domain.priority import compute_priority_score
from apply_os.scoring.matcher import (
    build_profile_summary_text,
    classify_domain_tag,
    compute_hybrid_fit_score,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

    from apply_os.discovery.base import DiscoveryFetcher
    from apply_os.scoring.embeddings import EmbeddingProvider

__all__ = [
    "InMemoryJobsIngestStore",
    "JobsIngestStore",
    "PostgresJobsIngestStore",
    "ingest_discovered_jobs",
    "keyword_overlap_proxy",
    "run_discovery_batch",
]

logger = structlog.get_logger(__name__)

_TOKEN_PATTERN = re.compile(r"[a-z0-9][a-z0-9+#.]*")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "our",
        "that",
        "the",
        "this",
        "to",
        "we",
        "with",
        "you",
        "your",
    }
)


class JobsIngestStore(Protocol):
    """Persistence contract for discovery ingestion."""

    async def existing_hashes(self, external_hashes: Sequence[str]) -> set[str]:
        """Return which of the supplied hashes already exist."""
        ...

    async def insert_jobs(self, jobs: Sequence[JobRecordModel]) -> int:
        """Insert jobs idempotently and return the newly inserted count."""
        ...


class InMemoryJobsIngestStore:
    """Offline store preserving deterministic insertion order."""

    def __init__(self, existing: Sequence[JobRecordModel] | None = None) -> None:
        self._jobs: dict[str, JobRecordModel] = {}
        for job in existing or []:
            self._jobs.setdefault(job.external_hash, job)

    @property
    def jobs(self) -> list[JobRecordModel]:
        return list(self._jobs.values())

    async def existing_hashes(self, external_hashes: Sequence[str]) -> set[str]:
        return {external_hash for external_hash in external_hashes if external_hash in self._jobs}

    async def insert_jobs(self, jobs: Sequence[JobRecordModel]) -> int:
        inserted = 0
        for job in jobs:
            if job.external_hash in self._jobs:
                continue
            self._jobs[job.external_hash] = job
            inserted += 1
        return inserted


class PostgresJobsIngestStore:
    """Atomic ``INSERT ... ON CONFLICT DO NOTHING`` repository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def existing_hashes(self, external_hashes: Sequence[str]) -> set[str]:
        if not external_hashes:
            return set()
        statement = select(JobCatalog.external_hash).where(
            JobCatalog.external_hash.in_(list(external_hashes))
        )
        result = await self._session.execute(statement)
        return {str(value) for value in result.scalars().all()}

    async def insert_jobs(self, jobs: Sequence[JobRecordModel]) -> int:
        if not jobs:
            return 0
        statement = (
            pg_insert(JobCatalog)
            .values([_job_row(job) for job in jobs])
            .on_conflict_do_nothing(index_elements=["external_hash"])
            .returning(JobCatalog.external_hash)
        )
        result = await self._session.execute(statement)
        inserted = len(result.scalars().all())
        await self._session.commit()
        return inserted


def _job_row(job: JobRecordModel) -> dict[str, object]:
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
        "hard_filter_passed": job.hard_filter_passed,
        "hard_filter_reason": job.hard_filter_reason,
        "fit_score": job.fit_score,
        "estimated_tokens": job.estimated_tokens,
        "priority_score": job.priority_score,
        "status": job.status.value,
    }


def _tokens(text: str) -> set[str]:
    return {token for token in _TOKEN_PATTERN.findall(text.casefold()) if token not in _STOPWORDS}


def keyword_overlap_proxy(jd_text: str, profile_summary: str) -> float:
    """Deterministic FTS proxy: share of JD tokens present in the profile."""
    jd_tokens = _tokens(jd_text)
    if not jd_tokens:
        return 0.0
    profile_tokens = _tokens(profile_summary)
    if not profile_tokens:
        return 0.0
    return len(jd_tokens & profile_tokens) / len(jd_tokens)


def _cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    dot = math.fsum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(math.fsum(value * value for value in left))
    right_norm = math.sqrt(math.fsum(value * value for value in right))
    if left_norm <= 0.0 or right_norm <= 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (left_norm * right_norm)))


def _build_record(
    job: DiscoveredJob,
    external_hash: str,
    ats_provider: AtsProvider,
    domain_tag: DomainTag,
) -> JobRecordModel:
    return JobRecordModel(
        external_hash=external_hash,
        source=job.source,
        ats_provider=ats_provider,
        company=job.company,
        title=job.title,
        domain_tag=domain_tag,
        location=job.location,
        is_remote=job.is_remote,
        apply_url=job.apply_url,
        jd_text=job.jd_text,
        posted_at=job.posted_at,
        apply_deadline=job.apply_deadline,
    )


async def ingest_discovered_jobs(
    jobs: Sequence[DiscoveredJob],
    vault: UserVaultModel,
    chunks: Sequence[ExperienceChunkModel],
    embedder: EmbeddingProvider,
    store: JobsIngestStore,
    now: datetime,
) -> DiscoveryRunSummary:
    """Deduplicate, filter, score, and persist one batch of discovered jobs."""
    fetched_count = len(jobs)
    deduped_count = 0
    seen_hashes: set[str] = set()
    unique_jobs: list[tuple[DiscoveredJob, str]] = []

    for job in jobs:
        external_hash = compute_external_hash(job.company, job.title, job.location)
        if external_hash in seen_hashes:
            deduped_count += 1
            continue
        seen_hashes.add(external_hash)
        unique_jobs.append((job, external_hash))

    existing_hashes = await store.existing_hashes([digest for _, digest in unique_jobs])
    pending_jobs: list[tuple[DiscoveredJob, str]] = []
    for job, external_hash in unique_jobs:
        if external_hash in existing_hashes:
            deduped_count += 1
            continue
        pending_jobs.append((job, external_hash))

    records: list[JobRecordModel] = []
    passed_jobs: list[tuple[JobRecordModel, str]] = []
    hard_rejected_count = 0

    for job, external_hash in pending_jobs:
        ats_provider = (
            job.ats_provider_override
            if job.ats_provider_override is not None
            else detect_ats_provider(job.apply_url)
        )
        domain_tag = classify_domain_tag(job.title, job.jd_text)
        record = _build_record(job, external_hash, ats_provider, domain_tag)
        hard_filter = evaluate_hard_filters(record, vault)

        if not hard_filter.passed:
            record.hard_filter_passed = False
            record.hard_filter_reason = hard_filter.reason
            record.status = JobStatus.REJECTED_FILTER
            records.append(record)
            hard_rejected_count += 1
            continue

        record.hard_filter_passed = True
        record.hard_filter_reason = None
        passed_jobs.append((record, f"{job.title}\n{job.jd_text}"))

    queued_count = 0
    below_threshold_count = 0
    if passed_jobs:
        profile_text = build_profile_summary_text(vault, chunks)
        profile_embedding = await embedder.embed_text_async(profile_text)
        threshold = vault.preferences_json.min_fit_score

        for record, embedding_text in passed_jobs:
            jd_embedding = await embedder.embed_text_async(embedding_text)
            cosine = _cosine_similarity(jd_embedding, profile_embedding)
            fts_proxy = keyword_overlap_proxy(embedding_text, profile_text)
            fit_score = compute_hybrid_fit_score(
                cosine,
                fts_proxy,
                record.domain_tag,
                vault.preferences_json,
                record.is_remote,
                record.location,
            )
            record.jd_embedding = jd_embedding
            record.fit_score = fit_score
            record.priority_score = compute_priority_score(record, now)

            if fit_score >= threshold:
                record.status = JobStatus.QUEUED
                queued_count += 1
            else:
                record.status = JobStatus.DISCOVERED
                below_threshold_count += 1
            records.append(record)

    if records:
        await store.insert_jobs(records)

    return DiscoveryRunSummary(
        fetched_count=fetched_count,
        deduped_count=deduped_count,
        hard_rejected_count=hard_rejected_count,
        queued_count=queued_count,
        discovered_below_threshold_count=below_threshold_count,
        errors=[],
    )


async def run_discovery_batch(
    fetchers: Sequence[DiscoveryFetcher],
    vault: UserVaultModel,
    chunks: Sequence[ExperienceChunkModel],
    embedder: EmbeddingProvider,
    store: JobsIngestStore,
    now: datetime,
) -> DiscoveryRunSummary:
    """Fan out across fetchers, isolate failures, then ingest successes."""
    results = await asyncio.gather(
        *(fetcher.fetch() for fetcher in fetchers),
        return_exceptions=True,
    )

    discovered: list[DiscoveredJob] = []
    errors: list[DiscoverySourceError] = []
    for fetcher, result in zip(fetchers, results, strict=True):
        source = fetcher.source
        target_value = getattr(fetcher, "target", source)
        target = target_value if isinstance(target_value, str) else source

        if isinstance(result, FetcherError):
            errors.append(
                DiscoverySourceError(
                    source=source,
                    target=result.target,
                    error_code=result.error_code,
                    detail=result.detail,
                )
            )
            logger.warning(
                "discovery_source_failed",
                source=source,
                target=result.target,
                error_code=result.error_code.value,
                detail=result.detail,
            )
            continue

        if isinstance(result, BaseException):
            detail = f"{type(result).__name__}: {result}"
            errors.append(
                DiscoverySourceError(
                    source=source,
                    target=target,
                    error_code=ApplyErrorCode.NETWORK_TIMEOUT,
                    detail=detail,
                )
            )
            logger.warning(
                "discovery_source_failed",
                source=source,
                target=target,
                error_code=ApplyErrorCode.NETWORK_TIMEOUT.value,
                detail=detail,
            )
            continue

        if not isinstance(result, list):
            detail = f"fetcher returned unsupported type {type(result).__name__}"
            errors.append(
                DiscoverySourceError(
                    source=source,
                    target=target,
                    error_code=ApplyErrorCode.NETWORK_TIMEOUT,
                    detail=detail,
                )
            )
            continue

        discovered.extend(result)

    summary = await ingest_discovered_jobs(
        discovered,
        vault,
        chunks,
        embedder,
        store,
        now,
    )
    final_summary = DiscoveryRunSummary(
        fetched_count=summary.fetched_count,
        deduped_count=summary.deduped_count,
        hard_rejected_count=summary.hard_rejected_count,
        queued_count=summary.queued_count,
        discovered_below_threshold_count=summary.discovered_below_threshold_count,
        errors=errors,
    )
    logger.info(
        "discovery_batch_completed",
        fetched_count=final_summary.fetched_count,
        deduped_count=final_summary.deduped_count,
        hard_rejected_count=final_summary.hard_rejected_count,
        queued_count=final_summary.queued_count,
        discovered_below_threshold_count=(final_summary.discovered_below_threshold_count),
        error_count=len(final_summary.errors),
    )
    return final_summary
