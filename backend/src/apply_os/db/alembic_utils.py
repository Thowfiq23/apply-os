"""Helpers shared by Alembic configuration and offline tests."""

from __future__ import annotations

from sqlalchemy.engine import make_url

__all__ = ["LANGGRAPH_CHECKPOINT_TABLES", "include_object", "to_sync_psycopg_url"]

LANGGRAPH_CHECKPOINT_TABLES = frozenset(
    {
        "checkpoints",
        "checkpoint_blobs",
        "checkpoint_writes",
        "checkpoint_migrations",
    }
)


def include_object(
    _object: object,
    name: str | None,
    type_: str,
    _reflected: bool,
    _compare_to: object,
) -> bool:
    """Exclude LangGraph's auto-managed checkpoint tables from autogenerate."""
    return not (type_ == "table" and name in LANGGRAPH_CHECKPOINT_TABLES)


def to_sync_psycopg_url(database_url: str) -> str:
    """Convert a postgres URL to the synchronous psycopg driver used by Alembic."""
    url = make_url(database_url)
    if url.drivername in {"postgresql", "postgres", "postgresql+asyncpg"}:
        url = url.set(drivername="postgresql+psycopg")
    return url.render_as_string(hide_password=False)
