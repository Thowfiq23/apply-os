"""Zero-browser job discovery, ATS classification, and ingestion."""

from __future__ import annotations

from apply_os.discovery.ats_detector import detect_ats_provider
from apply_os.discovery.deduplicator import (
    compute_external_hash,
    deduplicate_jobs,
    normalize_job_token,
)
from apply_os.discovery.models import (
    DiscoveredJob,
    DiscoveryRunSummary,
    DiscoverySourceError,
    FetcherError,
)

__all__ = [
    "DiscoveredJob",
    "DiscoveryRunSummary",
    "DiscoverySourceError",
    "FetcherError",
    "compute_external_hash",
    "deduplicate_jobs",
    "detect_ats_provider",
    "normalize_job_token",
]
