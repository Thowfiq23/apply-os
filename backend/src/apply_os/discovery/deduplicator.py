"""Pure SHA-256 job deduplication helpers."""

from __future__ import annotations

import hashlib
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from apply_os.discovery.models import DiscoveredJob

__all__ = [
    "compute_external_hash",
    "deduplicate_jobs",
    "normalize_job_token",
]

_NON_ALPHANUMERIC = re.compile(r"[^a-z0-9]+")
_COMPANY_SUFFIXES = frozenset(
    {
        "inc",
        "incorporated",
        "ltd",
        "limited",
        "llc",
        "pvt",
        "private",
        "corp",
        "corporation",
        "co",
        "company",
        "technologies",
        "technology",
    }
)


def normalize_job_token(value: str | None) -> str:
    """Normalize company/title/location text before hashing.

    Punctuation becomes whitespace, casing is folded, and trailing corporate
    suffixes are removed repeatedly so ``Acme Technologies Pvt. Ltd.`` and
    ``ACME`` collapse to the same token.
    """
    if value is None:
        return ""
    tokens = [token for token in _NON_ALPHANUMERIC.split(value.casefold()) if token]
    while tokens and tokens[-1] in _COMPANY_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def compute_external_hash(company: str, title: str, location: str | None) -> str:
    """Return ``sha256(norm_company|norm_title|norm_location)`` as hex."""
    preimage = (
        f"{normalize_job_token(company)}|"
        f"{normalize_job_token(title)}|"
        f"{normalize_job_token(location)}"
    )
    return hashlib.sha256(preimage.encode("utf-8")).hexdigest()


def deduplicate_jobs(jobs: Sequence[DiscoveredJob]) -> list[DiscoveredJob]:
    """Drop in-batch duplicates while preserving first-seen order."""
    seen: set[str] = set()
    unique: list[DiscoveredJob] = []
    for job in jobs:
        digest = compute_external_hash(job.company, job.title, job.location)
        if digest in seen:
            continue
        seen.add(digest)
        unique.append(job)
    return unique
