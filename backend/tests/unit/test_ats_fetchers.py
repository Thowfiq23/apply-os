"""Offline respx tests for the direct ATS JSON fetchers."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
import respx

from apply_os.discovery.ashby import AshbyFetcher
from apply_os.discovery.greenhouse import GreenhouseFetcher
from apply_os.discovery.lever import LeverFetcher
from apply_os.discovery.models import FetcherError
from apply_os.domain.models import ApplyErrorCode, AtsProvider

_GREENHOUSE_URL = "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true"
_LEVER_URL = "https://api.lever.co/v0/postings/acme?mode=json"
_ASHBY_URL = "https://api.ashbyhq.com/posting-api/job-board/acme"


@pytest.mark.unit
@respx.mock
async def test_greenhouse_fetcher_decodes_html_and_maps_fields() -> None:
    respx.get(_GREENHOUSE_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 123,
                        "title": "Backend Engineer",
                        "updated_at": "2025-01-02T03:04:05Z",
                        "first_published": "2025-01-01T00:00:00Z",
                        "location": {"name": "Remote - India"},
                        "absolute_url": "https://boards.greenhouse.io/acme/jobs/123",
                        "content": (
                            "&lt;p&gt;Build &lt;strong&gt;APIs&lt;/strong&gt; "
                            "&amp;amp; scale.&lt;/p&gt;"
                        ),
                    }
                ]
            },
        )
    )

    async with GreenhouseFetcher("acme") as fetcher:
        jobs = await fetcher.fetch()

    assert len(jobs) == 1
    job = jobs[0]
    assert job.source == "greenhouse"
    assert job.company == "Acme"
    assert job.title == "Backend Engineer"
    assert job.location == "Remote - India"
    assert job.is_remote is True
    assert job.apply_url == "https://boards.greenhouse.io/acme/jobs/123"
    assert job.jd_text == "Build APIs & scale."
    assert "<" not in job.jd_text
    assert job.posted_at == datetime(2025, 1, 1, tzinfo=UTC)
    assert job.ats_provider_override is AtsProvider.GREENHOUSE


@pytest.mark.unit
@respx.mock
async def test_greenhouse_http_error_becomes_typed_fetcher_error() -> None:
    respx.get(_GREENHOUSE_URL).mock(return_value=httpx.Response(500))

    with pytest.raises(FetcherError) as exc_info:
        async with GreenhouseFetcher("acme") as fetcher:
            await fetcher.fetch()

    assert exc_info.value.error_code is ApplyErrorCode.NETWORK_TIMEOUT
    assert exc_info.value.target == _GREENHOUSE_URL
    assert "500" in exc_info.value.detail


@pytest.mark.unit
@respx.mock
async def test_greenhouse_timeout_becomes_typed_fetcher_error() -> None:
    respx.get(_GREENHOUSE_URL).mock(side_effect=httpx.ConnectTimeout("timed out"))

    with pytest.raises(FetcherError) as exc_info:
        async with GreenhouseFetcher("acme") as fetcher:
            await fetcher.fetch()

    assert exc_info.value.error_code is ApplyErrorCode.NETWORK_TIMEOUT
    assert exc_info.value.target == _GREENHOUSE_URL


@pytest.mark.unit
@respx.mock
async def test_lever_fetcher_combines_description_lists_and_epoch_timestamp() -> None:
    respx.get(_LEVER_URL).mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "text": "Backend Engineer",
                    "hostedUrl": "https://jobs.lever.co/acme/123",
                    "applyUrl": "https://jobs.lever.co/acme/123/apply",
                    "categories": {"location": "Bengaluru, India"},
                    "workplaceType": "remote",
                    "createdAt": 1735689600000,
                    "descriptionPlain": "Build backend systems.",
                    "lists": [
                        {
                            "text": "Responsibilities",
                            "content": "<ul><li>Ship REST APIs</li><li>Own PostgreSQL</li></ul>",
                        }
                    ],
                    "additionalPlain": "We value ownership.",
                }
            ],
        )
    )

    async with LeverFetcher("acme") as fetcher:
        jobs = await fetcher.fetch()

    assert len(jobs) == 1
    job = jobs[0]
    assert job.source == "lever"
    assert job.company == "Acme"
    assert job.title == "Backend Engineer"
    assert job.location == "Bengaluru, India"
    assert job.is_remote is True
    assert job.apply_url == "https://jobs.lever.co/acme/123"
    assert job.posted_at == datetime(2025, 1, 1, tzinfo=UTC)
    assert job.ats_provider_override is AtsProvider.LEVER
    for expected in (
        "Build backend systems.",
        "Responsibilities",
        "Ship REST APIs",
        "Own PostgreSQL",
        "We value ownership.",
    ):
        assert expected in job.jd_text
    assert "<ul>" not in job.jd_text


@pytest.mark.unit
@respx.mock
async def test_lever_server_error_is_wrapped() -> None:
    respx.get(_LEVER_URL).mock(return_value=httpx.Response(503))

    with pytest.raises(FetcherError) as exc_info:
        async with LeverFetcher("acme") as fetcher:
            await fetcher.fetch()

    assert exc_info.value.error_code is ApplyErrorCode.NETWORK_TIMEOUT


@pytest.mark.unit
@respx.mock
async def test_ashby_fetcher_uses_plain_and_html_description_fallbacks() -> None:
    respx.get(_ASHBY_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "title": "AI Engineer",
                        "location": "Remote",
                        "isRemote": True,
                        "publishedAt": "2025-02-03T04:05:06Z",
                        "jobUrl": "https://jobs.ashbyhq.com/acme/1",
                        "descriptionPlain": "Build RAG agents.",
                    },
                    {
                        "title": "Data Engineer",
                        "location": "Bengaluru",
                        "isRemote": False,
                        "publishedAt": "2025-02-04T00:00:00+00:00",
                        "applyUrl": "https://jobs.ashbyhq.com/acme/2",
                        "descriptionHtml": "<p>Build <em>ETL</em> pipelines.</p>",
                    },
                ]
            },
        )
    )

    async with AshbyFetcher("acme") as fetcher:
        jobs = await fetcher.fetch()

    assert len(jobs) == 2
    first, second = jobs
    assert first.company == "Acme"
    assert first.is_remote is True
    assert first.jd_text == "Build RAG agents."
    assert first.posted_at == datetime(2025, 2, 3, 4, 5, 6, tzinfo=UTC)
    assert first.ats_provider_override is AtsProvider.ASHBY
    assert second.apply_url == "https://jobs.ashbyhq.com/acme/2"
    assert second.jd_text == "Build ETL pipelines."
    assert "<p>" not in second.jd_text


@pytest.mark.unit
@respx.mock
async def test_ashby_timeout_is_wrapped() -> None:
    respx.get(_ASHBY_URL).mock(side_effect=httpx.ReadTimeout("timed out"))

    with pytest.raises(FetcherError) as exc_info:
        async with AshbyFetcher("acme") as fetcher:
            await fetcher.fetch()

    assert exc_info.value.error_code is ApplyErrorCode.NETWORK_TIMEOUT
    assert exc_info.value.target == _ASHBY_URL
