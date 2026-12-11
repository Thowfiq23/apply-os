"""Offline tests for vault, chunk, resume-preview, and Q&A memory routes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from apply_os.domain.models import (
    ApplyErrorCode,
    ExperienceCategory,
    ResumeTrack,
    TrackScope,
)
from apply_os.resume.compiler import TypstCompileError
from tests.unit.api_factories import (
    RecordingResumeCompiler,
    api_client,
    build_api_harness,
    make_chunk,
    make_qa_memory,
)
from tests.unit.domain_factories import make_profile

if TYPE_CHECKING:
    import httpx

pytestmark = pytest.mark.unit


def _assert_error(
    response: httpx.Response,
    status_code: int,
    error_code: ApplyErrorCode,
) -> dict[str, Any]:
    assert response.status_code == status_code
    body: dict[str, Any] = response.json()
    assert body["error_code"] == error_code.value
    assert set(body) == {"detail", "error_code", "issues"}
    return body


async def test_get_vault_returns_profile_and_active_chunk_count() -> None:
    harness = await build_api_harness(
        chunks=[
            make_chunk(title="Active project"),
            make_chunk(title="Soft deleted", is_active=False),
        ],
    )
    async with api_client(harness) as client:
        response = await client.get("/api/v1/vault")

    assert response.status_code == 200
    body = response.json()
    assert body["full_name"] == "Ada Lovelace"
    assert body["email"] == "ada@example.com"
    assert body["profile_json"]["degree_legal_title"] == (
        "B.Tech in Artificial Intelligence and Data Science"
    )
    assert body["active_chunk_count"] == 1


async def test_get_vault_without_configuration_returns_typed_404() -> None:
    harness = await build_api_harness(seed_vault=False)
    async with api_client(harness) as client:
        response = await client.get("/api/v1/vault")

    body = _assert_error(response, 404, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    assert body["detail"] == "knowledge vault is not configured"


async def test_put_vault_patches_only_provided_fields() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.put("/api/v1/vault", json={"full_name": "Grace Hopper"})

    assert response.status_code == 200
    body = response.json()
    assert body["full_name"] == "Grace Hopper"
    assert body["email"] == "ada@example.com"
    assert body["updated_at"] is not None


async def test_put_vault_creates_initial_row_with_safe_defaults_when_empty() -> None:
    harness = await build_api_harness(seed_vault=False)
    async with api_client(harness) as client:
        created = await client.put("/api/v1/vault", json={})
        fetched = await client.get("/api/v1/vault")

    assert created.status_code == 200
    body = created.json()
    assert body["full_name"] == ""
    assert body["email"] == ""
    assert body["profile_json"]["degree_legal_title"] == ""
    assert body["profile_json"]["track_coursework"] == {track.value: [] for track in ResumeTrack}
    assert body["preferences_json"]["target_domains"] == []
    assert body["base_typst_template"] == "= Resume"
    assert body["active_chunk_count"] == 0
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]
    assert await harness.vault.get_vault() is not None


async def test_put_vault_creates_initial_row_with_submitted_profile() -> None:
    harness = await build_api_harness(seed_vault=False)
    profile = make_profile(degree_legal_title="B.Tech in Computer Science and Engineering")
    async with api_client(harness) as client:
        created = await client.put(
            "/api/v1/vault",
            json={
                "full_name": "Grace Hopper",
                "email": "grace@example.com",
                "location_city": "Arlington",
                "location_country": "United States",
                "profile_json": profile.model_dump(mode="json"),
            },
        )
        patched = await client.put("/api/v1/vault", json={"phone": "+1 555 0100"})

    assert created.status_code == 200
    body = created.json()
    assert body["full_name"] == "Grace Hopper"
    assert body["profile_json"]["degree_legal_title"] == (
        "B.Tech in Computer Science and Engineering"
    )
    assert patched.status_code == 200
    assert patched.json()["id"] == body["id"]
    assert patched.json()["phone"] == "+1 555 0100"


async def test_put_vault_rejects_unknown_top_level_field() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.put("/api/v1/vault", json={"api_key": "sk-secret"})

    body = _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    assert any("api_key" in issue["loc"] for issue in body["issues"])
    assert "sk-secret" not in response.text


async def test_put_vault_enforces_strict_nested_profile_types() -> None:
    profile = make_profile().model_dump(mode="json")
    profile["is_current_student"] = "yes"
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.put("/api/v1/vault", json={"profile_json": profile})

    body = _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    assert any("is_current_student" in ".".join(issue["loc"]) for issue in body["issues"])


async def test_put_vault_rejects_unknown_nested_profile_field() -> None:
    profile = make_profile().model_dump(mode="json")
    profile["invented_degree"] = "PhD"
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.put("/api/v1/vault", json={"profile_json": profile})

    _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_list_chunks_filters_category_and_track_tag() -> None:
    project = make_chunk(
        title="Backend project",
        category=ExperienceCategory.PROJECT,
        track_tags=[ResumeTrack.SWE_BACKEND],
    )
    internship = make_chunk(
        title="Fullstack internship",
        category=ExperienceCategory.INTERNSHIP,
        track_tags=[ResumeTrack.FULLSTACK],
    )
    harness = await build_api_harness(chunks=[project, internship])
    async with api_client(harness) as client:
        response = await client.get(
            "/api/v1/vault/chunks",
            params={"category": "project", "track_tag": "swe_backend"},
        )

    assert response.status_code == 200
    body = response.json()
    assert [chunk["title"] for chunk in body] == ["Backend project"]


async def test_list_chunks_rejects_unknown_category() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.get("/api/v1/vault/chunks", params={"category": "bogus"})

    _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_create_chunk_persists_embedding_and_returns_201() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/vault/chunks",
            json={
                "category": "internship",
                "title": "Backend Intern",
                "content": "Built typed FastAPI endpoints.",
                "organization": "Acme",
                "track_tags": ["swe_backend"],
                "metrics_json": [{"name": "latency", "value": 12}],
            },
        )
        vault = await client.get("/api/v1/vault")

    assert response.status_code == 201
    body = response.json()
    assert body["title"] == "Backend Intern"
    assert body["is_active"] is True
    assert len(body["embedding"]) == 384
    assert vault.json()["active_chunk_count"] == 1


async def test_create_chunk_rejects_extra_fields() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/vault/chunks",
            json={
                "category": "project",
                "title": "Project",
                "content": "Content",
                "invented_metric": "1000 users",
            },
        )

    _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_create_chunk_rejects_empty_title() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/vault/chunks",
            json={"category": "project", "title": "", "content": "Content"},
        )

    _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_patch_chunk_updates_content_and_timestamp() -> None:
    chunk = make_chunk(title="Original title", content="Original content.")
    harness = await build_api_harness(chunks=[chunk])
    harness.clock.advance(minutes=5)
    async with api_client(harness) as client:
        response = await client.patch(
            f"/api/v1/vault/chunks/{chunk.id}",
            json={"content": "Updated verified content."},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["content"] == "Updated verified content."
    assert body["title"] == "Original title"
    assert body["updated_at"] != body["created_at"]
    assert len(body["embedding"]) == 384


async def test_patch_chunk_missing_returns_404() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.patch(
            "/api/v1/vault/chunks/00000000-0000-0000-0000-000000000001",
            json={"content": "Updated."},
        )

    _assert_error(response, 404, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_patch_chunk_invalid_uuid_returns_422() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.patch("/api/v1/vault/chunks/not-a-uuid", json={"content": "x"})

    _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_delete_chunk_soft_deletes_and_hides_from_lists() -> None:
    chunk = make_chunk(title="Disposable")
    harness = await build_api_harness(chunks=[chunk])
    async with api_client(harness) as client:
        deleted = await client.delete(f"/api/v1/vault/chunks/{chunk.id}")
        chunks = await client.get("/api/v1/vault/chunks")
        vault = await client.get("/api/v1/vault")
        again = await client.delete(f"/api/v1/vault/chunks/{chunk.id}")

    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True}
    assert chunks.json() == []
    assert vault.json()["active_chunk_count"] == 0
    assert again.status_code == 200
    assert again.json() == {"deleted": True}


async def test_delete_chunk_invalid_uuid_returns_422() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.delete("/api/v1/vault/chunks/not-a-uuid")

    _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_delete_chunk_unknown_id_returns_404() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.delete("/api/v1/vault/chunks/00000000-0000-0000-0000-000000000001")

    _assert_error(response, 404, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_resume_preview_streams_pdf_and_selects_track() -> None:
    harness = await build_api_harness(chunks=[make_chunk(title="Agentic project")])
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/vault/resume/preview",
            json={
                "resume_track": "ai_ml_agentic",
                "jd_text": "Build agentic LLM systems with LangGraph.",
            },
        )

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert "preview_ai_ml_agentic.pdf" in response.headers["content-disposition"]
    assert response.content == harness.compiler.pdf_bytes
    plan = harness.compiler.requests[0][1]
    assert plan.resume_track is ResumeTrack.AI_ML_AGENTIC


async def test_resume_preview_compile_failure_returns_typed_422() -> None:
    compiler = RecordingResumeCompiler(error=TypstCompileError("internal template crash"))
    harness = await build_api_harness(compiler=compiler)
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/vault/resume/preview",
            json={"resume_track": "swe_backend"},
        )

    body = _assert_error(response, 422, ApplyErrorCode.TYPST_COMPILE_ERROR)
    assert "internal template crash" not in str(body)


async def test_resume_preview_without_vault_returns_404() -> None:
    harness = await build_api_harness(seed_vault=False)
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/vault/resume/preview",
            json={"resume_track": "swe_backend"},
        )

    _assert_error(response, 404, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_resume_preview_rejects_unknown_track() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        response = await client.post(
            "/api/v1/vault/resume/preview",
            json={"resume_track": "sales"},
        )

    _assert_error(response, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_list_qa_memory_includes_all_scope_when_filtered() -> None:
    all_scope = make_qa_memory(question="All tracks", track_scope=TrackScope.ALL)
    swe_scope = make_qa_memory(question="Backend only", track_scope=TrackScope.SWE_BACKEND)
    fullstack_scope = make_qa_memory(question="Fullstack only", track_scope=TrackScope.FULLSTACK)
    harness = await build_api_harness(qa_memories=[all_scope, swe_scope, fullstack_scope])
    async with api_client(harness) as client:
        response = await client.get(
            "/api/v1/qa-memory",
            params={"track_scope": "swe_backend"},
        )
        unfiltered = await client.get("/api/v1/qa-memory")

    assert response.status_code == 200
    questions = {memory["canonical_question"] for memory in response.json()}
    assert questions == {"All tracks", "Backend only"}
    assert len(unfiltered.json()) == 3


async def test_patch_qa_memory_approves_and_edits_answer() -> None:
    memory = make_qa_memory(question="Why us?", answer="Draft.", approved_by_user=False)
    harness = await build_api_harness(qa_memories=[memory])
    async with api_client(harness) as client:
        response = await client.patch(
            f"/api/v1/qa-memory/{memory.id}",
            json={"answer_text": "Reviewed answer.", "approved_by_user": True},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["answer_text"] == "Reviewed answer."
    assert body["approved_by_user"] is True
    assert body["canonical_question"] == "Why us?"


async def test_patch_qa_memory_missing_and_invalid_ids() -> None:
    harness = await build_api_harness()
    async with api_client(harness) as client:
        missing = await client.patch(
            "/api/v1/qa-memory/00000000-0000-0000-0000-000000000001",
            json={"approved_by_user": True},
        )
        invalid = await client.patch(
            "/api/v1/qa-memory/not-a-uuid",
            json={"approved_by_user": True},
        )

    _assert_error(missing, 404, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
    _assert_error(invalid, 422, ApplyErrorCode.CRITIC_VALIDATION_FAILED)


async def test_delete_qa_memory_removes_entry() -> None:
    memory = make_qa_memory(question="Remove me")
    harness = await build_api_harness(qa_memories=[memory])
    async with api_client(harness) as client:
        deleted = await client.delete(f"/api/v1/qa-memory/{memory.id}")
        remaining = await client.get("/api/v1/qa-memory")
        again = await client.delete(f"/api/v1/qa-memory/{memory.id}")

    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True}
    assert remaining.json() == []
    _assert_error(again, 404, ApplyErrorCode.CRITIC_VALIDATION_FAILED)
