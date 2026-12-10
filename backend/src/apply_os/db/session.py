"""Async SQLAlchemy engine/session construction and LangGraph checkpoint bootstrap."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from apply_os.config import Settings

__all__ = [
    "build_async_engine",
    "build_session_factory",
    "create_langgraph_checkpointer",
    "get_db_session",
    "setup_checkpointer",
]


def _require_database_url(settings: Settings, *, direct: bool) -> str:
    value = settings.database_direct_url if direct else settings.database_url
    raw_url = value.get_secret_value()
    if not raw_url:
        variable = "DATABASE_DIRECT_URL" if direct else "DATABASE_URL"
        raise ValueError(f"{variable} must be configured")
    return raw_url


def _as_asyncpg_url(raw_url: str) -> URL:
    url = make_url(raw_url)
    if url.drivername in {"postgresql", "postgres", "postgresql+psycopg"}:
        url = url.set(drivername="postgresql+asyncpg")
    return url


def _uses_pgbouncer_transaction_pooler(url: URL) -> bool:
    host = (url.host or "").lower()
    return url.port == 6543 or host.endswith("pooler.supabase.com")


def _to_psycopg_conninfo(raw_url: str) -> str:
    url = make_url(raw_url)
    if url.drivername in {"postgres", "postgresql+asyncpg", "postgresql+psycopg"}:
        url = url.set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


def build_async_engine(settings: Settings) -> AsyncEngine:
    """Build an asyncpg engine with PgBouncer-safe prepared statements."""
    url = _as_asyncpg_url(_require_database_url(settings, direct=False))
    engine_options: dict[str, Any] = {"pool_pre_ping": True}
    if _uses_pgbouncer_transaction_pooler(url):
        engine_options["connect_args"] = {"statement_cache_size": 0}

    return create_async_engine(url.render_as_string(hide_password=False), **engine_options)


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


async def get_db_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped async session; callers own commit/rollback."""
    async with session_factory() as session:
        yield session


@asynccontextmanager
async def create_langgraph_checkpointer(
    settings: Settings,
) -> AsyncIterator[AsyncPostgresSaver]:
    """Open a direct psycopg connection and wrap it in AsyncPostgresSaver."""
    if settings.langgraph_strict_msgpack is not True:
        raise ValueError("LANGGRAPH_STRICT_MSGPACK must be true before creating a checkpointer")

    os.environ["LANGGRAPH_STRICT_MSGPACK"] = "true"

    conninfo = _to_psycopg_conninfo(_require_database_url(settings, direct=True))
    connection = await AsyncConnection.connect(
        conninfo,
        autocommit=True,
        row_factory=dict_row,
    )
    try:
        yield AsyncPostgresSaver(connection)
    finally:
        await connection.close()


async def setup_checkpointer(settings: Settings) -> None:
    """Create all LangGraph checkpoint tables if they do not already exist."""
    async with create_langgraph_checkpointer(settings) as checkpointer:
        await checkpointer.setup()
