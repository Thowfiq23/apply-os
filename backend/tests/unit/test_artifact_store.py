"""Offline tests for artifact archival with an injectable storage boundary."""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Any

import pytest

from apply_os.storage import (
    ARTIFACTS_BUCKET,
    MAX_SCREENSHOT_BYTES,
    ArtifactValidationError,
    InMemoryArtifactStore,
    SupabaseArtifactStore,
    build_resume_path,
    build_screenshot_path,
    persist_run_artifacts,
)

if TYPE_CHECKING:
    from pathlib import Path

_HASH = "a" * 64


def _pdf() -> bytes:
    return b"%PDF-1.4\nApplyOS offline resume\n%%EOF\n"


def _webp(total_bytes: int = 128) -> bytes:
    payload = b"VP8 " + b"\x00" * max(0, total_bytes - 12)
    return b"RIFF" + (len(payload) + 4).to_bytes(4, "little") + b"WEBP" + payload


class _FakeBucket:
    def __init__(self) -> None:
        self.calls: list[tuple[str, bytes, dict[str, str] | None]] = []
        self.bucket: str | None = None

    def from_(self, bucket: str) -> _FakeBucket:
        self.bucket = bucket
        return self

    def upload(
        self,
        path: str,
        payload: bytes,
        file_options: dict[str, str] | None = None,
    ) -> dict[str, str]:
        self.calls.append((path, payload, file_options))
        return {"path": path}


class _FakeSupabaseClient:
    def __init__(self) -> None:
        self.storage = _FakeBucket()


async def test_in_memory_artifact_store_archives_pdf_and_webp() -> None:
    store = InMemoryArtifactStore()
    resume = await store.upload_resume(
        run_id="run-1",
        pdf_bytes=_pdf(),
        variant_hash=_HASH,
    )
    screenshot = await store.upload_screenshot(run_id="run-1", webp_bytes=_webp())

    assert resume.bucket == ARTIFACTS_BUCKET
    assert resume.path == f"runs/run-1/resume_{_HASH[:16]}.pdf"
    assert resume.content_type == "application/pdf"
    assert screenshot.path == "runs/run-1/final.webp"
    assert screenshot.content_type == "image/webp"
    assert store.get(resume.path) == _pdf()
    assert store.get(screenshot.path) == _webp()
    assert [item.path for item in store.uploads] == [resume.path, screenshot.path]


async def test_screenshot_must_be_webp_under_eighty_kilobytes() -> None:
    store = InMemoryArtifactStore()
    with pytest.raises(ArtifactValidationError):
        await store.upload_screenshot(
            run_id="run-1",
            webp_bytes=_webp(MAX_SCREENSHOT_BYTES),
        )

    with pytest.raises(ArtifactValidationError):
        await store.upload_screenshot(run_id="run-1", webp_bytes=b"RIFFxxxxWEBP")

    with pytest.raises(ArtifactValidationError):
        await store.upload_screenshot(run_id="run-1", webp_bytes=b"not-a-webp")


async def test_pdf_signature_and_run_id_are_validated() -> None:
    store = InMemoryArtifactStore()
    with pytest.raises(ArtifactValidationError):
        await store.upload_resume(run_id="run-1", pdf_bytes=b"not-a-pdf", variant_hash=_HASH)
    with pytest.raises(ArtifactValidationError):
        await store.upload_resume(run_id="../escape", pdf_bytes=_pdf(), variant_hash=_HASH)
    with pytest.raises(ArtifactValidationError):
        await store.upload_resume(run_id="run-1", pdf_bytes=_pdf(), variant_hash="short")


def test_paths_are_deterministic_and_contain_no_pii() -> None:
    assert build_resume_path("run-1", _HASH) == f"runs/run-1/resume_{_HASH[:16]}.pdf"
    assert build_screenshot_path("run-1") == "runs/run-1/final.webp"
    assert "thowfiq" not in build_resume_path("run-1", _HASH)


async def test_supabase_store_targets_private_bucket_and_offloads_sdk_calls() -> None:
    client = _FakeSupabaseClient()
    store = SupabaseArtifactStore(client)

    resume = await store.upload_resume(run_id="run-1", pdf_bytes=_pdf(), variant_hash=_HASH)
    screenshot = await store.upload_screenshot(run_id="run-1", webp_bytes=_webp())

    bucket = client.storage
    assert bucket.bucket == ARTIFACTS_BUCKET
    assert [path for path, _, _ in bucket.calls] == [resume.path, screenshot.path]
    assert bucket.calls[0][1] == _pdf()
    assert bucket.calls[0][2] == {
        "content-type": "application/pdf",
        "upsert": "true",
    }
    assert bucket.calls[1][2] == {
        "content-type": "image/webp",
        "upsert": "true",
    }


async def test_persist_run_artifacts_reads_local_pdf_and_state_screenshot(
    tmp_path: Path,
) -> None:
    pdf_path = tmp_path / "resume.pdf"
    pdf_path.write_bytes(_pdf())
    store = InMemoryArtifactStore()
    screenshot_b64 = base64.b64encode(_webp()).decode("ascii")

    persisted = await persist_run_artifacts(
        store=store,
        run_id="run-1",
        resume_path=str(pdf_path),
        resume_variant_hash=_HASH,
        screenshot_webp_b64=screenshot_b64,
    )

    assert persisted.resume is not None
    assert persisted.screenshot is not None
    assert persisted.resume.path == f"runs/run-1/resume_{_HASH[:16]}.pdf"
    assert persisted.screenshot.path == "runs/run-1/final.webp"


async def test_persist_run_artifacts_skips_missing_optional_artifacts() -> None:
    persisted = await persist_run_artifacts(
        store=InMemoryArtifactStore(),
        run_id="run-1",
        resume_path="",
        resume_variant_hash="",
        screenshot_webp_b64=None,
    )

    assert persisted.resume is None
    assert persisted.screenshot is None


async def test_persist_run_artifacts_rejects_invalid_base64() -> None:
    with pytest.raises(ArtifactValidationError):
        await persist_run_artifacts(
            store=InMemoryArtifactStore(),
            run_id="run-1",
            resume_path="",
            resume_variant_hash="",
            screenshot_webp_b64="not-base64!",
        )


def test_supabase_from_settings_requires_credentials() -> None:
    class _Settings:
        supabase_url = ""
        supabase_service_role_key: Any = None
        supabase_storage_bucket = ARTIFACTS_BUCKET

    with pytest.raises(ValueError):
        SupabaseArtifactStore.from_settings(_Settings())  # type: ignore[arg-type]
