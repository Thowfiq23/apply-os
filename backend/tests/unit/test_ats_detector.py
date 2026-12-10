"""Offline tests for the pure ATS URL classifier."""

from __future__ import annotations

import pytest

from apply_os.discovery.ats_detector import detect_ats_provider
from apply_os.domain.models import AtsProvider


@pytest.mark.unit
@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://boards.greenhouse.io/acme/jobs/123", AtsProvider.GREENHOUSE),
        ("https://job-boards.greenhouse.io/acme/jobs/123", AtsProvider.GREENHOUSE),
        (
            "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true",
            AtsProvider.GREENHOUSE,
        ),
        ("https://greenhouse.io/acme", AtsProvider.GREENHOUSE),
        ("https://jobs.lever.co/acme/1234", AtsProvider.LEVER),
        ("https://api.lever.co/v0/postings/acme?mode=json", AtsProvider.LEVER),
        ("https://lever.co/acme", AtsProvider.LEVER),
        ("https://jobs.ashbyhq.com/acme/1234", AtsProvider.ASHBY),
        ("https://api.ashbyhq.com/posting-api/job-board/acme", AtsProvider.ASHBY),
        ("https://ashbyhq.com/acme", AtsProvider.ASHBY),
        (
            "https://acme.wd1.myworkdayjobs.com/en-US/External/job/123",
            AtsProvider.WORKDAY,
        ),
        ("https://acme.myworkday.com/en-US/acme/job/123", AtsProvider.WORKDAY),
        ("https://acme.icims.com/jobs/123/login", AtsProvider.ICIMS),
        (
            "https://career5.successfactors.eu/career?company=acme",
            AtsProvider.SUCCESSFACTORS,
        ),
        (
            "https://acme.successfactors.com/career?company=acme",
            AtsProvider.SUCCESSFACTORS,
        ),
        ("https://career5.sapsf.com/career?company=acme", AtsProvider.SUCCESSFACTORS),
        ("https://career5.sapsf.eu/career?company=acme", AtsProvider.SUCCESSFACTORS),
        ("https://jobs.sap.com/job/123", AtsProvider.SUCCESSFACTORS),
        (
            "https://jobs.smartrecruiters.com/Acme/123-backend-engineer",
            AtsProvider.SMARTRECRUITERS,
        ),
        (
            "https://fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX/job/123",
            AtsProvider.ORACLE_HCM,
        ),
        ("https://acme.taleo.net/careersection/2/jobdetail.ftl?job=123", AtsProvider.ORACLE_HCM),
        ("https://www.linkedin.com/jobs/view/123", AtsProvider.LINKEDIN),
    ],
)
def test_detect_ats_provider_covers_all_known_providers(
    url: str,
    expected: AtsProvider,
) -> None:
    assert detect_ats_provider(url) is expected


@pytest.mark.unit
@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "not a url",
        "javascript:alert(1)",
        "https://example.com/jobs/123",
        "https://evilgreenhouse.io/jobs/123",
        "https://notlinkedin.com/jobs/123",
        "http://[::1",
    ],
)
def test_detect_ats_provider_returns_other_for_unknown_or_malformed_urls(url: str) -> None:
    assert detect_ats_provider(url) is AtsProvider.OTHER


@pytest.mark.unit
def test_detect_ats_provider_is_case_insensitive_and_ignores_ports() -> None:
    assert (
        detect_ats_provider("HTTPS://BOARDS.GREENHOUSE.IO:443/acme/jobs/1")
        is AtsProvider.GREENHOUSE
    )
    assert detect_ats_provider("https://WWW.LINKEDIN.COM:443/jobs/view/1") is AtsProvider.LINKEDIN
