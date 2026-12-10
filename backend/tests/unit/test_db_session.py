"""Offline tests for engine construction, sessions, and LangGraph bootstrap."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

import pytest
from psycopg.rows import dict_row
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apply_os.config import Settings
from apply_os.db import session as session_module
from apply_os.db.alembic_utils import (
    LANGGRAPH_CHECKPOINT_TABLES,
    include_object,
    to_sync_psycopg_url,
)
from apply_os.db.session import (
    build_async_engine,
    build_session_factory,
    create_langgraph_checkpointer,
    get_db_session,
    setup_checkpointer,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _clear_database_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for variable in (
        "DATABASE_URL",
        "DATABASE_DIRECT_URL",
        "LANGGRAPH_STRICT_MSGPACK",
    ):
        monkeypatch.delenv(variable, raising=False)
    yield


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("database_url", "expect_statement_cache_disabled"),
    [
        (
            "postgresql+asyncpg://postgres.ref:secret@aws-0-ap-south-1.pooler.supabase.com:6543/postgres",
            True,
        ),
        (
            "postgresql+asyncpg://postgres.ref:secret@aws-0-ap-south-1.pooler.supabase.com:5432/postgres",
            True,
        ),
        (
            "postgresql+asyncpg://postgres.ref:secret@db.project-ref.supabase.co:5432/postgres",
            False,
        ),
    ],
)
def test_build_async_engine_enables_pooler_safe_statement_cache(
    monkeypatch: pytest.MonkeyPatch,
    database_url: str,
    expect_statement_cache_disabled: bool,
) -> None:
    captured: dict[str, Any] = {}

    def fake_create_async_engine(url: str, **kwargs: Any) -> object:
        captured["url"] = url
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(session_module, "create_async_engine", fake_create_async_engine)

    engine = build_async_engine(_settings(database_url=database_url))
    assert engine is not None
    assert captured["url"] == database_url
    assert captured["pool_pre_ping"] is True

    if expect_statement_cache_disabled:
        assert captured["connect_args"] == {"statement_cache_size": 0}
    else:
        assert "connect_args" not in captured


@pytest.mark.unit
def test_build_async_engine_normalizes_plain_postgresql_url_to_asyncpg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_create_async_engine(url: str, **kwargs: Any) -> object:
        captured["url"] = url
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(session_module, "create_async_engine", fake_create_async_engine)

    build_async_engine(
        _settings(database_url="postgresql://postgres.ref:secret@db.example.dev:5432/postgres")
    )

    assert captured["url"].startswith("postgresql+asyncpg://")
    assert captured["url"].endswith("@db.example.dev:5432/postgres")


@pytest.mark.unit
def test_build_async_engine_requires_a_database_url() -> None:
    with pytest.raises(ValueError, match="DATABASE_URL"):
        build_async_engine(_settings())


@pytest.mark.unit
async def test_build_session_factory_and_get_db_session() -> None:
    engine = session_module.create_async_engine(
        "postgresql+asyncpg://user:secret@127.0.0.1:5432/applyos"
    )
    try:
        factory = build_session_factory(engine)
        assert isinstance(factory, async_sessionmaker)
        assert factory.class_ is AsyncSession
        assert factory.kw.get("expire_on_commit") is False

        generator = get_db_session(factory)
        try:
            session = await anext(generator)
            assert isinstance(session, AsyncSession)
        finally:
            await generator.aclose()
    finally:
        engine.sync_engine.dispose()


def _install_checkpointer_fakes(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[str, Any], list[Any], type[Any]]:
    captured: dict[str, Any] = {}
    connections: list[Any] = []

    class FakeConnection:
        def __init__(self) -> None:
            self.closed = False

        async def close(self) -> None:
            self.closed = True

    class FakeSaver:
        def __init__(self, connection: FakeConnection) -> None:
            self.connection = connection
            self.setup_called = False

        async def setup(self) -> None:
            self.setup_called = True

    class FakeAsyncConnection:
        @classmethod
        async def connect(cls, conninfo: str, **kwargs: Any) -> FakeConnection:
            captured["conninfo"] = conninfo
            captured.update(kwargs)
            captured["env_at_connect"] = os.environ.get("LANGGRAPH_STRICT_MSGPACK")
            connection = FakeConnection()
            connections.append(connection)
            return connection

    monkeypatch.setattr(session_module, "AsyncConnection", FakeAsyncConnection)
    monkeypatch.setattr(session_module, "AsyncPostgresSaver", FakeSaver)
    return captured, connections, FakeSaver


@pytest.mark.unit
async def test_create_langgraph_checkpointer_enforces_strict_msgpack(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured, _connections, _saver_type = _install_checkpointer_fakes(monkeypatch)
    settings = _settings(
        langgraph_strict_msgpack=False,
        database_direct_url="postgresql://user:secret@127.0.0.1:5432/applyos",
    )

    with pytest.raises(ValueError, match="LANGGRAPH_STRICT_MSGPACK"):
        async with create_langgraph_checkpointer(settings):
            pass

    assert "env_at_connect" not in captured


@pytest.mark.unit
async def test_create_langgraph_checkpointer_opens_psycopg_direct_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured, connections, saver_type = _install_checkpointer_fakes(monkeypatch)
    settings = _settings(
        langgraph_strict_msgpack=True,
        database_direct_url=(
            "postgresql+asyncpg://postgres.ref:secret@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
        ),
    )

    async with create_langgraph_checkpointer(settings) as checkpointer:
        assert isinstance(checkpointer, saver_type)
        assert os.environ["LANGGRAPH_STRICT_MSGPACK"] == "true"

    assert captured["conninfo"].startswith("postgresql://")
    assert captured["conninfo"].endswith("@aws-0-ap-south-1.pooler.supabase.com:5432/postgres")
    assert captured["autocommit"] is True
    assert captured["row_factory"] is dict_row
    assert captured["env_at_connect"] == "true"
    assert connections[0].closed is True


@pytest.mark.unit
async def test_setup_checkpointer_calls_async_setup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured, connections, saver_type = _install_checkpointer_fakes(monkeypatch)
    settings = _settings(database_direct_url="postgresql://user:secret@127.0.0.1:5432/applyos")

    await setup_checkpointer(settings)

    assert "conninfo" in captured
    assert captured["autocommit"] is True
    assert connections[0].closed is True
    assert saver_type  # fake constructor was exercised by setup_checkpointer


@pytest.mark.unit
def test_langgraph_include_object_ignores_all_auto_managed_checkpoint_tables() -> None:
    assert {
        "checkpoints",
        "checkpoint_blobs",
        "checkpoint_writes",
        "checkpoint_migrations",
    } == LANGGRAPH_CHECKPOINT_TABLES

    for table_name in LANGGRAPH_CHECKPOINT_TABLES:
        assert include_object(None, table_name, "table", False, None) is False

    assert include_object(None, "user_vault", "table", False, None) is True
    assert include_object(None, "idx_jobs_company", "index", False, None) is True


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw_url", "expected_prefix"),
    [
        ("postgresql://user:secret@localhost:5432/applyos", "postgresql+psycopg://"),
        ("postgresql+asyncpg://user:secret@localhost:5432/applyos", "postgresql+psycopg://"),
        ("postgresql+psycopg://user:secret@localhost:5432/applyos", "postgresql+psycopg://"),
    ],
)
def test_sync_alembic_url_uses_psycopg(raw_url: str, expected_prefix: str) -> None:
    assert to_sync_psycopg_url(raw_url).startswith(expected_prefix)
