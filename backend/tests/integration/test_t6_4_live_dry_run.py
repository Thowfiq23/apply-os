"""Opt-in live T6.4 dry-run verification against public ATS postings.

Run from the repository root with ``RUN_INTEGRATION_TESTS=1``. The test seeds a
synthetic vault, creates three live Greenhouse/Lever jobs whose required fields
are fully deterministic, executes each in ``DRY_RUN``, verifies the PDF/trace/
audit/CRM/Storage artifacts, and finally proves the SuccessFactors sign-in gate
fails safely without filling credentials. Every row, Storage object, checkpoint,
and local artifact created by the test is deleted afterwards.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete, func, select, text

from apply_os.api.main import create_app
from apply_os.api.production import build_production_container
from apply_os.browser.adapters import PatchrightClient
from apply_os.browser.models import BrowserTier
from apply_os.browser.pruner import extract_dom_snapshot
from apply_os.config import Settings, get_settings
from apply_os.db.models import (
    ApplicationLog as ApplicationLogRow,
)
from apply_os.db.models import (
    AtsRateLimit as AtsRateLimitRow,
)
from apply_os.db.models import (
    ExperienceChunk as ExperienceChunkRow,
)
from apply_os.db.models import (
    JobCatalog,
    QAMemory,
    QuotaLedger,
    UserVault,
)
from apply_os.db.session import build_async_engine, build_session_factory
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    ExperienceCategory,
    JobStatus,
    ResumeTrack,
    RunMode,
)
from apply_os.domain.models import (
    BrowserTier as DomainBrowserTier,
)
from apply_os.resume.compiler import TypstResumeCompiler
from apply_os.resume.selector import select_resume_plan
from apply_os.storage import ArtifactStoreError
from tests.unit.domain_factories import make_job, make_vault

if TYPE_CHECKING:
    from uuid import UUID

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_INTEGRATION_ENABLED = os.environ.get("RUN_INTEGRATION_TESTS") == "1"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not _INTEGRATION_ENABLED,
        reason="set RUN_INTEGRATION_TESTS=1 to run the live T6.4 dry-run verification",
    ),
]

_SF_SIGNIN_URL = (
    "https://career012.successfactors.eu/career?company=C0001096615P&loginFlowRequired=true"
)
_SF_JOB_URL = (
    "https://career012.successfactors.eu/sfcareer/jobreqcareer?jobId=62509&company=C0001096615P"
)
_AVG_TOKEN_BUDGET = 1_500


@dataclass(frozen=True, slots=True)
class _Target:
    key: str
    company: str
    title: str
    ats_provider: AtsProvider
    domain_tag: DomainTag
    resume_track: ResumeTrack
    apply_url: str
    jd_text: str


_TARGETS: tuple[_Target, ...] = (
    _Target(
        key="scale",
        company="Scale AI",
        title="Applied AI Engineer",
        ats_provider=AtsProvider.GREENHOUSE,
        domain_tag=DomainTag.AI_ML_AGENTIC,
        resume_track=ResumeTrack.AI_ML_AGENTIC,
        apply_url="https://job-boards.greenhouse.io/embed/job_app?for=scaleai&token=4751059005",
        jd_text=(
            "Applied AI Engineer building evaluation, retrieval, and agentic systems "
            "with Python, LLM APIs, and production data pipelines."
        ),
    ),
    _Target(
        key="pigment",
        company="Pigment",
        title="Software Engineer (Compute)",
        ats_provider=AtsProvider.LEVER,
        domain_tag=DomainTag.SWE_BACKEND,
        resume_track=ResumeTrack.SWE_BACKEND,
        apply_url=("https://jobs.lever.co/pigment/87fc3651-cbb0-4236-8bc2-b3e86f238261/apply"),
        jd_text=(
            "Software Engineer on the compute platform: distributed systems, backend "
            "services, PostgreSQL, and reliable APIs."
        ),
    ),
    _Target(
        key="merkle",
        company="Merkle Science",
        title="Senior Data Engineer",
        ats_provider=AtsProvider.LEVER,
        domain_tag=DomainTag.DATA_ENGINEERING,
        resume_track=ResumeTrack.DATA_ENGINEERING,
        apply_url=(
            "https://jobs.lever.co/merklescience/4222e626-5be7-4c4d-a542-292a6a3a8f69/apply"
        ),
        jd_text=(
            "Data Engineer building batch and streaming pipelines, SQL warehouses, "
            "and blockchain analytics datasets."
        ),
    ),
)

_CHUNK_SPECS: tuple[tuple[str, str, tuple[str, ...], tuple[ResumeTrack, ...]], ...] = (
    (
        "ApplyOS deterministic application agent",
        (
            "Built a local-first agent that prunes ATS forms, fills identity fields "
            "deterministically, and blocks submission until a safety critic passes; "
            "measured 0 fabricated fields across replay fixtures."
        ),
        ("Python", "LangGraph", "FastAPI", "PostgreSQL"),
        (
            ResumeTrack.SWE_BACKEND,
            ResumeTrack.FULLSTACK,
            ResumeTrack.AI_ML_AGENTIC,
            ResumeTrack.DATA_ENGINEERING,
        ),
    ),
    (
        "Grounded retrieval evaluation harness",
        (
            "Evaluated a 384-dimension local embedding index over 1,200 chunk queries, "
            "tracking citation precision and recall for grounded answer generation."
        ),
        ("Python", "FastEmbed", "pgvector"),
        (ResumeTrack.AI_ML_AGENTIC, ResumeTrack.DATA_ENGINEERING),
    ),
    (
        "PostgreSQL API latency reduction",
        (
            "Reduced p95 API latency from 420 ms to 180 ms by adding composite indexes, "
            "query plans, and async connection pooling on a FastAPI service."
        ),
        ("Python", "FastAPI", "PostgreSQL", "SQLAlchemy"),
        (ResumeTrack.SWE_BACKEND, ResumeTrack.FULLSTACK),
    ),
    (
        "Streaming analytics pipeline",
        (
            "Built an idempotent batch and streaming pipeline that loaded 2.4 million "
            "daily events into a partitioned warehouse with schema checks."
        ),
        ("Python", "SQL", "Airflow", "dbt"),
        (ResumeTrack.DATA_ENGINEERING,),
    ),
)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def _table_counts(session_factory: Any) -> dict[str, int]:
    tables = (
        UserVault,
        ExperienceChunkRow,
        QAMemory,
        JobCatalog,
        ApplicationLogRow,
        QuotaLedger,
        AtsRateLimitRow,
    )
    counts: dict[str, int] = {}
    async with session_factory() as session:
        for table in tables:
            count = await session.scalar(select(func.count()).select_from(table))
            counts[table.__tablename__] = int(count or 0)
    return counts


def _snapshot_traces(trace_dir: Path) -> set[str]:
    trace_dir.mkdir(parents=True, exist_ok=True)
    return {path.name for path in trace_dir.glob("*.jsonl")}


async def _trace_snapshot(trace_dir: Path) -> set[str]:
    return await asyncio.to_thread(_snapshot_traces, trace_dir)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


async def _compile_expected_pdf(
    vault: Any,
    chunks: list[Any],
    track: ResumeTrack,
) -> Any:
    plan = select_resume_plan(vault, chunks, DomainTag(track.value), jd_text="")
    compiler = TypstResumeCompiler()
    return await asyncio.to_thread(compiler.compile, vault, plan, chunks)


def _assert_webp(path: Path) -> None:
    payload = path.read_bytes()
    assert payload[:4] == b"RIFF", f"{path.name} is not a RIFF container"
    assert payload[8:12] == b"WEBP", f"{path.name} is not WebP"


def _normalize_pdf_metadata(payload: bytes) -> bytes:
    """Ignore Typst's wall-clock timestamps and random document identifiers."""
    payload = re.sub(rb"D:\d{14}Z", b"D:<date>Z", payload)
    payload = re.sub(
        rb"<xmp:(ModifyDate|CreateDate)>[^<]+</xmp:\1>",
        rb"<xmp:\1><date></xmp:\1>",
        payload,
    )
    payload = re.sub(
        rb"<xmpMM:(InstanceID|DocumentID)>[^<]+</xmpMM:\1>",
        rb"<xmpMM:\1><id></xmpMM:\1>",
        payload,
    )
    return re.sub(rb"/ID\[\([^)]*\)\([^)]*\)\]", b"/ID[(<id>)(<id>)]", payload)


