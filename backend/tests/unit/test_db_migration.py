"""Offline smoke test for the initial Alembic revision module."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_MIGRATION_PATH = _BACKEND_ROOT / "migrations" / "versions" / "0001_initial_schema.py"


def _load_initial_migration() -> ModuleType:
    assert _MIGRATION_PATH.is_file()
    spec = importlib.util.spec_from_file_location("applyos_initial_migration", _MIGRATION_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.unit
def test_initial_migration_imports_and_exposes_valid_callables() -> None:
    module = _load_initial_migration()

    assert module.revision == "0001"
    assert module.down_revision is None
    assert callable(module.upgrade)
    assert callable(module.downgrade)


@pytest.mark.unit
def test_initial_migration_declares_all_seven_tables_and_indexes() -> None:
    module = _load_initial_migration()
    source = _MIGRATION_PATH.read_text(encoding="utf-8")

    for table_name in (
        "user_vault",
        "experience_chunks",
        "qa_memory",
        "jobs_catalog",
        "application_logs",
        "quota_ledger",
        "ats_rate_limits",
    ):
        assert f'"{table_name}"' in source

    for index_name in (
        "idx_experience_chunks_embedding",
        "idx_experience_chunks_tracks",
        "idx_qa_memory_embedding",
        "idx_jobs_queue_pull",
        "idx_jobs_company",
        "idx_jobs_domain",
        "idx_jobs_ats",
        "idx_jobs_tsv",
        "idx_jobs_embedding",
        "idx_app_logs_job_id",
        "idx_app_logs_resume_track",
    ):
        assert index_name in source

    assert "CREATE EXTENSION IF NOT EXISTS" in source
    assert callable(module.upgrade)
