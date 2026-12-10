"""Lever public postings JSON fetcher."""

from __future__ import annotations

from typing import TYPE_CHECKING

from apply_os.discovery.base import BaseJsonFetcher
from apply_os.discovery.models import DiscoveredJob, FetcherError
from apply_os.discovery.parsing import (
    clean_optional_text,
    format_company_name,
    is_remote_location,
    parse_epoch_millis,
    strip_html_fragment,
)
from apply_os.domain.models import ApplyErrorCode, AtsProvider

if TYPE_CHECKING:
    import httpx

__all__ = ["LeverFetcher"]

_BASE_URL = "https://api.lever.co/v0/postings"


class LeverFetcher(BaseJsonFetcher):
    """Fetch a Lever postings board with zero browser overhead."""

    source = "lever"

    def __init__(
        self,
        company_slug: str,
        *,
        company: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(client=client)
        self.company_slug = company_slug
        self.company = company if company is not None else format_company_name(company_slug)
        self.target = f"{_BASE_URL}/{company_slug}?mode=json"

    async def fetch(self) -> list[DiscoveredJob]:
        payload = await self._get_json(self.target)
        if isinstance(payload, dict):
            payload = payload.get("data")
        if not isinstance(payload, list):
            raise FetcherError(
                error_code=ApplyErrorCode.NETWORK_TIMEOUT,
                target=self.target,
                detail="expected a JSON array of Lever postings",
            )

        jobs: list[DiscoveredJob] = []
        for raw_job in payload:
            if not isinstance(raw_job, dict):
                continue
            job = self._parse_job(raw_job)
            if job is not None:
                jobs.append(job)
        return jobs

    def _parse_job(self, raw: dict[str, object]) -> DiscoveredJob | None:
        title = clean_optional_text(raw.get("text")) or clean_optional_text(raw.get("title"))
        if title is None:
            return None

        apply_url = clean_optional_text(raw.get("hostedUrl"))
        if apply_url is None:
            apply_url = clean_optional_text(raw.get("applyUrl"))
        if apply_url is None:
            return None

        categories = raw.get("categories")
        if isinstance(categories, dict):
            location = clean_optional_text(categories.get("location"))
        else:
            location = None
        if location is None:
            location_data = raw.get("location")
            if isinstance(location_data, dict):
                location = clean_optional_text(location_data.get("name"))
            else:
                location = clean_optional_text(location_data)

        workplace_type = clean_optional_text(raw.get("workplaceType"))
        is_remote = (
            workplace_type is not None and workplace_type.casefold() == "remote"
        ) or is_remote_location(location)

        jd_text = self._compose_description(raw)
        posted_at = parse_epoch_millis(raw.get("createdAt"))
        company = clean_optional_text(raw.get("company")) or self.company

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
            ats_provider_override=AtsProvider.LEVER,
        )

    @staticmethod
    def _compose_description(raw: dict[str, object]) -> str:
        parts: list[str] = []

        description_plain = raw.get("descriptionPlain")
        if isinstance(description_plain, str):
            cleaned = strip_html_fragment(description_plain)
            if cleaned:
                parts.append(cleaned)

        groups = raw.get("lists")
        if isinstance(groups, list):
            for group in groups:
                if not isinstance(group, dict):
                    continue
                heading = clean_optional_text(group.get("text"))
                if heading is not None:
                    parts.append(heading)
                content = group.get("content")
                if isinstance(content, str):
                    cleaned_content = strip_html_fragment(content)
                    if cleaned_content:
                        parts.append(cleaned_content)

        additional_plain = raw.get("additionalPlain")
        if isinstance(additional_plain, str):
            cleaned_additional = strip_html_fragment(additional_plain)
            if cleaned_additional:
                parts.append(cleaned_additional)

        if not parts:
            description = raw.get("description")
            if isinstance(description, str):
                cleaned_description = strip_html_fragment(description)
                if cleaned_description:
                    parts.append(cleaned_description)

        return "\n\n".join(parts).strip()
