"""Ashby public job-board JSON fetcher."""

from __future__ import annotations

from typing import TYPE_CHECKING

from apply_os.discovery.base import BaseJsonFetcher
from apply_os.discovery.models import DiscoveredJob, FetcherError
from apply_os.discovery.parsing import (
    as_bool,
    clean_optional_text,
    format_company_name,
    is_remote_location,
    parse_iso_datetime,
    strip_html_fragment,
)
from apply_os.domain.models import ApplyErrorCode, AtsProvider

if TYPE_CHECKING:
    import httpx

__all__ = ["AshbyFetcher"]

_BASE_URL = "https://api.ashbyhq.com/posting-api/job-board"


class AshbyFetcher(BaseJsonFetcher):
    """Fetch an Ashby job board with zero browser overhead."""

    source = "ashby"

    def __init__(
        self,
        board_name: str,
        *,
        company: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(client=client)
        self.board_name = board_name
        self.company = company if company is not None else format_company_name(board_name)
        self.target = f"{_BASE_URL}/{board_name}"

    async def fetch(self) -> list[DiscoveredJob]:
        payload = await self._get_json(self.target)
        if isinstance(payload, list):
            raw_jobs: object = payload
        elif isinstance(payload, dict):
            raw_jobs = payload.get("jobs")
        else:
            raw_jobs = None

        if not isinstance(raw_jobs, list):
            raise FetcherError(
                error_code=ApplyErrorCode.NETWORK_TIMEOUT,
                target=self.target,
                detail="expected a JSON object containing a jobs array",
            )

        jobs: list[DiscoveredJob] = []
        for raw_job in raw_jobs:
            if not isinstance(raw_job, dict):
                continue
            job = self._parse_job(raw_job)
            if job is not None:
                jobs.append(job)
        return jobs

    def _parse_job(self, raw: dict[str, object]) -> DiscoveredJob | None:
        title = clean_optional_text(raw.get("title"))
        if title is None:
            return None

        apply_url = clean_optional_text(raw.get("jobUrl"))
        if apply_url is None:
            apply_url = clean_optional_text(raw.get("applyUrl"))
        if apply_url is None:
            return None

        location_data = raw.get("location")
        if isinstance(location_data, dict):
            location = clean_optional_text(location_data.get("name"))
        else:
            location = clean_optional_text(location_data)

        description_plain = raw.get("descriptionPlain")
        if isinstance(description_plain, str) and description_plain.strip():
            jd_text = strip_html_fragment(description_plain)
        else:
            description_html = raw.get("descriptionHtml")
            jd_text = (
                strip_html_fragment(description_html) if isinstance(description_html, str) else ""
            )

        explicit_remote = as_bool(raw.get("isRemote"))
        is_remote = explicit_remote if explicit_remote is not None else False
        is_remote = is_remote or is_remote_location(location)

        company = (
            clean_optional_text(raw.get("companyName"))
            or clean_optional_text(raw.get("organizationName"))
            or self.company
        )
        return DiscoveredJob(
            source=self.source,
            company=company,
            title=title,
            location=location,
            is_remote=is_remote,
            apply_url=apply_url,
            jd_text=jd_text,
            posted_at=parse_iso_datetime(raw.get("publishedAt")),
            apply_deadline=None,
            ats_provider_override=AtsProvider.ASHBY,
        )
