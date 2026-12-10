"""Pure ATS URL-to-provider classification.

The detector never performs DNS lookups or HTTP calls. Unknown, malformed, and
empty URLs deterministically map to :attr:`AtsProvider.OTHER`.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from apply_os.domain.models import AtsProvider

__all__ = ["detect_ats_provider"]

_PROVIDER_DOMAINS: tuple[tuple[AtsProvider, tuple[str, ...]], ...] = (
    (
        AtsProvider.GREENHOUSE,
        (
            "boards.greenhouse.io",
            "job-boards.greenhouse.io",
            "boards-api.greenhouse.io",
            "greenhouse.io",
        ),
    ),
    (
        AtsProvider.LEVER,
        ("jobs.lever.co", "api.lever.co", "lever.co"),
    ),
    (
        AtsProvider.ASHBY,
        ("jobs.ashbyhq.com", "api.ashbyhq.com", "ashbyhq.com"),
    ),
    (
        AtsProvider.WORKDAY,
        ("myworkdayjobs.com", "myworkday.com"),
    ),
    (
        AtsProvider.ICIMS,
        ("icims.com",),
    ),
    (
        AtsProvider.SUCCESSFACTORS,
        (
            "successfactors.com",
            "successfactors.eu",
            "sapsf.com",
            "sapsf.eu",
            "jobs.sap.com",
        ),
    ),
    (
        AtsProvider.SMARTRECRUITERS,
        ("smartrecruiters.com",),
    ),
    (
        AtsProvider.ORACLE_HCM,
        ("oraclecloud.com", "taleo.net"),
    ),
    (
        AtsProvider.LINKEDIN,
        ("linkedin.com",),
    ),
)


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def detect_ats_provider(apply_url: str) -> AtsProvider:
    """Classify a job URL into one of the ten canonical ATS providers."""
    raw = apply_url.strip()
    if not raw:
        return AtsProvider.OTHER

    candidate = raw if "://" in raw else f"https://{raw}"
    try:
        parsed = urlsplit(candidate)
        host = parsed.hostname
    except ValueError:
        return AtsProvider.OTHER

    if host is None:
        return AtsProvider.OTHER

    normalized_host = host.casefold().rstrip(".")
    if not normalized_host:
        return AtsProvider.OTHER

    for provider, domains in _PROVIDER_DOMAINS:
        if any(_host_matches(normalized_host, domain) for domain in domains):
            return provider
    return AtsProvider.OTHER
