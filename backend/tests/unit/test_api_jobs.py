"""Offline tests for discovery, jobs CRM, and conversion analytics routes."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from apply_os.discovery.models import DiscoveryRunSummary
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    JobRecordModel,
    JobStatus,
    ResumeTrack,
)
from tests.unit.api_factories import (
    api_client,
    build_api_harness,
    make_run_record,
)
from tests.unit.domain_factories import NOW, make_job

if TYPE_CHECKING:
    import httpx

pytestmark = pytest.mark.unit


def _assert_error(
    response: httpx.Response,
    status_code: int,
    error_code: ApplyErrorCode,
) -> dict[str, object]:
    assert response.status_code == status_code
    body: dict[str, object] = response.json()
    assert body["error_code"] == error_code.value
    return body


def _seed_jobs() -> tuple[JobRecordModel, ...]:
    j1 = make_job(
        company="Acme",
        title="Backend Engineer",
        external_hash="1" * 64,
        status=JobStatus.QUEUED,
        fit_score=90.0,
        priority_score=70.0,
        created_at=NOW,
    )
    j2 = make_job(
        company="Acme Data",
        title="Data Engineer",
        external_hash="2" * 64,
        domain_tag=DomainTag.DATA_ENGINEERING,
        status=JobStatus.APPLIED,
        fit_score=65.0,
        priority_score=95.0,
        created_at=NOW + timedelta(hours=1),
    )
    j3 = make_job(
        company="Beta",
        title="Backend Engineer",
        external_hash="3" * 64,
        status=JobStatus.OA_RECEIVED,
        fit_score=75.0,
        priority_score=50.0,
        created_at=NOW + timedelta(hours=2),
    )
    j4 = make_job(
        company="Gamma",
        title="Fullstack Engineer",
        external_hash="4" * 64,
        domain_tag=DomainTag.FULLSTACK,
        status=JobStatus.REJECTED_FILTER,
        fit_score=80.0,
        priority_score=80.0,
        created_at=NOW + timedelta(hours=3),
    )
    return j1, j2, j3, j4


async def test_discovery_run_returns_summary_and_records_filters() -> None:
    summary = DiscoveryRunSummary(
        fetched_count=8,
        deduped_count=6,
        hard_rejected_count=2,
        queued_count=3,
        discovered_below_threshold_count=1,
        errors=[],
    )
    harness = await build_api_harness(discovery_summary=summary)
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/discovery/run",
            json={"sources": ["greenhouse"], "queries": ["python backend"]},
        )

    assert response.status_code == 202
    assert response.json() == summary.model_dump(mode="json")
    assert harness.discovery.calls == [(("greenhouse",), ("python backend",))]


async def test_manual_job_detects_provider_and_queues_immediately() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/jobs/manual",
            json={
                "apply_url": "https://careers.globex.successfactors.eu/job/42",
                "company": "Globex",
                "title": "Data Engineer",
                "jd_text": "Build ETL pipelines with Airflow and dbt.",
                "domain_tag": "data_engineering",
            },
        )
        listed = await client.get("/api/v1/jobs", params={"company": "globex"})

    assert response.status_code == 201
    body = response.json()
    assert body["ats_provider"] == AtsProvider.SUCCESSFACTORS.value
    assert body["status"] == JobStatus.QUEUED.value
    assert body["source"] == "manual"
    assert body["hard_filter_passed"] is True
    assert body["domain_tag"] == DomainTag.DATA_ENGINEERING.value
    assert body["jd_text"] == "Build ETL pipelines with Airflow and dbt."
    assert len(body["external_hash"]) == 64
    assert [job["id"] for job in listed.json()] == [body["id"]]


async def test_manual_job_duplicate_company_and_title_returns_typed_409() -> None:
    harness = await build_api_harness()
    payload = {
        "apply_url": "https://example.com/job/1",
        "company": "Acme",
        "title": "Backend Engineer",
    }
    async with api_client(harness) as client:
        first = await client.post("/api/v1/jobs/manual", json=payload)
        second = await client.post("/api/v1/jobs/manual", json=payload)

    assert first.status_code == 201
    _assert_error(second, 409, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_manual_job_requires_identity_fields() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/jobs/manual",
            json={"apply_url": "https://example.com/job/1", "title": "Backend Engineer"},
        )

    _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_manual_job_never_echoes_rejected_input_values() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/jobs/manual",
            json={
                "apply_url": "https://example.com/job/1",
                "company": "Acme",
                "title": "Backend Engineer",
                "api_key": "sk-super-secret",
            },
        )

    _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    assert "sk-super-secret" not in response.text


async def test_list_jobs_filters_company_status_domain_and_fit_score() -> None:
    j1, j2, j3, j4 = _seed_jobs()
    harness = await build_api_harness(jobs=[j1, j2, j3, j4])
    async with api_client(harness) as client:
        by_company = await client.get("/api/v1/jobs", params={"company": "acme"})
        by_status = await client.get("/api/v1/jobs", params={"status": "queued,applied"})
        by_domain = await client.get("/api/v1/jobs", params={"domain": "swe_backend"})
        by_fit = await client.get("/api/v1/jobs", params={"min_fit_score": 80})

    assert {job["id"] for job in by_company.json()} == {str(j1.id), str(j2.id)}
    assert {job["id"] for job in by_status.json()} == {str(j1.id), str(j2.id)}
    assert {job["id"] for job in by_domain.json()} == {str(j1.id), str(j3.id)}
    assert {job["id"] for job in by_fit.json()} == {str(j1.id), str(j4.id)}


async def test_list_jobs_sorts_by_fit_score() -> None:
    j1, j2, j3, j4 = _seed_jobs()
    harness = await build_api_harness(jobs=[j1, j2, j3, j4])
    async with api_client(harness) as client:
        response = await client.get("/api/v1/jobs", params={"sort_by": "fit_score"})

    assert [job["id"] for job in response.json()] == [str(j.id) for j in (j1, j4, j3, j2)]


async def test_list_jobs_sorts_deadline_with_missing_last() -> None:
    j1, j2, j3, j4 = _seed_jobs()
    j1 = j1.model_copy(update={"apply_deadline": NOW + timedelta(days=1)})
    j2 = j2.model_copy(update={"apply_deadline": NOW + timedelta(days=2)})
    harness = await build_api_harness(jobs=[j1, j2, j3, j4])
    async with api_client(harness) as client:
        response = await client.get("/api/v1/jobs", params={"sort_by": "apply_deadline"})

    assert [job["id"] for job in response.json()] == [str(j.id) for j in (j1, j2, j4, j3)]


async def test_list_jobs_paginates_and_rejects_bad_query_values() -> None:
    j1, j2, j3, j4 = _seed_jobs()
    harness = await build_api_harness(jobs=[j1, j2, j3, j4])
    async with api_client(harness) as client:
        page = await client.get("/api/v1/jobs", params={"limit": 2, "offset": 1})
        bad_status = await client.get("/api/v1/jobs", params={"status": "teleported"})
        bad_limit = await client.get("/api/v1/jobs", params={"limit": 0})

    assert [job["id"] for job in page.json()] == [str(j4.id), str(j1.id)]
    _assert_error(bad_status, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    _assert_error(bad_limit, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_list_jobs_filters_by_latest_resume_track() -> None:
    j1, j2, _j3, _j4 = _seed_jobs()
    run = make_run_record(j2.id, resume_track=ResumeTrack.DATA_ENGINEERING)
    harness = await build_api_harness(jobs=[j1, j2], runs=[run])
    async with api_client(harness) as client:
        matching = await client.get(
            "/api/v1/jobs",
            params={"resume_track": "data_engineering"},
        )
        missing = await client.get(
            "/api/v1/jobs",
            params={"resume_track": "ai_ml_agentic"},
        )

    assert [job["id"] for job in matching.json()] == [str(j2.id)]
    assert missing.json() == []


async def test_job_detail_returns_logs_and_signed_artifact_urls() -> None:
    job = make_job(company="Acme", external_hash="5" * 64)
    run = make_run_record(
        job.id,
        resume_storage_path="runs/run-0001/resume_aaaaaaaaaaaaaaaa.pdf",
        screenshot_storage_path="runs/run-0001/final.webp",
    )
    harness = await build_api_harness(jobs=[job], runs=[run])
    async with api_client(harness) as client:
        response = await client.get(f"/api/v1/jobs/{job.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["job"]["id"] == str(job.id)
    assert len(body["application_logs"]) == 1
    assert body["application_logs"][0]["resume_track"] == ResumeTrack.SWE_BACKEND.value
    assert body["resume_pdf_url"] is not None
    assert "runs/run-0001/resume_aaaaaaaaaaaaaaaa.pdf" in body["resume_pdf_url"]
    assert "expires_in=900" in body["resume_pdf_url"]
    assert body["screenshot_url"] is not None
    assert "runs/run-0001/final.webp" in body["screenshot_url"]


async def test_job_detail_without_runs_has_null_artifact_urls() -> None:
    job = make_job(external_hash="6" * 64)
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        response = await client.get(f"/api/v1/jobs/{job.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["application_logs"] == []
    assert body["resume_pdf_url"] is None
    assert body["screenshot_url"] is None


async def test_job_detail_unknown_or_invalid_id() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        missing = await client.get("/api/v1/jobs/00000000-0000-0000-0000-000000000001")
        invalid = await client.get("/api/v1/jobs/not-a-uuid")

    _assert_error(missing, 404, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    _assert_error(invalid, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_patch_job_updates_crm_fields() -> None:
    job = make_job(external_hash="7" * 64)
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        starred = await client.patch(
            f"/api/v1/jobs/{job.id}",
            json={"is_starred": True, "apply_deadline": "2026-02-01T00:00:00Z"},
        )
        domain = await client.patch(
            f"/api/v1/jobs/{job.id}",
            json={"domain_tag": "data_engineering"},
        )
        status = await client.patch(f"/api/v1/jobs/{job.id}", json={"status": "interview"})

    assert starred.status_code == 200
    assert starred.json()["is_starred"] is True
    assert starred.json()["apply_deadline"].startswith("2026-02-01T00:00:00")
    assert domain.json()["domain_tag"] == DomainTag.DATA_ENGINEERING.value
    assert status.json()["status"] == JobStatus.INTERVIEW.value


async def test_patch_job_rejects_pipeline_statuses() -> None:
    job = make_job(external_hash="8" * 64)
    harness = await build_api_harness(jobs=[job])
    async with api_client(harness) as client:
        response = await client.patch(f"/api/v1/jobs/{job.id}", json={"status": "applied"})

    _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    stored = await harness.jobs.get_job(job.id)
    assert stored is not None
    assert stored.status is JobStatus.DISCOVERED


async def test_patch_job_unknown_returns_404() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.patch(
            "/api/v1/jobs/00000000-0000-0000-0000-000000000001",
            json={"is_starred": True},
        )

    _assert_error(response, 404, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_conversion_analytics_groups_cumulative_funnel() -> None:
    applied = make_job(
        company="A",
        domain_tag=DomainTag.SWE_BACKEND,
        external_hash="a" * 64,
        status=JobStatus.APPLIED,
    )
    oa = make_job(
        company="B",
        domain_tag=DomainTag.AI_ML_AGENTIC,
        external_hash="b" * 64,
        status=JobStatus.OA_RECEIVED,
    )
    interview = make_job(
        company="C",
        domain_tag=DomainTag.FULLSTACK,
        external_hash="c" * 64,
        status=JobStatus.INTERVIEW,
    )
    offer = make_job(
        company="D",
        domain_tag=DomainTag.DATA_ENGINEERING,
        external_hash="d" * 64,
        status=JobStatus.OFFER,
    )
    queued = make_job(company="E", external_hash="e" * 64, status=JobStatus.QUEUED)
    runs = [
        make_run_record(applied.id, resume_track=ResumeTrack.SWE_BACKEND),
        make_run_record(
            oa.id, resume_track=ResumeTrack.SWE_BACKEND, applied_at=NOW + timedelta(minutes=1)
        ),
        make_run_record(
            interview.id,
            resume_track=ResumeTrack.FULLSTACK,
            applied_at=NOW + timedelta(minutes=2),
        ),
        make_run_record(queued.id, resume_track=ResumeTrack.AI_ML_AGENTIC),
    ]
    harness = await build_api_harness(
        jobs=[applied, oa, interview, offer, queued],
        runs=runs,
    )
    async with api_client(harness) as client:
        response = await client.get("/api/v1/analytics/conversion")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == {"applied": 4, "oa_received": 3, "interview": 2, "offer": 1}
    assert body["by_resume_track"]["swe_backend"] == {
        "applied": 2,
        "oa_received": 1,
        "interview": 0,
        "offer": 0,
    }
    assert body["by_resume_track"]["fullstack"] == {
        "applied": 1,
        "oa_received": 1,
        "interview": 1,
        "offer": 0,
    }
    assert body["by_resume_track"]["unknown"] == {
        "applied": 1,
        "oa_received": 1,
        "interview": 1,
        "offer": 1,
    }
    assert body["by_domain_tag"]["data_engineering"]["offer"] == 1
    assert "queued" not in body["by_resume_track"]
    assert body["by_ats_provider"]
