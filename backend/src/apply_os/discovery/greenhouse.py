"""Greenhouse public job-board JSON fetcher."""

from __future__ import annotations

from typing import TYPE_CHECKING

from apply_os.discovery.base import BaseJsonFetcher
from apply_os.discovery.models import DiscoveredJob, FetcherError
from apply_os.discovery.parsing import (
    clean_optional_text,
    format_company_name,
    is_remote_location,
    parse_iso_datetime,
    strip_html_fragment,
)
from apply_os.domain.models import ApplyErrorCode, AtsProvider

if TYPE_CHECKING:
    import httpx

__all__ = ["GreenhouseFetcher"]

_BASE_URL = "https://boards-api.greenhouse.io/v1/boards"


class GreenhouseFetcher(BaseJsonFetcher):
    """Fetch a Greenhouse board with zero browser overhead."""

    source = "greenhouse"

    def __init__(
        self,
        board_token: str,
        *,
        company: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(client=client)
        self.board_token = board_token
        self.company = company if company is not None else format_company_name(board_token)
        self.target = f"{_BASE_URL}/{board_token}/jobs?content=true"

    async def fetch(self) -> list[DiscoveredJob]:
        payload = await self._get_json(self.target)
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise FetcherError(
                error_code=ApplyErrorCode.NETWORK_TIMEOUT,
                target=self.target,
                detail="expected a JSON object containing a jobs array",
            )

        jobs: list[DiscoveredJob] = []
        for raw_job in payload["jobs"]:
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

        apply_url = clean_optional_text(raw.get("absolute_url"))
        if apply_url is None:
            job_id = clean_optional_text(raw.get("id"))
            if job_id is None:
                return None
            apply_url = f"https://boards.greenhouse.io/{self.board_token}/jobs/{job_id}"

        location_data = raw.get("location")
        if isinstance(location_data, dict):
            location = clean_optional_text(location_data.get("name"))
        else:
            location = clean_optional_text(location_data)

        content = raw.get("content")
        jd_text = strip_html_fragment(content) if isinstance(content, str) else ""
        posted_at = parse_iso_datetime(raw.get("first_published"))
        if posted_at is None:
            posted_at = parse_iso_datetime(raw.get("updated_at"))

        explicit_remote = raw.get("remote")
        is_remote = bool(explicit_remote) if isinstance(explicit_remote, bool) else False
        is_remote = is_remote or is_remote_location(location)

        company = clean_optional_text(raw.get("company_name")) or self.company
        return DiscoveredJob(
            source=self.source,
            company=company,
            title=title,
            location=location,
            is_remote=is_remote,
            apply_url=apply_url,
            jd_text=jd_text,
            posted_at=posted_at,
            apply_deadline=None,
            ats_provider_override=AtsProvider.GREENHOUSE,
        )
