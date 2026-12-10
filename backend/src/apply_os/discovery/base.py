"""Shared injectable HTTP plumbing and fetcher protocol."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, Self, cast

import httpx

from apply_os.discovery.models import DiscoveredJob, FetcherError
from apply_os.domain.models import ApplyErrorCode

if TYPE_CHECKING:
    from types import TracebackType

__all__ = ["BaseJsonFetcher", "DiscoveryFetcher"]

_DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=30.0, write=30.0, pool=10.0)


class DiscoveryFetcher(Protocol):
    """Structural contract used by the batch orchestrator."""

    source: str

    async def fetch(self) -> list[DiscoveredJob]:
        """Return normalized jobs or raise :class:`FetcherError`."""
        ...


class BaseJsonFetcher:
    """Own an injectable async client and wrap HTTP/JSON failures."""

    source: str

    def __init__(self, *, client: httpx.AsyncClient | None = None) -> None:
        if client is None:
            self._client = httpx.AsyncClient(timeout=_DEFAULT_TIMEOUT)
            self._owns_client = True
        else:
            self._client = client
            self._owns_client = False

    @property
    def client(self) -> httpx.AsyncClient:
        return self._client

    async def _get_json(self, url: str) -> object:
        try:
            response = await self._client.get(url)
            response.raise_for_status()
            return cast("object", response.json())
        except httpx.HTTPError as exc:
            raise FetcherError(
                error_code=ApplyErrorCode.NETWORK_TIMEOUT,
                target=url,
                detail=f"{type(exc).__name__}: {exc}",
            ) from exc
        except ValueError as exc:
            raise FetcherError(
                error_code=ApplyErrorCode.NETWORK_TIMEOUT,
                target=url,
                detail=f"invalid JSON payload: {exc}",
            ) from exc

    async def aclose(self) -> None:
        """Close the client only when this fetcher created it."""
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()
