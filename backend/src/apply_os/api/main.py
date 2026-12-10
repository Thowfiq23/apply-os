"""FastAPI app factory for the ApplyOS local control plane."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import TYPE_CHECKING, cast

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

from apply_os.config import Settings, get_settings

from .errors import (
    ApiError,
    api_error_handler,
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)
from .memory import build_in_memory_container
from .routes import agent, analytics, discovery, jobs, stream, vault

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from .deps import ApiContainer

__all__ = ["API_PREFIX", "app_factory", "create_app"]

type ContainerFactory = Callable[[], AbstractAsyncContextManager["ApiContainer"]]

API_PREFIX = "/api/v1"
_ALLOWED_CORS_ORIGINS = frozenset(
    {
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    }
)


def create_app(
    *,
    container: ApiContainer | None = None,
    settings: Settings | None = None,
    container_factory: ContainerFactory | None = None,
) -> FastAPI:
    """Build the app with injected stores and a fully explicit lifespan.

    The default container is purely in-memory: constructing the app never opens a
    database connection, starts a scheduler thread, or contacts an external
    service. Production wiring passes ``container_factory`` so live adapters are
    only created after the ASGI server enters the lifespan.
    """
    if container is not None and container_factory is not None:
        raise ValueError("pass either container or container_factory, not both")

    resolved_settings = settings if settings is not None else get_settings()
    eager_container = (
        container
        if container is not None
        else (
            None if container_factory is not None else build_in_memory_container(resolved_settings)
        )
    )

    @asynccontextmanager
    async def lifespan(live_app: FastAPI) -> AsyncIterator[None]:
        if container_factory is None:
            live_container = cast("ApiContainer", live_app.state.container)
            try:
                yield
            finally:
                live_container.scheduler.pause()
                await live_container.events.aclose()
            return

        async with container_factory() as live_container:
            live_app.state.container = live_container
            try:
                yield
            finally:
                live_container.scheduler.pause()
                await live_container.events.aclose()

    app = FastAPI(
        title="ApplyOS API",
        version="0.1.0",
        description="Local-first autonomous job application control plane.",
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.container = eager_container

    cors_origins = [
        origin for origin in resolved_settings.cors_origins if origin in _ALLOWED_CORS_ORIGINS
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)

    app.include_router(vault.router, prefix=API_PREFIX)
    app.include_router(vault.qa_router, prefix=API_PREFIX)
    app.include_router(jobs.router, prefix=API_PREFIX)
    app.include_router(discovery.router, prefix=API_PREFIX)
    app.include_router(analytics.router, prefix=API_PREFIX)
    app.include_router(agent.router, prefix=API_PREFIX)
    app.include_router(stream.router, prefix=API_PREFIX)
    return app


def app_factory() -> FastAPI:
    """Uvicorn factory entry point: ``uvicorn apply_os.api.main:app_factory --factory``.

    Live adapters are opened lazily on ASGI startup and released on shutdown.
    Importing the production module here keeps the default ``create_app`` path
    and the offline unit suite free of database, browser, and scheduler imports.
    """
    from .production import build_production_container

    settings = get_settings()
    return create_app(
        settings=settings,
        container_factory=lambda: build_production_container(settings),
    )
