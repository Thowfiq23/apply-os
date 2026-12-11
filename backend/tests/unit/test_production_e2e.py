"""Offline end-to-end test of the production wiring boundary.

The test drives the real FastAPI routes, the real ``ApplicationRunService``,
``PerRunAgentRunner``, and six-node LangGraph against an allowlisted ATS
fixture served by ``LocalAtsReplayServer``. Only the SQLAlchemy repositories and
Supabase Storage are replaced by their in-memory doubles; the SSE translation,
trace JSONL sink, audit artifacts, and application log writer are the same code
paths used in production.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from apply_os.agent import CreativeAnswer
from apply_os.agent.runtime import (
    AgentRuntime,
    QAMemoryMatch,
    ResumeArtifact,
    TraceSink,
)
from apply_os.agent.service import ApplicationRunService
from apply_os.api.deps import AgentSession, ApiContainer
from apply_os.api.main import create_app
from apply_os.api.memory import (
    InMemoryDiscoveryTrigger,
    InMemoryJobApiStore,
    InMemoryVaultStore,
)
from apply_os.api.production import (
    DirectoryTraceSink,
    LedgerQuotaProbe,
    PerRunAgentRunner,
    SseRunController,
    SseTraceSink,
)
from apply_os.api.sse import EventBus, ServerEvent, SseEventName
from apply_os.browser.adapters import (
    BrowserLadderRouter,
    BrowserSession,
    FixtureBrowserSession,
)
from apply_os.browser.replay import LocalAtsReplayServer
from apply_os.config import Settings
from apply_os.db.application_repo import InMemoryApplicationLogStore
from apply_os.domain.models import (
    CodingProfile,
    DomainTag,
    JobStatus,
    LlmProvider,
    MajorDropdownPriority,
    ModelTier,
    PreferencesJson,
    ProfileJson,
    ProfileLinks,
    ResumeTrack,
    RunMode,
    UserVaultModel,
)
from apply_os.llm.quota_ledger import InMemoryQuotaStore, QuotaBucketState, QuotaLedger
from apply_os.storage import InMemoryArtifactStore
from tests.unit.api_factories import FakeScheduler, RecordingResumeCompiler, make_chunk
from tests.unit.domain_factories import make_job

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from uuid import UUID

    from apply_os.db.jobs_repo import JobQueueStore
    from apply_os.domain.models import ExperienceChunkModel
    from apply_os.llm.router import LLMRequest

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ats"
_FIXED_NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
_EMAIL = "ada@example.com"
_PHONE = "+91 99999 00000"
_FULL_NAME = "Ada Lovelace"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        trace_dir=tmp_path / "traces",
        resume_output_dir=tmp_path / "resumes",
        screenshot_dir=tmp_path / "screenshots",
    )


def _vault() -> UserVaultModel:
    return UserVaultModel(
        full_name=_FULL_NAME,
        email=_EMAIL,
        phone=_PHONE,
        location_city="Bengaluru",
        location_country="India",
        profile_json=ProfileJson(
            degree_legal_title="B.Tech in Artificial Intelligence and Data Science",
            degree_level="B.Tech",
            institution="Anna University",
            cgpa=8.7,
            cgpa_scale=10.0,
            expected_graduation_year=2027,
            is_current_student=True,
            available_for_full_time_now=True,
            notice_period_days=0,
            requires_sponsorship=False,
            work_authorized_countries=["India"],
            links=ProfileLinks(
                github="https://github.com/ada",
                linkedin="https://linkedin.com/in/ada",
            ),
            coding_profiles=[CodingProfile(platform="LeetCode", handle="ada", rating=1900)],
            major_dropdown_priority=MajorDropdownPriority(
                ai_data=[
                    "Artificial Intelligence and Data Science",
                    "Computer Science and Engineering",
                ],
                cse_swe=[
                    "Artificial Intelligence and Data Science",
                    "Computer Science and Engineering",
                ],
            ),
            track_coursework={track: ["Data Structures", "Databases"] for track in ResumeTrack},
            track_skill_order={track: ["Python", "SQL"] for track in ResumeTrack},
            skills_by_category={"languages": ["Python", "SQL"]},
        ),
        preferences_json=PreferencesJson(
            target_domains=[DomainTag.SWE_BACKEND],
            min_ctc_lpa=6.0,
            max_yoe_required=2,
            accepted_degree_patterns=["B.Tech"],
            rejected_degree_patterns=[],
            blocked_companies=[],
            preferred_locations=["Bengaluru"],
            remote_ok=True,
            min_fit_score=50.0,
        ),
        base_typst_template="= Resume",
    )


class _FixtureResumeService:
    """Write a valid minimal PDF without invoking Typst or Jinja2."""

    async def tailor(
        self,
        *,
        vault: UserVaultModel,
        track: ResumeTrack,
        chunks: Sequence[ExperienceChunkModel],
        output_dir: Path,
        jd_text: str = "",
    ) -> ResumeArtifact:
        digest = hashlib.sha256(f"{track.value}:{vault.full_name}".encode()).hexdigest()
        path = Path(output_dir) / f"{digest[:16]}_{track.value}.pdf"
        path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(path.write_bytes, b"%PDF-1.4\nApplyOS fixture resume\n")
        return ResumeArtifact(
            resume_track=track,
            resume_variant_hash=digest,
            pdf_path=str(path),
            resume_text=vault.profile_json.degree_legal_title,
            selected_chunk_ids=[chunk.id for chunk in chunks[:1]],
        )


class _NoQACache:
    async def lookup(
        self,
        *,
        question: str,
        track: ResumeTrack,
        min_similarity: float = 0.90,
    ) -> QAMemoryMatch | None:
        del question, track, min_similarity
        return None


class _FixtureLLM:
    def __init__(self, chunk_id: UUID) -> None:
        self._chunk_id = chunk_id

    async def complete_json(
        self,
        request: LLMRequest,
        response_model: type[Any],
    ) -> Any:
        del request
        answer = CreativeAnswer(
            angle="Grounded backend impact",
            answer="I build deterministic backend services grounded in verified project work.",
            cited_chunk_ids=[self._chunk_id],
            confidence=0.94,
        )
        return response_model.model_validate(answer.model_dump())


class _AlwaysAvailableQuotaProbe:
    async def can_spend(self, *, is_critical: bool = False) -> bool:
        del is_critical
        return True


class _RecordingTraceSink:
    """Capture trace documents after delegating to the production sink."""

    def __init__(self, inner: TraceSink) -> None:
        self._inner = inner
        self.records: list[dict[str, Any]] = []

    async def write(self, record: Mapping[str, Any]) -> None:
        stored = dict(record)
        self.records.append(stored)
        await self._inner.write(stored)


def _quota_bucket() -> QuotaBucketState:
    return QuotaBucketState(
        provider=LlmProvider.GROQ,
        model_tier=ModelTier.SMALL,
        daily_budget_tokens=10_000,
        tokens_used_today=1_250,
        resets_at=_FIXED_NOW,
        updated_at=_FIXED_NOW,
    )


def _clock() -> datetime:
    return _FIXED_NOW


def _drain(queue: asyncio.Queue[ServerEvent | None]) -> list[ServerEvent]:
    events: list[ServerEvent] = []
    while True:
        try:
            item = queue.get_nowait()
        except asyncio.QueueEmpty:
            break
        if item is not None:
            events.append(item)
    return events


def _named(events: Sequence[ServerEvent], name: SseEventName) -> list[ServerEvent]:
    return [event for event in events if event.event is name]


@pytest.mark.unit
async def test_fastapi_to_graph_hitl_resume_sse_and_audit_artifacts(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    clock = _clock
    fixtures_dir = _FIXTURES
    server = LocalAtsReplayServer(fixtures_dir, fixture_names=("greenhouse_standard.html",))
    with server:
        apply_url = server.url_for("greenhouse_standard.html")
        job = make_job(
            apply_url=apply_url,
            status=JobStatus.QUEUED,
            company="Fixture Labs",
            langgraph_thread_id=None,
        )
        chunk = make_chunk(track_tags=(ResumeTrack.SWE_BACKEND,))
        runs_store = InMemoryApplicationLogStore()
        jobs_store = InMemoryJobApiStore(
            logs=runs_store,
            jobs=[job],
            clock=clock,
        )
        vault_store = InMemoryVaultStore(
            vault=_vault(),
            chunks=[chunk],
            clock=clock,
        )
        artifacts = InMemoryArtifactStore()
        quota_store = InMemoryQuotaStore([_quota_bucket()])
        events = EventBus()
        trace_sink = _RecordingTraceSink(
            SseTraceSink(
                DirectoryTraceSink(Path(settings.trace_dir)),
                events,
                clock=clock,
            )
        )
        artifact_dir = tmp_path / "run_artifacts"
        fixture_html = (fixtures_dir / "greenhouse_standard.html").read_text(encoding="utf-8")
        sessions: list[FixtureBrowserSession] = []

        def _session_factory() -> FixtureBrowserSession:
            session = FixtureBrowserSession(fixture_html, url=apply_url)
            sessions.append(session)
            return session

        async def runtime_factory(browser: BrowserSession) -> AgentRuntime:
            vault = await vault_store.get_vault()
            assert vault is not None
            return AgentRuntime(
                vault=vault,
                chunks=await vault_store.list_chunks(active_only=True),
                resume_service=_FixtureResumeService(),
                qa_cache=_NoQACache(),
                llm=_FixtureLLM(chunk.id),
                quota_probe=_AlwaysAvailableQuotaProbe(),
                browser=browser,
                trace_sink=trace_sink,
                artifact_dir=artifact_dir,
                clock=clock,
            )

        router = BrowserLadderRouter(
            tier1_factory=_session_factory,
            tier2_factory=_session_factory,
        )
        runner = PerRunAgentRunner(
            runtime_factory=runtime_factory,
            browser_router=router,
            job_loader=jobs_store.get_job,
            checkpointer=InMemorySaver(),
            clock=clock,
        )
        service = ApplicationRunService(
            runner=runner,
            job_store=cast("JobQueueStore", jobs_store),
            artifact_store=artifacts,
            application_logs=runs_store,
            clock=clock,
        )
        controller = SseRunController(
            service=service,
            events=events,
            quota_store=quota_store,
            ceiling_ratio=settings.quota_normal_ceiling_ratio,
            run_source=runner,
            job_loader=jobs_store.get_job,
            clock=clock,
        )
        container = ApiContainer(
            vault=vault_store,
            jobs=jobs_store,
            applications=runs_store,
            quota_store=quota_store,
            quota_ledger=QuotaLedger(quota_store, settings, clock=clock),
            artifacts=artifacts,
            resume_compiler=RecordingResumeCompiler(),
            run_service=controller,
            discovery=InMemoryDiscoveryTrigger(),
            scheduler=FakeScheduler(),
            events=events,
            agent=AgentSession(run_mode=RunMode.CO_PILOT),
            clock=clock,
            daily_submits_cap=settings.max_daily_applications,
        )
        app = create_app(container=container, settings=settings)
        queue = await events.subscribe()
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client:
                started = await client.post(f"/api/v1/agent/jobs/{job.id}/run")
                assert started.status_code == 200, started.text
                paused = started.json()
                assert paused["status"] == JobStatus.NEEDS_HITL.value
                assert paused["langgraph_thread_id"]
                assert paused["resume_track_used"] == ResumeTrack.SWE_BACKEND.value

                pause_events = _drain(queue)
                hitl_events = _named(pause_events, SseEventName.AGENT_HITL_REQUIRED)
                assert len(hitl_events) == 1
                hitl_payload = hitl_events[0].data
                assert set(hitl_payload) == {
                    "run_id",
                    "job_id",
                    "company",
                    "reason",
                    "payload",
                }
                assert hitl_payload["reason"] == "CO_PILOT_SUBMIT_APPROVAL"
                assert hitl_payload["job_id"] == str(job.id)
                assert _named(pause_events, SseEventName.QUOTA_UPDATED)

                queued = await jobs_store.get_job(job.id)
                assert queued is not None
                assert queued.status is JobStatus.NEEDS_HITL

                resumed = await client.post(
                    f"/api/v1/agent/jobs/{job.id}/resume",
                    json={"decision": "approve"},
                )
                assert resumed.status_code == 200, resumed.text
                completed = resumed.json()
                assert completed["status"] == JobStatus.APPLIED.value
                assert completed["resume_variant_hash"]
                assert sessions
                assert all(session.closed for session in sessions)

            completion_events = _drain(queue)
        finally:
            await events.unsubscribe(queue)

    steps = _named(completion_events, SseEventName.AGENT_STEP)
    assert steps
    step_payload = steps[-1].data
    assert set(step_payload) == {
        "run_id",
        "job_id",
        "node",
        "browser_tier",
        "resume_track",
        "message",
        "timestamp",
    }
    assert step_payload["node"] == "finalize_log"
    assert step_payload["resume_track"] == ResumeTrack.SWE_BACKEND.value

    field_events = _named(completion_events, SseEventName.AGENT_FIELD_FILLED)
    assert len(field_events) == 1
    field_payload = field_events[0].data
    assert set(field_payload) == {
        "run_id",
        "job_id",
        "field_label",
        "tier_used",
        "confidence",
        "cache_hit",
    }
    assert field_payload["field_label"] == "Why do you want to join?"
    assert field_payload["tier_used"] == 2
    assert field_payload["cache_hit"] is False
    assert 0.0 <= float(cast("float", field_payload["confidence"])) <= 1.0

    completed_events = _named(completion_events, SseEventName.JOB_COMPLETED)
    assert len(completed_events) == 1
    completed_payload = completed_events[0].data
    assert set(completed_payload) == {
        "run_id",
        "job_id",
        "status",
        "resume_track",
        "outcome",
        "total_tokens_used",
        "duration_ms",
    }
    assert completed_payload["status"] == JobStatus.APPLIED.value
    assert completed_payload["outcome"] == "applied"
    assert completed_payload["duration_ms"] >= 0
    assert _named(completion_events, SseEventName.QUOTA_UPDATED)

    records = await runs_store.list_runs(job.id)
    assert len(records) == 1
    record = records[0]
    assert record.outcome.value == "applied"
    assert record.resume_storage_path is not None
    assert record.screenshot_storage_path is not None
    assert artifacts.get(record.resume_storage_path) is not None
    assert artifacts.get(record.screenshot_storage_path) is not None
    assert record.qa_transcript[0].field_label == "Why do you want to join?"

    final_job = await jobs_store.get_job(job.id)
    assert final_job is not None
    assert final_job.status is JobStatus.APPLIED
    assert final_job.last_error_code is None

    run_id = str(completed_payload["run_id"])
    assert trace_sink.records
    assert all(record["run_id"] == run_id for record in trace_sink.records)
    trace_path = Path(settings.trace_dir) / f"{run_id}.jsonl"
    assert trace_path.is_file()
    trace_lines = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert trace_lines
    assert trace_lines[-1]["node"] == "finalize_log"

    audit_path = artifact_dir / f"{run_id}_audit.json"
    screenshot_path = artifact_dir / f"{run_id}_final.webp"
    assert audit_path.is_file()
    assert screenshot_path.is_file()
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    assert audit["submitted"] is True
    assert audit["critic_report"]["passed"] is True
    assert audit["critic_report"]["violations"] == []

    for event in [*pause_events, *completion_events]:
        frame = event.to_sse()
        json.loads(frame["data"])
        serialized = json.dumps(event.data, sort_keys=True)
        assert _EMAIL not in serialized
        assert _PHONE not in serialized
        assert _FULL_NAME not in serialized

    trace_text = json.dumps(trace_lines, sort_keys=True)
    assert _EMAIL not in trace_text
    assert _PHONE not in trace_text
    assert _FULL_NAME not in trace_text


@pytest.mark.unit
async def test_quota_probe_checks_every_model_tier_before_pausing() -> None:
    calls: list[tuple[LlmProvider, ModelTier]] = []

    class _LargeTierOnlyLedger:
        async def can_spend(
            self,
            provider: LlmProvider,
            model_tier: ModelTier,
            estimated_tokens: int,
            *,
            is_critical: bool = False,
        ) -> bool:
            del estimated_tokens, is_critical
            calls.append((provider, model_tier))
            return model_tier is ModelTier.LARGE

    probe = LedgerQuotaProbe(cast("Any", _LargeTierOnlyLedger()))

    assert await probe.can_spend() is True
    assert calls[0][1] is ModelTier.SMALL
    assert any(tier is ModelTier.LARGE for _, tier in calls)
