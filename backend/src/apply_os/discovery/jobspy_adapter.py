"""Async JobSpy adapter with an injectable, offline-testable scrape callable."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from typing import Any, cast

from apply_os.discovery.ats_detector import detect_ats_provider
from apply_os.discovery.models import DiscoveredJob, FetcherError
from apply_os.discovery.parsing import (
    as_bool,
    clean_optional_text,
    is_remote_location,
    parse_iso_datetime,
    strip_html_fragment,
)
from apply_os.domain.models import ApplyErrorCode, AtsProvider

__all__ = ["JobSpyFetcher"]

ScrapeFn = Callable[..., object]

_SITE_SOURCES = {
    "linkedin": "jobspy_linkedin",
    "indeed": "jobspy_indeed",
    "google": "jobspy_google",
    "glassdoor": "jobspy_glassdoor",
    "zip_recruiter": "jobspy_zip_recruiter",
    "bayt": "jobspy_bayt",
    "naukri": "jobspy_naukri",
}


def _default_scrape_jobs(**kwargs: object) -> object:
    from jobspy import scrape_jobs

    scrape = cast("Any", scrape_jobs)
    return scrape(**kwargs)


class JobSpyFetcher:
    """Run JobSpy in a worker thread and normalize its DataFrame records."""

    source = "jobspy"

    def __init__(
        self,
        *,
        search_term: str,
        location: str | None = None,
        sites: Sequence[str] | str | None = None,
        site_name: Sequence[str] | str | None = None,
        results_wanted: int = 25,
        hours_old: int | None = 72,
        country_indeed: str | None = "india",
        scrape_fn: ScrapeFn | None = None,
        scrape_kwargs: Mapping[str, object] | None = None,
    ) -> None:
        if sites is not None and site_name is not None:
            raise ValueError("pass either sites or site_name, not both")

        resolved_sites = sites if sites is not None else site_name
        if resolved_sites is None:
            resolved_sites = ("linkedin", "indeed", "google")
        if isinstance(resolved_sites, str):
            resolved_sites = (resolved_sites,)

        self.search_term = search_term
        self.location = location
        self.sites = tuple(resolved_sites)
        self.results_wanted = results_wanted
        self.hours_old = hours_old
        self.country_indeed = country_indeed
        self._scrape_fn = scrape_fn if scrape_fn is not None else _default_scrape_jobs
        self._scrape_kwargs = dict(scrape_kwargs or {})
        self.target = f"jobspy:{search_term}:{location or ''}"

    async def fetch(self) -> list[DiscoveredJob]:
        request: dict[str, object] = {
            "site_name": list(self.sites),
            "search_term": self.search_term,
            "results_wanted": self.results_wanted,
            "hours_old": self.hours_old,
        }
        if self.location:
            request["location"] = self.location
        if self.country_indeed:
            request["country_indeed"] = self.country_indeed
        request.update(self._scrape_kwargs)

        try:
            result = await asyncio.to_thread(self._scrape_fn, **request)
        except Exception as exc:
            raise FetcherError(
                error_code=ApplyErrorCode.NETWORK_TIMEOUT,
                target=self.target,
                detail=f"{type(exc).__name__}: {exc}",
            ) from exc

        records = self._records_from_result(result)
        jobs: list[DiscoveredJob] = []
        for record in records:
            job = self._parse_record(record)
            if job is not None:
                jobs.append(job)
        return jobs

    def _records_from_result(self, result: object) -> list[dict[str, object]]:
        if isinstance(result, list):
            return [record for record in result if isinstance(record, dict)]

        to_dict = getattr(result, "to_dict", None)
        if callable(to_dict):
            raw_records: object = to_dict(orient="records")
            if isinstance(raw_records, list):
                return [record for record in raw_records if isinstance(record, dict)]

        raise FetcherError(
            error_code=ApplyErrorCode.NETWORK_TIMEOUT,
            target=self.target,
            detail="jobspy returned an unsupported result type",
        )

    def _parse_record(self, record: dict[str, Any]) -> DiscoveredJob | None:
        title = clean_optional_text(record.get("title"))
        company = clean_optional_text(record.get("company"))
        if title is None or company is None:
            return None

        apply_url = clean_optional_text(record.get("job_url_direct"))
        if apply_url is None:
            apply_url = clean_optional_text(record.get("job_url"))
        if apply_url is None:
            return None

        site = clean_optional_text(record.get("site")) or ""
        normalized_site = site.casefold()
        source = _SITE_SOURCES.get(
            normalized_site,
            f"jobspy_{normalized_site}" if normalized_site else "jobspy",
        )

        location = clean_optional_text(record.get("location"))
        remote_flag = as_bool(record.get("is_remote"))
        is_remote = remote_flag if remote_flag is not None else is_remote_location(location)

        description = record.get("description")
        if not isinstance(description, str) or not description.strip():
            description = record.get("description_full")
        jd_text = strip_html_fragment(description) if isinstance(description, str) else ""

        provider = detect_ats_provider(apply_url)
        override = provider if provider is not AtsProvider.OTHER else None

        return DiscoveredJob(
            source=source,
            company=company,
            title=title,
            location=location,
            is_remote=is_remote,
            apply_url=apply_url,
            jd_text=jd_text,
            posted_at=parse_iso_datetime(record.get("date_posted")),
            apply_deadline=None,
            ats_provider_override=override,
        )
