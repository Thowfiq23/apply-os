"""Opt-in live verification of the production container wiring.

Run with ``RUN_INTEGRATION_TESTS=1`` from the repository root so ``.env`` is
loaded. The test opens the real SQLAlchemy engine, the Windows-safe LangGraph
checkpointer, and the Supabase Storage client, exercises the FastAPI routes and
repository adapters against live Supabase, then deletes every row and storage
object it created. Quota state is restored when a previous row existed.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete

from apply_os.api.main import create_app
from apply_os.api.production import (
    SessionScopedJobStore,
    SessionScopedQuotaStore,
    build_production_container,
)
from apply_os.config import Settings, get_settings
from apply_os.db.application_repo import ApplicationRunRecord
from apply_os.db.models import (
    ApplicationLog as ApplicationLogRow,
)
from apply_os.db.models import (
    JobCatalog,
)
from apply_os.db.models import (
    QuotaLedger as QuotaLedgerRow,
)
from apply_os.db.session import build_async_engine, build_session_factory
from apply_os.domain.models import LlmProvider, ModelTier
from apply_os.llm.quota_ledger import QuotaBucketState
from tests.unit.domain_factories import make_job

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_INTEGRATION_ENABLED = os.environ.get("RUN_INTEGRATION_TESTS") == "1"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not _INTEGRATION_ENABLED,
        reason="set RUN_INTEGRATION_TESTS=1 to run live production-wiring tests",
    ),
]

_NOW = datetime.now(UTC)


def _webp() -> bytes:
    return b"RIFF" + (16).to_bytes(4, "little") + b"WEBP" + b"VP8 " + b"\x00" * 8


def _bucket() -> QuotaBucketState:
    return QuotaBucketState(
        provider=LlmProvider.GROQ,
        model_tier=ModelTier.VISION,
        daily_budget_tokens=1_234,
        tokens_used_today=7,
        resets_at=_NOW,
        updated_at=_NOW,
    )


def _run_record(job_id: UUID) -> ApplicationRunRecord:
    return ApplicationRunRecord(
        job_id=job_id,
        run_mode="DRY_RUN",
        browser_tier_used="TIER_2_PATCHRIGHT",
        resume_track="swe_backend",
        resume_variant_hash="a" * 64,
        outcome="dry_run_passed",
        applied_at=_NOW,
    )


async def test_live_production_container_api_repositories_and_storage() -> None:
    get_settings.cache_clear()
    settings = Settings()
    if not settings.database_url.get_secret_value() or not (
        settings.database_direct_url.get_secret_value()
    ):
        pytest.skip("DATABASE_URL and DATABASE_DIRECT_URL are required")
    if not settings.supabase_url or not (settings.supabase_service_role_key.get_secret_value()):
        pytest.skip("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required")

    command.upgrade(Config(str(_BACKEND_ROOT / "alembic.ini")), "head")

    engine = build_async_engine(settings)
    session_factory = build_session_factory(engine)
    token = uuid4().hex
    job = make_job(
        external_hash=token * 2,
        company=f"ApplyOS Wiring {token}",
        apply_url=f"https://example.com/itest/{token}",
    )
    run_id = f"itest-{token}"
    previous_quota: QuotaBucketState | None = None
    quota_written = False
    created_job_id: UUID | None = None
    record_id: UUID | None = None
    try:
        async with build_production_container(settings) as container:
            created = await container.jobs.create_job(job)
            created_job_id = created.id

            app = create_app(container=container, settings=settings)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as client:
                status = await client.get("/api/v1/agent/status")
                assert status.status_code == 200, status.text
                body = status.json()
                assert body["daily_submits_cap"] == settings.max_daily_applications
                assert body["run_mode"] == settings.default_run_mode.value
                assert isinstance(body["quota_summary"], list)

                listed = await client.get(
                    "/api/v1/jobs",
                    params={"company": token, "limit": 10},
                )
                assert listed.status_code == 200, listed.text
                ids = {row["id"] for row in listed.json()}
                assert str(created.id) in ids

            record = await container.applications.record_run(_run_record(created.id))
            record_id = record.id
            runs = await container.applications.list_runs(created.id)
            assert [run.id for run in runs] == [record.id]
            assert runs[0].outcome.value == "dry_run_passed"

            previous_quota = await container.quota_store.get(
                LlmProvider.GROQ,
                ModelTier.VISION,
            )
            await container.quota_store.upsert(_bucket())
            quota_written = True
            fetched = await container.quota_store.get(
                LlmProvider.GROQ,
                ModelTier.VISION,
            )
            assert fetched is not None
            assert fetched.daily_budget_tokens == 1_234
            assert fetched.tokens_used_today == 7

            screenshot_ref = await container.artifacts.upload_screenshot(
                run_id=run_id,
                webp_bytes=_webp(),
            )
            assert screenshot_ref.path == f"runs/{run_id}/final.webp"
            signed_url = await container.artifacts.create_signed_url(
                screenshot_ref.path,
            )
            assert signed_url.startswith("http")
            await container.artifacts.delete_object(screenshot_ref.path)
    finally:
        if previous_quota is not None:
            await SessionScopedQuotaStore(session_factory).upsert(previous_quota)
        async with session_factory() as session:
            if quota_written and previous_quota is None:
                await session.execute(
                    delete(QuotaLedgerRow).where(
                        QuotaLedgerRow.provider == LlmProvider.GROQ.value,
                        QuotaLedgerRow.model_tier == ModelTier.VISION.value,
                    )
                )
            if record_id is not None:
                await session.execute(
                    delete(ApplicationLogRow).where(ApplicationLogRow.id == record_id)
                )
            if created_job_id is not None:
                await session.execute(
                    delete(ApplicationLogRow).where(ApplicationLogRow.job_id == created_job_id)
                )
                await session.execute(delete(JobCatalog).where(JobCatalog.id == created_job_id))
            await session.commit()
        if created_job_id is not None:
            assert await SessionScopedJobStore(session_factory).get_job(created_job_id) is None
        await engine.dispose()
