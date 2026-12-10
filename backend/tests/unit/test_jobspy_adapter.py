"""Offline tests for the injectable JobSpy adapter."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import Any

import pytest

from apply_os.discovery.jobspy_adapter import JobSpyFetcher
from apply_os.discovery.models import FetcherError
from apply_os.domain.models import ApplyErrorCode, AtsProvider


class FakeFrame:
    """Minimal DataFrame stand-in with pandas' ``to_dict`` contract."""

    def __init__(self, records: list[dict[str, Any]]) -> None:
        self._records = records
        self.orient: str | None = None

    def to_dict(self, *, orient: str) -> list[dict[str, Any]]:
        self.orient = orient
        return self._records


@pytest.mark.unit
async def test_jobspy_fetcher_runs_scrape_in_thread_and_maps_records() -> None:
    records: list[dict[str, Any]] = [
        {
            "title": "Backend Engineer",
            "company": "Acme",
            "location": "Bengaluru",
            "job_url": "https://www.linkedin.com/jobs/view/123",
            "job_url_direct": None,
            "description": "<p>Build <strong>APIs</strong>.</p>",
            "date_posted": "2025-01-01",
            "site": "LinkedIn",
            "is_remote": False,
        },
        {
            "title": "AI Engineer",
            "company": "Acme AI",
            "location": float("nan"),
            "job_url": "https://in.indeed.com/viewjob?jk=1",
            "job_url_direct": "https://boards.greenhouse.io/acmeai/jobs/2",
            "description": float("nan"),
            "date_posted": "2025-01-02",
            "site": "indeed",
            "is_remote": True,
        },
        {
            "title": float("nan"),
            "company": "Ignored",
            "location": "Bengaluru",
            "job_url": "https://www.linkedin.com/jobs/view/404",
            "site": "linkedin",
        },
        {
            "title": "Missing URL",
            "company": "Acme",
            "location": "Bengaluru",
            "job_url": "",
            "site": "linkedin",
        },
        {
            "title": "Missing Company",
            "company": float("nan"),
            "location": "Bengaluru",
            "job_url": "https://www.linkedin.com/jobs/view/500",
            "site": "linkedin",
        },
    ]
    frame = FakeFrame(records)
    captured: dict[str, Any] = {}
    thread_ids: list[int] = []
    main_thread_id = threading.get_ident()

    def fake_scrape(**kwargs: Any) -> FakeFrame:
        captured.update(kwargs)
        thread_ids.append(threading.get_ident())
        return frame

    fetcher = JobSpyFetcher(
        search_term="software engineer",
        location="Bengaluru",
        sites=("linkedin", "indeed"),
        results_wanted=10,
        hours_old=72,
        scrape_fn=fake_scrape,
    )

    jobs = await fetcher.fetch()

    assert len(jobs) == 2
    linkedin, indeed = jobs
    assert linkedin.source == "jobspy_linkedin"
    assert linkedin.company == "Acme"
    assert linkedin.location == "Bengaluru"
    assert linkedin.apply_url == "https://www.linkedin.com/jobs/view/123"
    assert linkedin.jd_text == "Build APIs."
    assert linkedin.posted_at == datetime(2025, 1, 1, tzinfo=UTC)
    assert linkedin.ats_provider_override is AtsProvider.LINKEDIN

    assert indeed.source == "jobspy_indeed"
    assert indeed.location is None
    assert indeed.jd_text == ""
    assert indeed.is_remote is True
    assert indeed.ats_provider_override is AtsProvider.GREENHOUSE

    assert frame.orient == "records"
    assert captured["search_term"] == "software engineer"
    assert captured["location"] == "Bengaluru"
    assert captured["site_name"] == ["linkedin", "indeed"]
    assert captured["results_wanted"] == 10
    assert captured["hours_old"] == 72
    assert thread_ids and all(thread_id != main_thread_id for thread_id in thread_ids)


@pytest.mark.unit
async def test_jobspy_fetcher_accepts_plain_list_records() -> None:
    def fake_scrape(**_: Any) -> list[dict[str, Any]]:
        return [
            {
                "title": "Data Engineer",
                "company": "Acme",
                "location": "Remote",
                "job_url": "https://example.com/jobs/1",
                "description": "Build ETL pipelines.",
                "site": "google",
            }
        ]

    fetcher = JobSpyFetcher(search_term="data engineer", scrape_fn=fake_scrape)

    jobs = await fetcher.fetch()

    assert len(jobs) == 1
    assert jobs[0].source == "jobspy_google"
    assert jobs[0].is_remote is True


@pytest.mark.unit
async def test_jobspy_fetcher_wraps_scrape_failures() -> None:
    def failing_scrape(**_: Any) -> object:
        raise RuntimeError("provider unavailable")

    fetcher = JobSpyFetcher(search_term="backend engineer", scrape_fn=failing_scrape)

    with pytest.raises(FetcherError) as exc_info:
        await fetcher.fetch()

    assert exc_info.value.error_code is ApplyErrorCode.NETWORK_TIMEOUT
    assert "provider unavailable" in exc_info.value.detail
