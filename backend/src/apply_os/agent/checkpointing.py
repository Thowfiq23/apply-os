"""LangGraph checkpoint factories that never collide with Patchright on Windows.

Windows ``ProactorEventLoop`` is required by Patchright but rejected by psycopg's
async connection. The default graph build therefore injects ``InMemorySaver`` in
tests, while production can use the async saver on POSIX or this thread-backed
sync saver on Windows.
"""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    RunnableConfig,
)
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.engine import make_url

from apply_os.db.session import create_langgraph_checkpointer

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from apply_os.config import Settings

__all__ = [
    "ThreadedPostgresCheckpointer",
    "build_postgres_checkpointer",
    "build_unit_checkpointer",
    "configure_strict_msgpack",
    "open_thread_backed_postgres_checkpointer",
    "use_thread_backed_checkpointer",
]

_STRICT_MSGPACK_ENV = "LANGGRAPH_STRICT_MSGPACK"


def configure_strict_msgpack(settings: Settings | None = None) -> None:
    """Enforce strict checkpoint serialization before any saver is constructed."""
    if settings is not None and settings.langgraph_strict_msgpack is not True:
        raise ValueError("LANGGRAPH_STRICT_MSGPACK must be true before creating a checkpointer")
    os.environ[_STRICT_MSGPACK_ENV] = "true"


def build_unit_checkpointer() -> InMemorySaver:
    """Offline default used by unit tests and local dry runs."""
    configure_strict_msgpack()
    return InMemorySaver()


def use_thread_backed_checkpointer(platform: str | None = None) -> bool:
    """Select the sync-saver bridge on Windows Proactor event loops."""
    return (platform if platform is not None else sys.platform).startswith("win")


class ThreadedPostgresCheckpointer(BaseCheckpointSaver[Any]):
    """Delegate blocking psycopg calls to worker threads under one lock.

    The wrapped saver uses a synchronous psycopg connection, so no async
    psycopg driver ever touches the Windows ``ProactorEventLoop``.
    """

    def __init__(self, sync_saver: BaseCheckpointSaver[Any]) -> None:
        super().__init__()
        self._sync_saver = sync_saver
        self._lock = asyncio.Lock()

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        async with self._lock:
            return await asyncio.to_thread(self._sync_saver.get_tuple, config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,  # noqa: A002 - LangGraph protocol name
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        async with self._lock:
            rows = await asyncio.to_thread(
                lambda: list(
                    self._sync_saver.list(
                        config,
                        filter=filter,
                        before=before,
                        limit=limit,
                    )
                )
            )
        for row in rows:
            yield row

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        async with self._lock:
            return await asyncio.to_thread(
                self._sync_saver.put,
                config,
                checkpoint,
                metadata,
                new_versions,
            )

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        async with self._lock:
            await asyncio.to_thread(
                self._sync_saver.put_writes,
                config,
                writes,
                task_id,
                task_path,
            )

    async def adelete_thread(self, thread_id: str) -> None:
        async with self._lock:
            await asyncio.to_thread(self._sync_saver.delete_thread, thread_id)


def _direct_conninfo(settings: Settings) -> str:
    raw = settings.database_direct_url.get_secret_value()
    if not raw:
        raise ValueError("DATABASE_DIRECT_URL must be configured")
    url = make_url(raw)
    if url.drivername in {"postgres", "postgresql+asyncpg", "postgresql+psycopg"}:
        url = url.set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


@asynccontextmanager
async def open_thread_backed_postgres_checkpointer(
    conninfo: str,
) -> AsyncIterator[ThreadedPostgresCheckpointer]:
    """Open the synchronous Postgres saver and expose only async methods."""
    from langgraph.checkpoint.postgres import PostgresSaver

    context = PostgresSaver.from_conn_string(conninfo)
    sync_saver = await asyncio.to_thread(context.__enter__)
    try:
        await asyncio.to_thread(sync_saver.setup)
        yield ThreadedPostgresCheckpointer(sync_saver)
    finally:
        await asyncio.to_thread(context.__exit__, None, None, None)


@asynccontextmanager
async def build_postgres_checkpointer(
    settings: Settings,
) -> AsyncIterator[BaseCheckpointSaver[Any]]:
    """Return the Windows-safe or native async Postgres checkpointer."""
    configure_strict_msgpack(settings)

    if use_thread_backed_checkpointer():
        async with open_thread_backed_postgres_checkpointer(_direct_conninfo(settings)) as saver:
            yield saver
        return

    async with create_langgraph_checkpointer(settings) as saver:
        yield saver