async def _assert_success_artifacts(
    *,
    settings: Settings,
    container: Any,
    vault: Any,
    chunks: list[Any],
    target: _Target,
    job: Any,
    outcome: Any,
    run_id: str,
    trace_records: list[dict[str, Any]],
) -> int:
    assert outcome.status is JobStatus.DRY_RUN_PASSED
    assert outcome.error_code is None
    assert outcome.resume_track_used == target.resume_track
    assert outcome.resume_variant_hash

    audit_path = Path(settings.resume_output_dir) / f"{run_id}_audit.json"
    screenshot_path = Path(settings.resume_output_dir) / f"{run_id}_final.webp"
    trace_path = Path(settings.trace_dir) / f"{run_id}.jsonl"
    assert audit_path.is_file(), f"missing audit artifact {audit_path.name}"
    assert screenshot_path.is_file(), f"missing screenshot artifact {screenshot_path.name}"
    assert trace_path.is_file(), f"missing trace artifact {trace_path.name}"
    _assert_webp(screenshot_path)

    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    assert audit["run_id"] == run_id
    assert audit["job_id"] == str(job.id)
    assert audit["run_mode"] == RunMode.DRY_RUN.value
    assert audit["ats_provider"] == target.ats_provider.value
    assert audit["resume_track"] == target.resume_track.value
    assert audit["submitted"] is False
    assert audit["dry_run_completed"] is True
    assert audit["error_code"] is None
    assert audit["planned_fills"], "the deterministic Tier-0 step planned no fields"
    assert audit["critic_report"]["passed"] is True
    assert all(
        "password" not in str(fill["field_id"]).casefold() for fill in audit["planned_fills"]
    )

    finalize_records = [record for record in trace_records if record["node"] == "finalize_log"]
    assert len(finalize_records) == 1
    finalize = finalize_records[0]
    assert finalize["run_id"] == run_id
    assert finalize["submitted"] is False
    assert finalize["dry_run_completed"] is True
    assert finalize["error_code"] is None
    assert finalize["resume_track"] == target.resume_track.value
    tokens = int(finalize["tokens"])
    assert tokens >= 0

    runs = await container.applications.list_runs(job.id)
    assert len(runs) == 1
    record = runs[0]
    assert record.outcome.value == "dry_run_passed"
    assert record.run_mode == RunMode.DRY_RUN.value
    assert record.resume_track == target.resume_track.value
    assert record.resume_variant_hash == outcome.resume_variant_hash
    assert record.total_tokens_used == tokens
    assert record.resume_storage_path
    assert record.screenshot_storage_path
    assert record.browser_tier_used == DomainBrowserTier.TIER_2_PATCHRIGHT.value

    compiled = await _compile_expected_pdf(vault, chunks, target.resume_track)
    assert compiled.resume_variant_hash == record.resume_variant_hash
    assert compiled.degree_legal_title == vault.profile_json.degree_legal_title
    assert vault.profile_json.degree_legal_title in compiled.rendered_typst_source
    pdf_path = (
        Path(settings.resume_output_dir)
        / f"{record.resume_variant_hash[:16]}_{target.resume_track.value}.pdf"
    )
    assert pdf_path.is_file(), f"missing compiled PDF {pdf_path.name}"
    pdf_bytes = pdf_path.read_bytes()
    assert pdf_bytes.startswith(b"%PDF-")
    assert _normalize_pdf_metadata(pdf_bytes) == _normalize_pdf_metadata(compiled.pdf_bytes)
    return tokens


