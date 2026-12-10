"""Offline tests for point-in-time checkpoint selection and thread delegation."""

from __future__ import annotations

import os
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from apply_os.agent import (
    ThreadedPostgresCheckpointer,
    build_unit_checkpointer,
    configure_strict_msgpack,
    use_thread_backed_checkpointer,
)


class _FakeSyncSaver:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def get_tuple(self, config: dict[str, Any]) -> None:
        self.calls.append(("get_tuple", config))
        return None

    def list(
        self,
        config: dict[str, Any] | None,
        *,
        filter: dict[str, Any] | None = None,  # noqa: A002 - mirrors LangGraph saver API
        before: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> list[tuple[Any, ...]]:
        self.calls.append(("list", config, filter, before, limit))
        return []

    def put(
        self,
        config: dict[str, Any],
        checkpoint: dict[str, Any],
        metadata: dict[str, Any],
        new_versions: dict[str, Any],
    ) -> dict[str, Any]:
        self.calls.append(("put", config, checkpoint, metadata, new_versions))
        return config

    def put_writes(
        self,
        config: dict[str, Any],
        writes: list[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self.calls.append(("put_writes", config, writes, task_id, task_path))

    def delete_thread(self, thread_id: str) -> None:
        self.calls.append(("delete_thread", thread_id))


def test_windows_proactor_checkpointing_uses_thread_backed_saver() -> None:
    assert use_thread_backed_checkpointer("win32") is True
    assert use_thread_backed_checkpointer("linux") is False
    assert use_thread_backed_checkpointer("darwin") is False


def test_unit_checkpointer_enables_strict_msgpack(monkeypatch) -> None:
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "false")

    saver = build_unit_checkpointer()

    assert isinstance(saver, InMemorySaver)
    assert os.environ["LANGGRAPH_STRICT_MSGPACK"] == "true"

    configure_strict_msgpack()
    assert os.environ["LANGGRAPH_STRICT_MSGPACK"] == "true"


async def test_thread_backed_checkpointer_delegates_every_async_call() -> None:
    sync_saver = _FakeSyncSaver()
    wrapper = ThreadedPostgresCheckpointer(sync_saver)  # type: ignore[arg-type]
    config: dict[str, Any] = {"configurable": {"thread_id": "thread-1"}}

    assert await wrapper.aget_tuple(config) is None
    assert await wrapper.aput(config, {}, {}, {}) == config
    await wrapper.aput_writes(config, [("channel", 1)], "task-1")
    rows = [row async for row in wrapper.alist(config, limit=5)]
    await wrapper.adelete_thread("thread-1")

    assert rows == []
    assert sync_saver.calls == [
        ("get_tuple", config),
        ("put", config, {}, {}, {}),
        ("put_writes", config, [("channel", 1)], "task-1", ""),
        ("list", config, None, None, 5),
        ("delete_thread", "thread-1"),
    ]
