"""Offline tests for agent control, HITL resume, and typed API failures."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from apply_os.agent.hitl import HitlReason
from apply_os.api.deps import AgentExecutionUnavailableError
from apply_os.api.main import create_app
from apply_os.api.memory import InMemoryVaultStore
from apply_os.config import Settings
from apply_os.domain.models import (
    ApplyErrorCode,
    JobRecordModel,
    JobStatus,
    LlmProvider,
    ModelTier,
    RunMode,
    TrackScope,
)
from apply_os.llm.quota_ledger import QuotaBucketState
from tests.unit.api_factories import (
    api_client,
    build_api_harness,
    make_qa_memory,
    make_run_record,
)
from tests.unit.domain_factories import NOW, make_job

pytestmark = pytest.mark.unit


def _assert_error(
    response: httpx.Response,
    status_code: int,
    error_code: ApplyErrorCode,
) -> dict[str, object]:
    assert response.status_code == status_code
    body: dict[str, object] = response.json()
    assert body["error_code"] == error_code.value
    assert set(body) == {"detail", "error_code", "issues"}
    return body


def _paused_job(
    error_code: ApplyErrorCode | None = None,
    *,
    status: JobStatus = JobStatus.NEEDS_HITL,
    external_hash: str = "f" * 64,
) -> JobRecordModel:
    return make_job(
        status=status,
        last_error_code=error_code,
        external_hash=external_hash,
    )


async def test_agent_status_reports_scheduler_mode_quota_and_cap() -> None:
    bucket = QuotaBucketState(
        provider=LlmProvider.GROQ,
        model_tier=ModelTier.SMALL,
        daily_budget_tokens=1000,
        tokens_used_today=900,
        resets_at=NOW + timedelta(days=1),
        updated_at=NOW,
    )
    harness = await build_api_harness(quota_buckets=[bucket])
    async with api_client(harness) as client:
        response = await client.get("/api/v1/agent/status")

    assert response.status_code == 200
    body = response.json()
    assert body["scheduler_running"] is False
    assert body["run_mode"] == RunMode.DRY_RUN.value
    assert body["active_job_id"] is None
    assert body["daily_submits_used"] == 0
    assert body["daily_submits_cap"] == harness.settings.max_daily_applications
    expected_resets = (NOW + timedelta(days=1)).isoformat().replace("+00:00", "Z")
    assert body["quota_summary"] == [
        {
            "provider": "groq",
            "model_tier": "small",
            "daily_budget_tokens": 1000,
            "tokens_used_today": 900,
            "used_ratio": 0.9,
            "reserve_mode_active": True,
            "resets_at": expected_resets,
        }
    ]


async def test_agent_status_initial_mode_comes_from_configured_default() -> None:
    settings = Settings(_env_file=None, default_run_mode=RunMode.CO_PILOT)
    harness = await build_api_harness(settings=settings)
    async with api_client(harness) as client:
        response = await client.get("/api/v1/agent/status")

    assert response.status_code == 200
    assert response.json()["run_mode"] == RunMode.CO_PILOT.value


async def test_agent_control_starts_pauses_and_switches_mode() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        started = await client.post("/api/v1/agent/control", json={"action": "start"})
        paused = await client.post("/api/v1/agent/control", json={"action": "pause"})
        switched = await client.post(
            "/api/v1/agent/control",
            json={"action": "set_mode", "run_mode": "AUTO_SUBMIT"},
        )

    assert started.json() == {"scheduler_running": True, "run_mode": "DRY_RUN"}
    assert paused.json() == {"scheduler_running": False, "run_mode": "DRY_RUN"}
    assert switched.json() == {"scheduler_running": False, "run_mode": "AUTO_SUBMIT"}
    assert harness.scheduler.starts == 1
    assert harness.scheduler.pauses == 1
    assert harness.agent.run_mode is RunMode.AUTO_SUBMIT


async def test_agent_control_validates_action_payloads() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        missing_mode = await client.post(
            "/api/v1/agent/control",
            json={"action": "set_mode"},
        )
        unknown_action = await client.post(
            "/api/v1/agent/control",
            json={"action": "detonate"},
        )

    _assert_error(missing_mode, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    _assert_error(unknown_action, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_run_job_now_uses_active_mode_and_counts_submits() -> None:
    job = make_job(external_hash="1" * 64, status=JobStatus.QUEUED)
    harness = await build_api_harness(jobs=[job])
    harness.agent.run_mode = RunMode.CO_PILOT
    async with api_client(harness) as client:
        response = await client.post(f"/api/v1/agent/jobs/{job.id}/run")

    assert response.status_code == 200
    assert response.json()["status"] == JobStatus.APPLIED.value
    assert harness.run_controller.calls[0].run_mode is RunMode.CO_PILOT
    assert harness.agent.daily_submits_used == 1
    assert harness.agent.active_job_id is None


async def test_run_job_now_unknown_job_returns_404() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.post("/api/v1/agent/jobs/00000000-0000-0000-0000-000000000001/run")

    _assert_error(response, 404, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_run_job_without_runtime_returns_typed_503() -> None:
    job = make_job(external_hash="2" * 64, status=JobStatus.QUEUED)
    harness = await build_api_harness(jobs=[job])
    harness.container.run_service = _unavailable_controller()
    async with api_client(harness) as client:
        response = await client.post(f"/api/v1/agent/jobs/{job.id}/run")

    body = _assert_error(response, 503, ApplyErrorCode.BROWSER_LIGHTPANDA_UNAVAILABLE)
    assert body["detail"] == "agent runtime is not configured"
    assert harness.agent.active_job_id is None


def _unavailable_controller() -> object:
    class _Controller:
        async def execute_job(self, job: object, *, run_mode: RunMode = RunMode.DRY_RUN) -> object:
            del job, run_mode
            raise AgentExecutionUnavailableError()

        async def resume_job(self, job_id: object, resolution: object) -> object:
            del job_id, resolution
            raise AgentExecutionUnavailableError()

    return _Controller()


async def test_resume_co_pilot_approval_builds_resolution() -> None:
    job = _paused_job()
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        response = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "approve"},
        )

    assert response.status_code == 200
    resolution = harness.run_controller.calls[0].resolution
    assert resolution is not None
    assert resolution.reason is HitlReason.CO_PILOT_SUBMIT_APPROVAL
    assert resolution.approved is True
    assert resolution.to_resume_value() == {"approved": True}


async def test_resume_co_pilot_abort_declines_submission() -> None:
    job = _paused_job()
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        response = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "abort"},
        )

    assert response.status_code == 200
    resolution = harness.run_controller.calls[0].resolution
    assert resolution is not None
    assert resolution.reason is HitlReason.CO_PILOT_SUBMIT_APPROVAL
    assert resolution.approved is False


async def test_resume_otp_requires_valid_code() -> None:
    job = _paused_job(ApplyErrorCode.OTP_HITL_REQUIRED)
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        missing = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "approve"},
        )
        malformed = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "approve", "otp_code": "12ab"},
        )
        completed = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "approve", "otp_code": "123456"},
        )

    _assert_error(missing, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    _assert_error(malformed, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    assert completed.status_code == 200
    resolution = harness.run_controller.calls[-1].resolution
    assert resolution is not None
    assert resolution.reason is HitlReason.OTP
    assert resolution.completed is True


async def test_resume_otp_abort_marks_challenge_incomplete() -> None:
    job = _paused_job(ApplyErrorCode.OTP_HITL_REQUIRED, external_hash="3" * 64)
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        response = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "abort"},
        )

    assert response.status_code == 200
    resolution = harness.run_controller.calls[0].resolution
    assert resolution is not None
    assert resolution.reason is HitlReason.OTP
    assert resolution.completed is False


async def test_resume_captcha_requires_solved_flag() -> None:
    job = _paused_job(ApplyErrorCode.CAPTCHA_HITL_REQUIRED, external_hash="4" * 64)
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        unsolved = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "approve", "captcha_solved": False},
        )
        solved = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "approve", "captcha_solved": True},
        )

    _assert_error(unsolved, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    assert solved.status_code == 200
    resolution = harness.run_controller.calls[-1].resolution
    assert resolution is not None
    assert resolution.reason is HitlReason.CAPTCHA
    assert resolution.completed is True


async def test_resume_major_dropdown_requires_selected_option() -> None:
    job = _paused_job(
        ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED,
        external_hash="5" * 64,
    )
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        missing = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "approve"},
        )
        selected = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={
                "decision": "approve",
                "selected_major_option": "Computer Science and Engineering",
            },
        )

    _assert_error(missing, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    assert selected.status_code == 200
    resolution = harness.run_controller.calls[-1].resolution
    assert resolution is not None
    assert resolution.reason is HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED
    assert resolution.option == "Computer Science and Engineering"


async def test_resume_low_confidence_passes_edited_answers() -> None:
    job = _paused_job(ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED, external_hash="6" * 64)
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        response = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={
                "decision": "edit",
                "edited_answers": [
                    {"field_id": "q_why_us", "answer": "Grounded operator answer."},
                ],
            },
        )

    assert response.status_code == 200
    resolution = harness.run_controller.calls[0].resolution
    assert resolution is not None
    assert resolution.reason is HitlReason.LOW_CONFIDENCE_REVIEW
    assert resolution.answers == {"q_why_us": "Grounded operator answer."}


async def test_resume_quota_exhaustion_maps_manual_finish() -> None:
    job = _paused_job(
        ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED,
        status=JobStatus.NEEDS_MANUAL_FINISH,
        external_hash="7" * 64,
    )
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        response = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "edit"},
        )

    assert response.status_code == 200
    resolution = harness.run_controller.calls[0].resolution
    assert resolution is not None
    assert resolution.reason is HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH


async def test_resume_only_accepts_paused_jobs() -> None:
    job = make_job(status=JobStatus.QUEUED, external_hash="8" * 64)
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        response = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "approve"},
        )

    _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    assert harness.run_controller.calls == []


async def test_resume_rejects_quota_paused_jobs() -> None:
    job = _paused_job(
        ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED,
        status=JobStatus.PAUSED_QUOTA,
        external_hash="b" * 64,
    )
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        response = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "approve"},
        )

    _assert_error(response, 409, ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED)
    assert harness.run_controller.calls == []


async def test_agent_status_counts_persisted_applied_runs_only() -> None:
    job = make_job(status=JobStatus.APPLIED, external_hash="c" * 64)
    harness = await build_api_harness(
        jobs=[job],
        runs=[
            make_run_record(job.id, outcome="applied", applied_at=NOW),
            make_run_record(job.id, outcome="dry_run_passed", applied_at=NOW),
        ],
    )
    async with api_client(harness) as client:
        response = await client.get("/api/v1/agent/status")

    assert response.status_code == 200
    assert response.json()["daily_submits_used"] == 1


async def test_auto_submit_run_now_honors_the_persisted_daily_cap() -> None:
    job = make_job(status=JobStatus.QUEUED, external_hash="d" * 64)
    settings = Settings(_env_file=None, max_daily_applications=1)
    harness = await build_api_harness(
        jobs=[job],
        runs=[make_run_record(job.id, outcome="applied", applied_at=NOW)],
        settings=settings,
    )
    harness.agent.run_mode = RunMode.AUTO_SUBMIT
    async with api_client(harness) as client:
        response = await client.post(f"/api/v1/agent/jobs/{job.id}/run")

    _assert_error(response, 429, ApplyErrorCode.ATS_RATE_LIMITED)
    assert harness.run_controller.calls == []


async def test_auto_submit_resume_honors_the_persisted_daily_cap() -> None:
    job = _paused_job(external_hash="e" * 64)
    settings = Settings(_env_file=None, max_daily_applications=1)
    harness = await build_api_harness(
        jobs=[job],
        runs=[make_run_record(job.id, outcome="applied", applied_at=NOW)],
        settings=settings,
    )
    harness.agent.run_mode = RunMode.AUTO_SUBMIT
    async with api_client(harness) as client:
        response = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={"decision": "approve"},
        )

    _assert_error(response, 429, ApplyErrorCode.ATS_RATE_LIMITED)
    assert harness.run_controller.calls == []


async def test_resume_unknown_job_returns_404() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/agent/jobs/00000000-0000-0000-0000-000000000001/resume",
            json={"decision": "approve"},
        )

    _assert_error(response, 404, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_resume_persists_only_approved_edited_answers_to_qa_memory() -> None:
    job = _paused_job(ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED, external_hash="9" * 64)
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        response = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={
                "decision": "edit",
                "edited_answers": [
                    {
                        "field_id": "q_why_us",
                        "field_label": "Why do you want to work here?",
                        "answer": "Saved answer.",
                        "save_to_qa_memory": True,
                        "track_scope": "swe_backend",
                    },
                    {
                        "field_id": "q_transient",
                        "answer": "Not saved.",
                        "save_to_qa_memory": False,
                    },
                ],
            },
        )
        stored = await client.get(
            "/api/v1/qa-memory",
            params={"track_scope": "swe_backend"},
        )

    assert response.status_code == 200
    memories = stored.json()
    assert len(memories) == 1
    assert memories[0]["canonical_question"] == "Why do you want to work here?"
    assert memories[0]["answer_text"] == "Saved answer."
    assert memories[0]["track_scope"] == TrackScope.SWE_BACKEND.value
    assert memories[0]["approved_by_user"] is True


async def test_existing_qa_memory_is_updated_when_answer_is_reapproved() -> None:
    job = _paused_job(ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED, external_hash="a" * 64)
    memory = make_qa_memory(
        question="q_why_us",
        answer="Old answer.",
        approved_by_user=False,
    )
    harness = await build_api_harness(jobs=[job], qa_memories=[memory])
    async with api_client(harness) as client:
        response = await client.post(
            f"/api/v1/agent/jobs/{job.id}/resume",
            json={
                "decision": "edit",
                "edited_answers": [
                    {
                        "field_id": "q_why_us",
                        "answer": "New answer.",
                        "save_to_qa_memory": True,
                    },
                ],
            },
        )
        stored = await client.get("/api/v1/qa-memory")

    assert response.status_code == 200
    assert len(stored.json()) == 1
    assert stored.json()[0]["answer_text"] == "New answer."
    assert stored.json()[0]["approved_by_user"] is True


async def test_unknown_path_and_wrong_method_use_typed_envelopes() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        missing = await client.get("/api/v1/nope")
        wrong_method = await client.post("/api/v1/analytics/conversion")

    _assert_error(missing, 404, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    _assert_error(wrong_method, 405, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_unhandled_exception_returns_generic_500_without_leaks() -> None:
    harness = await build_api_harness()

    class _ExplodingVault(InMemoryVaultStore):
        async def get_vault(self) -> None:
            raise RuntimeError("postgresql://applyos:supersecret@db.internal:5432/postgres")

    harness.container.vault = _ExplodingVault()
    transport = httpx.ASGITransport(app=harness.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/vault")

    body = _assert_error(response, 500, ApplyErrorCode.NETWORK_TIMEOUT)
    assert body["detail"] == "internal server error"
    assert "postgresql" not in response.text
    assert "supersecret" not in response.text
    assert "Traceback" not in response.text


async def test_cors_preflight_allows_only_local_frontend() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        allowed = await client.options(
            "/api/v1/vault",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
        allowed_loopback = await client.options(
            "/api/v1/vault",
            headers={
                "Origin": "http://127.0.0.1:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
        denied = await client.options(
            "/api/v1/vault",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert allowed_loopback.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"
    assert denied.status_code == 400
    assert "access-control-allow-origin" not in denied.headers


async def test_default_app_factory_is_fully_offline() -> None:
    app = create_app(settings=Settings(_env_file=None))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        status = await client.get("/api/v1/agent/status")
        jobs = await client.get("/api/v1/jobs")

    assert status.status_code == 200
    assert status.json()["scheduler_running"] is False
    assert jobs.status_code == 200
    assert jobs.json() == []
    assert isinstance(app.state.container.vault, InMemoryVaultStore)


async def test_job_detail_returns_signed_urls_for_application_artifacts() -> None:
    job = make_job(external_hash="b" * 64)
    run = make_run_record(
        job.id,
        resume_storage_path="runs/run-0002/resume_bbbbbbbbbbbbbbbb.pdf",
    )
    harness = await build_api_harness(jobs=[job], runs=[run])
    async with api_client(harness) as client:
        response = await client.get(f"/api/v1/jobs/{job.id}")

    assert response.status_code == 200
    assert response.json()["resume_pdf_url"] is not None
