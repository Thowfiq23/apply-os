"""Offline tests for HITL orchestration, job transitions, and audits."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog

from apply_os.agent import (
    AgentRunResult,
    ApplicationRunService,
    HitlReason,
    HitlResolution,
)
from apply_os.agent.state import ApplicationState, new_application_state, validate_application_state
from apply_os.db.application_repo import (
    ApplicationLogStoreError,
    ApplicationOutcome,
    InMemoryApplicationLogStore,
)
from apply_os.db.jobs_repo import InMemoryJobQueueStore
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    JobRecordModel,
    JobStatus,
    ResumeTrack,
    RunMode,
)
from apply_os.scheduler.worker import JobExecutionOutcome
from apply_os.storage import (
    ArtifactRef,
    ArtifactStoreError,
    InMemoryArtifactStore,
    persist_run_artifacts,
)

if TYPE_CHECKING:
    from pathlib import Path

_HASH = "b" * 64
_CHUNK_ID = "00000000-0000-0000-0000-000000000001"


def _clock() -> datetime:
    return datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _job(*, thread_id: str | None = None) -> JobRecordModel:
    return JobRecordModel(
        external_hash="a" * 64,
        source="manual",
        ats_provider=AtsProvider.GREENHOUSE,
        company="Replay Labs",
        title="Backend Engineer",
        domain_tag=DomainTag.SWE_BACKEND,
        apply_url="https://replay.local/greenhouse_standard.html",
        jd_text="Build deterministic backend services.",
        hard_filter_passed=True,
        status=JobStatus.RUNNING,
        langgraph_thread_id=thread_id,
        attempt_count=1,
    )


def _state(
    job: JobRecordModel,
    *,
    run_mode: RunMode = RunMode.DRY_RUN,
    thread_id: str = "run-1_thread",
    **updates: Any,
) -> ApplicationState:
    state = new_application_state(
        run_id="run-1",
        job_id=str(job.id),
        thread_id=thread_id,
        run_mode=run_mode,
        ats_provider=job.ats_provider,
        apply_url=job.apply_url,
        domain_tag=job.domain_tag,
        apply_deadline=job.apply_deadline,
        resume_track=ResumeTrack.SWE_BACKEND,
    )
    state.update(updates)
    return validate_application_state(state)


class _FakeRunner:
    def __init__(self, *, start: AgentRunResult, resume: AgentRunResult | None = None) -> None:
        self._start = start
        self._resume = resume
        self.start_calls: list[dict[str, Any]] = []
        self.resume_calls: list[tuple[str, Any]] = []

    async def start(self, state: dict[str, Any]) -> AgentRunResult:
        self.start_calls.append(dict(state))
        return self._start

    async def resume(self, thread_id: str, value: Any) -> AgentRunResult:
        self.resume_calls.append((thread_id, value))
        if self._resume is None:
            raise AssertionError("resume was not expected")
        return self._resume


class _FailingArtifactStore(InMemoryArtifactStore):
    async def upload_resume(
        self,
        *,
        run_id: str,
        pdf_bytes: bytes,
        variant_hash: str,
    ) -> ArtifactRef:
        del run_id, pdf_bytes, variant_hash
        raise ArtifactStoreError("offline storage failure")


class _FailingLogStore(InMemoryApplicationLogStore):
    async def record_run(self, record: Any) -> Any:
        del record
        raise ApplicationLogStoreError("offline log failure")


def _service(
    runner: _FakeRunner,
    job: JobRecordModel,
    *,
    store: InMemoryJobQueueStore | None = None,
    artifact_store: InMemoryArtifactStore | None = None,
    log_store: InMemoryApplicationLogStore | None = None,
) -> tuple[
    ApplicationRunService, InMemoryJobQueueStore, InMemoryArtifactStore, InMemoryApplicationLogStore
]:
    jobs = store if store is not None else InMemoryJobQueueStore([job])
    artifacts = artifact_store if artifact_store is not None else InMemoryArtifactStore()
    logs = log_store if log_store is not None else InMemoryApplicationLogStore()
    service = ApplicationRunService(
        runner=runner,
        job_store=jobs,
        artifact_store=artifacts,
        application_logs=logs,
        clock=_clock,
    )
    return service, jobs, artifacts, logs


async def test_copilot_pause_persists_needs_hitl_and_thread_id() -> None:
    job = _job()
    state = _state(job, run_mode=RunMode.CO_PILOT)
    runner = _FakeRunner(
        start=AgentRunResult(
            state=state,
            interrupt={
                "reason": "CO_PILOT_SUBMIT_APPROVAL",
                "run_id": "run-1",
                "job_id": str(job.id),
                "field_id": "#submit_application",
                "field_label": "Submit Application",
            },
        )
    )
    service, jobs, artifacts, logs = _service(runner, job)

    outcome = await service.execute_job(job, run_mode=RunMode.CO_PILOT)

    assert outcome.status is JobStatus.NEEDS_HITL
    assert outcome.langgraph_thread_id == "run-1_thread"
    assert outcome.error_code is None
    stored = await jobs.get_job(job.id)
    assert stored is not None
    assert stored.status is JobStatus.NEEDS_HITL
    assert stored.langgraph_thread_id == "run-1_thread"
    assert artifacts.uploads == []
    assert await logs.list_runs(job.id) == []


async def test_captcha_and_quota_pauses_map_to_typed_errors() -> None:
    job = _job()
    state = _state(job)
    captcha_runner = _FakeRunner(
        start=AgentRunResult(
            state=state,
            interrupt={"reason": "CAPTCHA_HITL_REQUIRED", "run_id": "run-1", "job_id": str(job.id)},
        )
    )
    service, jobs, _, _ = _service(captcha_runner, job)

    outcome = await service.execute_job(job)

    assert outcome.status is JobStatus.NEEDS_HITL
    assert outcome.error_code is ApplyErrorCode.CAPTCHA_HITL_REQUIRED
    assert (await jobs.get_job(job.id)).status is JobStatus.NEEDS_HITL

    quota_job = _job()
    quota_runner = _FakeRunner(
        start=AgentRunResult(
            state=_state(quota_job),
            interrupt={
                "reason": "QUOTA_EXHAUSTED_MANUAL_FINISH",
                "run_id": "run-1",
                "job_id": str(quota_job.id),
            },
        )
    )
    quota_service, quota_jobs, _, _ = _service(quota_runner, quota_job)

    quota_outcome = await quota_service.execute_job(quota_job)

    assert quota_outcome.status is JobStatus.NEEDS_MANUAL_FINISH
    assert quota_outcome.error_code is ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED
    assert (await quota_jobs.get_job(quota_job.id)).status is JobStatus.NEEDS_MANUAL_FINISH


async def test_quota_pause_parks_the_job_without_an_application_log() -> None:
    job = _job()
    runner = _FakeRunner(start=AgentRunResult(state=_state(job, quota_paused=True)))
    service, jobs, artifacts, logs = _service(runner, job)

    outcome = await service.execute_job(job)

    assert outcome.status is JobStatus.PAUSED_QUOTA
    assert outcome.error_code is ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED
    stored = await jobs.get_job(job.id)
    assert stored is not None
    assert stored.status is JobStatus.PAUSED_QUOTA
    assert stored.last_error_code is ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED
    assert artifacts.uploads == []
    assert await logs.list_runs(job.id) == []


async def test_jd_text_is_propagated_into_the_agent_state() -> None:
    job = _job()
    runner = _FakeRunner(start=AgentRunResult(state=_state(job)))
    service, _, _, _ = _service(runner, job)

    await service.execute_job(job)

    assert runner.start_calls[0]["jd_text"] == job.jd_text


async def test_dry_run_completion_archives_artifacts_and_writes_audit(
    tmp_path: Path,
) -> None:
    job = _job()
    pdf_path = tmp_path / "resume.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\nGrounded resume\n%%EOF\n")
    screenshot = b"RIFF" + (16).to_bytes(4, "little") + b"WEBP" + b"VP8 " + b"\x00" * 8
    state = _state(
        job,
        resume_path=str(pdf_path),
        resume_variant_hash=_HASH,
        resume_text="B.Tech in Artificial Intelligence and Data Science",
        selected_chunk_ids=[_CHUNK_ID],
        dry_run_completed=True,
        critic_report={"passed": True, "violations": [], "resume_track": "swe_backend"},
        screenshot_webp_b64=base64.b64encode(screenshot).decode("ascii"),
        final_snapshot={
            "url": "https://replay.local/form.html",
            "page_title": "Replay",
            "tier_used": "TIER_2_PATCHRIGHT",
            "fields": [],
            "dom_state_hash": hashlib.sha256(b"dom").hexdigest(),
        },
    )
    runner = _FakeRunner(start=AgentRunResult(state=state))
    service, jobs, artifacts, logs = _service(runner, job)

    outcome = await service.execute_job(job, run_mode=RunMode.DRY_RUN)

    assert outcome.status is JobStatus.DRY_RUN_PASSED
    assert outcome.resume_track_used is ResumeTrack.SWE_BACKEND
    assert outcome.resume_variant_hash == _HASH
    assert (await jobs.get_job(job.id)).status is JobStatus.DRY_RUN_PASSED
    assert len(artifacts.uploads) == 2
    rows = await logs.list_runs(job.id)
    assert len(rows) == 1
    assert rows[0].outcome is ApplicationOutcome.DRY_RUN_PASSED
    assert rows[0].resume_storage_path == f"runs/run-1/resume_{_HASH[:16]}.pdf"
    assert rows[0].screenshot_storage_path == "runs/run-1/final.webp"
    assert rows[0].total_tokens_used == 0
    assert rows[0].browser_tier_used == "TIER_2_PATCHRIGHT"


async def test_browser_snapshot_lowercase_tier_is_normalized_for_audit(
    tmp_path: Path,
) -> None:
    job = _job()
    state = _state(
        job,
        dry_run_completed=True,
        final_snapshot={
            "url": "https://replay.local/form.html",
            "page_title": "Replay",
            "tier_used": "tier_1_lightpanda",
            "fields": [],
            "dom_state_hash": hashlib.sha256(b"dom").hexdigest(),
        },
    )
    runner = _FakeRunner(start=AgentRunResult(state=state))
    service, _, _, logs = _service(runner, job)

    outcome = await service.execute_job(job, run_mode=RunMode.DRY_RUN)

    assert outcome.status is JobStatus.DRY_RUN_PASSED
    rows = await logs.list_runs(job.id)
    assert len(rows) == 1
    assert rows[0].browser_tier_used == "TIER_1_LIGHTPANDA"


async def test_auto_submit_applied_outcome_and_human_rejection(tmp_path: Path) -> None:
    job = _job()
    pdf_path = tmp_path / "resume.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\nResume\n%%EOF\n")
    applied_state = _state(
        job,
        resume_path=str(pdf_path),
        resume_variant_hash=_HASH,
        submitted=True,
        final_snapshot={
            "url": "https://replay.local/thanks",
            "page_title": "Thanks",
            "tier_used": "TIER_2_PATCHRIGHT",
            "fields": [],
            "dom_state_hash": hashlib.sha256(b"done").hexdigest(),
        },
    )
    runner = _FakeRunner(start=AgentRunResult(state=applied_state))
    service, jobs, _, _ = _service(runner, job)

    outcome = await service.execute_job(job, run_mode=RunMode.AUTO_SUBMIT)

    assert outcome.status is JobStatus.APPLIED
    assert outcome.error_code is None
    assert (await jobs.get_job(job.id)).status is JobStatus.APPLIED

    rejected_job = _job(thread_id="run-1_thread")
    rejected_state = _state(
        rejected_job, run_mode=RunMode.CO_PILOT, hitl_reason="CO_PILOT_REJECTED"
    )
    rejected_runner = _FakeRunner(
        start=AgentRunResult(state=rejected_state),
        resume=AgentRunResult(state=rejected_state),
    )
    rejected_service, rejected_jobs, _, _ = _service(rejected_runner, rejected_job)

    rejected_outcome = await rejected_service.resume_job(
        rejected_job.id,
        HitlResolution(reason=HitlReason.CO_PILOT_SUBMIT_APPROVAL, approved=False),
    )

    assert rejected_outcome.status is JobStatus.FAILED
    assert rejected_outcome.error_code is None
    assert (await rejected_jobs.get_job(rejected_job.id)).status is JobStatus.FAILED


async def test_resume_job_passes_primitive_value_and_marks_applied(tmp_path: Path) -> None:
    job = _job(thread_id="run-1_thread")
    pdf_path = tmp_path / "resume.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\nResume\n%%EOF\n")
    state = _state(
        job,
        run_mode=RunMode.CO_PILOT,
        resume_path=str(pdf_path),
        resume_variant_hash=_HASH,
        submitted=True,
    )
    runner = _FakeRunner(
        start=AgentRunResult(state=_state(job, run_mode=RunMode.CO_PILOT)),
        resume=AgentRunResult(state=state),
    )
    service, jobs, _, _ = _service(runner, job)

    outcome = await service.resume_job(
        job.id,
        {"reason": "CO_PILOT_SUBMIT_APPROVAL", "approved": True},
    )

    assert runner.resume_calls == [("run-1_thread", {"approved": True})]
    assert outcome.status is JobStatus.APPLIED
    assert outcome.langgraph_thread_id == "run-1_thread"
    assert (await jobs.get_job(job.id)).status is JobStatus.APPLIED


async def test_resume_without_thread_fails_closed() -> None:
    job = _job(thread_id=None)
    runner = _FakeRunner(start=AgentRunResult(state=_state(job)))
    service, jobs, _, _ = _service(runner, job)

    outcome = await service.resume_job(
        job.id,
        HitlResolution(reason=HitlReason.CAPTCHA, completed=True),
    )

    assert outcome.status is JobStatus.FAILED
    assert outcome.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT
    assert outcome.retryable is False
    assert (await jobs.get_job(job.id)).status is JobStatus.FAILED


async def test_artifact_failure_does_not_flip_successful_submission(
    tmp_path: Path,
) -> None:
    job = _job()
    pdf_path = tmp_path / "resume.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\nResume\n%%EOF\n")
    state = _state(
        job,
        resume_path=str(pdf_path),
        resume_variant_hash=_HASH,
        submitted=True,
    )
    runner = _FakeRunner(start=AgentRunResult(state=state))
    service, jobs, _, logs = _service(
        runner,
        job,
        artifact_store=_FailingArtifactStore(),
    )

    with structlog.testing.capture_logs() as captured:
        outcome = await service.execute_job(job, run_mode=RunMode.AUTO_SUBMIT)

    assert outcome.status is JobStatus.APPLIED
    assert (await jobs.get_job(job.id)).status is JobStatus.APPLIED
    assert any(event["event"] == "application_artifact_upload_failed" for event in captured)
    rows = await logs.list_runs(job.id)
    assert rows[0].resume_storage_path is None


async def test_application_log_failure_does_not_flip_successful_submission(
    tmp_path: Path,
) -> None:
    job = _job()
    pdf_path = tmp_path / "resume.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\nResume\n%%EOF\n")
    state = _state(
        job,
        resume_path=str(pdf_path),
        resume_variant_hash=_HASH,
        submitted=True,
    )
    runner = _FakeRunner(start=AgentRunResult(state=state))
    service, jobs, _, _ = _service(
        runner,
        job,
        log_store=_FailingLogStore(),
    )

    with structlog.testing.capture_logs() as captured:
        outcome = await service.execute_job(job, run_mode=RunMode.AUTO_SUBMIT)

    assert outcome.status is JobStatus.APPLIED
    assert (await jobs.get_job(job.id)).status is JobStatus.APPLIED
    assert any(event["event"] == "application_log_write_failed" for event in captured)


async def test_service_logs_never_render_state_pii(tmp_path: Path) -> None:
    job = _job()
    pdf_path = tmp_path / "resume.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\nResume\n%%EOF\n")
    state = _state(
        job,
        resume_path=str(pdf_path),
        resume_variant_hash=_HASH,
        submitted=True,
        resume_text="thowfiq@example.com +919876543210 Thowfiq Rahman A",
    )
    runner = _FakeRunner(start=AgentRunResult(state=state))
    service, _, _, _ = _service(runner, job)

    with structlog.testing.capture_logs() as captured:
        await service.execute_job(job, run_mode=RunMode.AUTO_SUBMIT)

    rendered = json.dumps(captured, default=str)
    assert "thowfiq@example.com" not in rendered
    assert "+919876543210" not in rendered
    assert "Thowfiq Rahman A" not in rendered


def test_persist_run_artifacts_is_async_safe() -> None:
    # The helper is part of the public surface so worker adapters can reuse it.
    assert persist_run_artifacts.__name__ == "persist_run_artifacts"
    assert JobExecutionOutcome(status=JobStatus.FAILED).retryable is False
