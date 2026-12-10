"""Live Supabase migration and LangGraph checkpointer integration test.

Skipped unless RUN_INTEGRATION_TESTS=1 and DATABASE_DIRECT_URL are provided.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from apply_os.config import Settings, get_settings
from apply_os.db.session import setup_checkpointer

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_INTEGRATION_ENABLED = os.environ.get("RUN_INTEGRATION_TESTS") == "1" and bool(
    os.environ.get("DATABASE_DIRECT_URL")
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not _INTEGRATION_ENABLED,
        reason="set RUN_INTEGRATION_TESTS=1 and DATABASE_DIRECT_URL to run live DB tests",
    ),
]


@pytest.mark.integration
async def test_live_alembic_upgrade_and_langgraph_checkpointer_setup() -> None:
    get_settings.cache_clear()
    settings = Settings()

    config = Config(str(_BACKEND_ROOT / "alembic.ini"))
    command.upgrade(config, "head")

    assert settings.langgraph_strict_msgpack is True
    await setup_checkpointer(settings)