async def _assert_crm_visibility(
    *,
    container: Any,
    settings: Settings,
    job: Any,
) -> None:
    app = create_app(container=container, settings=settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        listed = await client.get(
            "/api/v1/jobs",
            params={"company": job.company, "limit": 10},
        )
        assert listed.status_code == 200, listed.text
        assert str(job.id) in {row["id"] for row in listed.json()}

        detail = await client.get(f"/api/v1/jobs/{job.id}")
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert len(body["application_logs"]) == 1
        log = body["application_logs"][0]
        assert log["outcome"] == "dry_run_passed"
        assert log["resume_variant_hash"]
        assert body["resume_pdf_url"], "CRM did not return a signed PDF URL"
        assert body["screenshot_url"], "CRM did not return a signed screenshot URL"
        assert body["resume_pdf_url"].startswith("http")
        assert body["screenshot_url"].startswith("http")


async def _assert_sf_auth_gate() -> None:
    client = PatchrightClient(headless=True)
    try:
        job_snapshot = await client.goto(_SF_JOB_URL)
        assert "apply" in {
            field.label.casefold() for field in job_snapshot.fields if field.is_submit_button
        } or any(
            "apply" in field.field_id.casefold()
            for field in job_snapshot.fields
            if field.is_submit_button
        ), "SuccessFactors job page no longer exposes an Apply control"

        page = await client._page_or_raise()
        clicked = await page.evaluate(
            """() => {
              const control = Array.from(
                document.querySelectorAll('a, button, input[type=submit]')
              ).find(
                (element) =>
                  /^apply$/i.test((element.innerText || element.value || '').trim()) ||
                  /applybutton/i.test(element.id || '')
              );
              if (!control) return false;
              control.click();
              return true;
            }"""
        )
        assert clicked is True
        await page.wait_for_timeout(4_000)
        pages = client._context.pages
        target = pages[-1] if pages else page
        sign_in = extract_dom_snapshot(
            await target.content(),
            url=target.url,
            tier_used=BrowserTier.TIER_2_PATCHRIGHT,
        )
        assert "sign in" in sign_in.page_title.casefold()
        password_fields = [
            field
            for field in sign_in.fields
            if field.required
            and ("password" in field.label.casefold() or "password" in field.field_id.casefold())
        ]
        assert password_fields, "SuccessFactors apply flow did not reach a password gate"
    finally:
        await client.close()


async def test_live_t6_4_dry_run_and_successfactors_auth_gate() -> None:
    os.environ["PATCHRIGHT_HEADLESS"] = "true"
    get_settings.cache_clear()
    settings = Settings()
    if not settings.database_url.get_secret_value() or not (
        settings.database_direct_url.get_secret_value()
    ):
        pytest.skip("DATABASE_URL and DATABASE_DIRECT_URL are required")
    if not settings.supabase_url or not (settings.supabase_service_role_key.get_secret_value()):
        pytest.skip("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required")
    assert settings.default_run_mode is RunMode.DRY_RUN

    command.upgrade(Config(str(_BACKEND_ROOT / "alembic.ini")), "head")

    trace_dir = Path(settings.trace_dir)
    resume_dir = Path(settings.resume_output_dir)
    await asyncio.to_thread(trace_dir.mkdir, parents=True, exist_ok=True)
    await asyncio.to_thread(resume_dir.mkdir, parents=True, exist_ok=True)

    engine = build_async_engine(settings)
    session_factory = build_session_factory(engine)

    job_ids: list[UUID] = []
    chunk_ids: list[UUID] = []
    vault_id: UUID | None = None
    run_ids: list[str] = []
    local_paths: set[Path] = set()
    storage_errors: list[str] = []
    success_tokens: list[int] = []
    initial_local_files = {
        path.name
        for directory in (trace_dir, resume_dir)
        for path in directory.iterdir()
        if path.is_file()
    }

    try:
        counts = await _table_counts(session_factory)
        assert all(count == 0 for count in counts.values()), (
            f"live database must be empty before T6.4 seeding; found {counts}"
        )

        async with build_production_container(settings) as container:
            assert await container.vault.get_vault() is None

            vault = await container.vault.upsert_vault(make_vault())
            vault_id = vault.id
            chunks = []
            for title, content, tech_stack, track_tags in _CHUNK_SPECS:
                chunk = await container.vault.create_chunk(
                    category=ExperienceCategory.PROJECT,
                    title=title,
                    content=content,
                    tech_stack=tech_stack,
                    track_tags=track_tags,
                    metrics_json=[],
                )
                chunks.append(chunk)
                chunk_ids.append(chunk.id)

            jobs = []
            for target in _TARGETS:
                job = make_job(
                    external_hash=_sha256(target.apply_url),
                    source=target.ats_provider.value,
                    ats_provider=target.ats_provider,
                    company=target.company,
                    title=target.title,
                    domain_tag=target.domain_tag,
                    apply_url=target.apply_url,
                    jd_text=target.jd_text,
                    fit_score=82.0,
                    estimated_tokens=1_400,
                )
                created = await container.jobs.create_job(job)
                jobs.append(created)
                job_ids.append(created.id)

            for index, (target, job) in enumerate(zip(_TARGETS, jobs, strict=True)):
                before = await _trace_snapshot(trace_dir)
                outcome = await container.run_service.execute_job(
                    job,
                    run_mode=RunMode.DRY_RUN,
                )
                after = await _trace_snapshot(trace_dir)
                created_traces = after - before
                assert len(created_traces) == 1, (
                    f"{target.key}: expected exactly one trace, got {sorted(created_traces)}"
                )
                run_id = Path(next(iter(created_traces))).stem
                run_ids.append(run_id)
                trace_path = trace_dir / f"{run_id}.jsonl"
                trace_records = _read_jsonl(trace_path)
                tokens = await _assert_success_artifacts(
                    settings=settings,
                    container=container,
                    vault=vault,
                    chunks=chunks,
                    target=target,
                    job=job,
                    outcome=outcome,
                    run_id=run_id,
                    trace_records=trace_records,
                )
                success_tokens.append(tokens)
                local_paths.update(
                    {
                        resume_dir / f"{run_id}_audit.json",
                        resume_dir / f"{run_id}_final.webp",
                        trace_path,
                        resume_dir
                        / (f"{outcome.resume_variant_hash[:16]}_{target.resume_track.value}.pdf"),
                    }
                )
                await _assert_crm_visibility(
                    container=container,
                    settings=settings,
                    job=job,
                )
                runs = await container.applications.list_runs(job.id)
                assert runs[0].resume_storage_path
                assert runs[0].screenshot_storage_path
                if index < len(_TARGETS) - 1:
                    await asyncio.sleep(45 if target.ats_provider is AtsProvider.LEVER else 2)

            assert sum(success_tokens) / len(success_tokens) < _AVG_TOKEN_BUDGET, (
                f"average tokens per job {sum(success_tokens) / len(success_tokens):.1f} "
                f"exceeds {_AVG_TOKEN_BUDGET}"
            )

            await _assert_sf_auth_gate()

            sf_job = await container.jobs.create_job(
                make_job(
                    external_hash=_sha256(_SF_SIGNIN_URL),
                    source=AtsProvider.SUCCESSFACTORS.value,
                    ats_provider=AtsProvider.SUCCESSFACTORS,
                    company="Micro Systems Engineering (MSEI)",
                    title="Staff Software Development Engineer (auth-gated)",
                    domain_tag=DomainTag.SWE_BACKEND,
                    apply_url=_SF_SIGNIN_URL,
                    jd_text=(
                        "SuccessFactors external application gate: candidates must "
                        "sign in before the application form is reachable."
                    ),
                    fit_score=70.0,
                    estimated_tokens=1_400,
                )
            )
            job_ids.append(sf_job.id)

            before = await _trace_snapshot(trace_dir)
            sf_outcome = await container.run_service.execute_job(
                sf_job,
                run_mode=RunMode.DRY_RUN,
            )
            after = await _trace_snapshot(trace_dir)
            sf_traces = after - before
            assert len(sf_traces) == 1, f"SF safe-fail expected one trace, got {sorted(sf_traces)}"
            sf_run_id = Path(next(iter(sf_traces))).stem
            run_ids.append(sf_run_id)
            sf_trace_path = trace_dir / f"{sf_run_id}.jsonl"
            sf_records = _read_jsonl(sf_trace_path)
            sf_finalize = [record for record in sf_records if record["node"] == "finalize_log"]
            assert len(sf_finalize) == 1

            assert sf_outcome.status is JobStatus.FAILED
            assert sf_outcome.error_code is ApplyErrorCode.CRITIC_VALIDATION_FAILED
            assert sf_finalize[0]["submitted"] is False
            assert sf_finalize[0]["error_code"] == ApplyErrorCode.CRITIC_VALIDATION_FAILED.value

            sf_audit_path = resume_dir / f"{sf_run_id}_audit.json"
            sf_screenshot_path = resume_dir / f"{sf_run_id}_final.webp"
            assert sf_audit_path.is_file()
            assert sf_screenshot_path.is_file()
            _assert_webp(sf_screenshot_path)
            sf_audit = json.loads(sf_audit_path.read_text(encoding="utf-8"))
            assert sf_audit["submitted"] is False
            assert sf_audit["error_code"] == ApplyErrorCode.CRITIC_VALIDATION_FAILED.value
            assert all(
                "password" not in str(fill["field_id"]).casefold()
                for fill in sf_audit["planned_fills"]
            )
            assert sf_audit["critic_report"]["passed"] is False

            sf_runs = await container.applications.list_runs(sf_job.id)
            assert len(sf_runs) == 1
            assert sf_runs[0].outcome.value == "failed"
            assert sf_runs[0].resume_storage_path
            assert sf_runs[0].screenshot_storage_path
            local_paths.update(
                {
                    sf_audit_path,
                    sf_screenshot_path,
                    sf_trace_path,
                    resume_dir
                    / (
                        f"{sf_outcome.resume_variant_hash[:16]}_{ResumeTrack.SWE_BACKEND.value}.pdf"
                    ),
                }
            )

            app = create_app(container=container, settings=settings)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as client:
                detail = await client.get(f"/api/v1/jobs/{sf_job.id}")
                assert detail.status_code == 200, detail.text
                sf_body = detail.json()
                assert sf_body["application_logs"][0]["outcome"] == "failed"
                assert sf_body["resume_pdf_url"]
                assert sf_body["screenshot_url"]
    finally:
        async with session_factory() as session:
            archive_paths: list[str] = []
            if job_ids:
                rows = await session.execute(
                    select(
                        ApplicationLogRow.resume_storage_path,
                        ApplicationLogRow.screenshot_storage_path,
                    ).where(ApplicationLogRow.job_id.in_(job_ids))
                )
                archive_paths = [
                    path
                    for resume_path, screenshot_path in rows.all()
                    for path in (resume_path, screenshot_path)
                    if path
                ]
                await session.execute(
                    delete(ApplicationLogRow).where(ApplicationLogRow.job_id.in_(job_ids))
                )
                await session.execute(delete(JobCatalog).where(JobCatalog.id.in_(job_ids)))
                for job_id in job_ids:
                    for table in (
                        "checkpoint_writes",
                        "checkpoint_blobs",
                        "checkpoints",
                    ):
                        await session.execute(
                            text(f"DELETE FROM {table} WHERE thread_id LIKE :pattern"),
                            {"pattern": f"{job_id}_%"},
                        )
            if chunk_ids:
                await session.execute(
                    delete(ExperienceChunkRow).where(ExperienceChunkRow.id.in_(chunk_ids))
                )
            if vault_id is not None:
                await session.execute(delete(UserVault).where(UserVault.id == vault_id))
            await session.execute(delete(QAMemory))
            await session.execute(delete(QuotaLedger))
            await session.execute(delete(AtsRateLimitRow))
            await session.commit()
        if archive_paths:
            try:
                async with build_production_container(settings) as cleanup_container:
                    for path in sorted(set(archive_paths)):
                        try:
                            await cleanup_container.artifacts.delete_object(path)
                        except ArtifactStoreError as exc:
                            storage_errors.append(f"{Path(path).name}:{type(exc).__name__}")
            except Exception as exc:
                storage_errors.append(f"container:{type(exc).__name__}")
        for path in local_paths:
            path.unlink(missing_ok=True)
        for directory in (trace_dir, resume_dir):
            if directory.is_dir():
                for path in directory.iterdir():
                    if path.is_file() and path.name not in initial_local_files:
                        path.unlink(missing_ok=True)
        remaining = await _table_counts(session_factory)
        assert all(count == 0 for count in remaining.values()), (
            f"T6.4 cleanup left rows behind: {remaining}"
        )
        assert storage_errors == [], f"Storage cleanup failed: {storage_errors}"
        await engine.dispose()
