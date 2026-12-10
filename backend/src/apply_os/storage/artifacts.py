"""Private Supabase Storage archival for resumes and screenshots.

Only object paths are stored in Postgres. Screenshots must be WebP and strictly
smaller than 80 KB; PDFs must carry a valid ``%PDF-`` signature. The Supabase SDK
is synchronous, so every call is offloaded with :func:`asyncio.to_thread`.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import re
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import Field, field_validator

from apply_os.domain.models import StrictModel

if TYPE_CHECKING:
    from apply_os.config import Settings

__all__ = [
    "ARTIFACTS_BUCKET",
    "MAX_SCREENSHOT_BYTES",
    "ArtifactKind",
    "ArtifactRef",
    "ArtifactStore",
    "ArtifactStoreError",
    "ArtifactUploadError",
    "ArtifactValidationError",
    "InMemoryArtifactStore",
    "PersistedArtifacts",
    "SupabaseArtifactStore",
    "build_resume_path",
    "build_screenshot_path",
    "persist_run_artifacts",
]

ARTIFACTS_BUCKET = "applyos-artifacts"
MAX_SCREENSHOT_BYTES = 80 * 1024
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class ArtifactKind(StrEnum):
    RESUME_PDF = "resume_pdf"
    SCREENSHOT_WEBP = "screenshot_webp"


class ArtifactStoreError(RuntimeError):
    """Base class for typed, non-silent artifact failures."""

    error_code: str = "ARTIFACT_STORAGE_FAILED"


class ArtifactValidationError(ArtifactStoreError, ValueError):
    """The local artifact cannot be safely archived."""


class ArtifactUploadError(ArtifactStoreError):
    """The remote storage boundary rejected an upload."""


class ArtifactRef(StrictModel):
    """Location of one archived object; contains no local filesystem path."""

    kind: ArtifactKind
    bucket: str
    path: str
    content_type: str
    size_bytes: int = Field(ge=0)

    @field_validator("bucket", "path", "content_type")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("artifact location fields must not be blank")
        return value


class ArtifactStore(Protocol):
    """Injected storage boundary used by the run service and worker adapters."""

    async def upload_resume(
        self,
        *,
        run_id: str,
        pdf_bytes: bytes,
        variant_hash: str,
    ) -> ArtifactRef: ...

    async def upload_screenshot(
        self,
        *,
        run_id: str,
        webp_bytes: bytes,
    ) -> ArtifactRef: ...

    async def create_signed_url(
        self,
        path: str,
        *,
        expires_in_seconds: int = 900,
    ) -> str: ...


class PersistedArtifacts(StrictModel):
    """Storage references produced after a completed application run."""

    resume: ArtifactRef | None = None
    screenshot: ArtifactRef | None = None


def _validate_run_id(run_id: str) -> None:
    if _RUN_ID_RE.fullmatch(run_id) is None:
        raise ArtifactValidationError(
            "run_id must be 1-128 characters of letters, digits, underscores, or hyphens"
        )


def _validate_hash(variant_hash: str) -> None:
    if _HASH_RE.fullmatch(variant_hash) is None:
        raise ArtifactValidationError("resume variant hash must be a lowercase sha256 hex digest")


def _validate_pdf(pdf_bytes: bytes) -> None:
    if not pdf_bytes.startswith(b"%PDF-"):
        raise ArtifactValidationError("resume artifact must be a PDF")


def _validate_webp(webp_bytes: bytes) -> None:
    if len(webp_bytes) == 0 or len(webp_bytes) >= MAX_SCREENSHOT_BYTES:
        raise ArtifactValidationError(
            f"screenshot must be non-empty and strictly smaller than {MAX_SCREENSHOT_BYTES} bytes"
        )
    if len(webp_bytes) < 16 or webp_bytes[:4] != b"RIFF" or webp_bytes[8:12] != b"WEBP":
        raise ArtifactValidationError("screenshot must be a WebP RIFF container")
    if webp_bytes[12:16] not in {b"VP8 ", b"VP8L", b"VP8X"}:
        raise ArtifactValidationError("screenshot must contain a VP8/VP8L/VP8X chunk")


def build_resume_path(run_id: str, variant_hash: str) -> str:
    _validate_run_id(run_id)
    _validate_hash(variant_hash)
    return f"runs/{run_id}/resume_{variant_hash[:16]}.pdf"


def build_screenshot_path(run_id: str) -> str:
    _validate_run_id(run_id)
    return f"runs/{run_id}/final.webp"


def _resume_ref(run_id: str, pdf_bytes: bytes, variant_hash: str) -> ArtifactRef:
    _validate_pdf(pdf_bytes)
    return ArtifactRef(
        kind=ArtifactKind.RESUME_PDF,
        bucket=ARTIFACTS_BUCKET,
        path=build_resume_path(run_id, variant_hash),
        content_type="application/pdf",
        size_bytes=len(pdf_bytes),
    )


def _screenshot_ref(run_id: str, webp_bytes: bytes) -> ArtifactRef:
    _validate_webp(webp_bytes)
    return ArtifactRef(
        kind=ArtifactKind.SCREENSHOT_WEBP,
        bucket=ARTIFACTS_BUCKET,
        path=build_screenshot_path(run_id),
        content_type="image/webp",
        size_bytes=len(webp_bytes),
    )


class InMemoryArtifactStore:
    """Deterministic offline double for unit tests and dry runs."""

    def __init__(self) -> None:
        self._objects: dict[str, bytes] = {}
        self.uploads: list[ArtifactRef] = []

    def get(self, path: str) -> bytes | None:
        payload = self._objects.get(path)
        return None if payload is None else bytes(payload)

    async def upload_resume(
        self,
        *,
        run_id: str,
        pdf_bytes: bytes,
        variant_hash: str,
    ) -> ArtifactRef:
        ref = _resume_ref(run_id, pdf_bytes, variant_hash)
        self._objects[ref.path] = bytes(pdf_bytes)
        self.uploads.append(ref)
        return ref

    async def upload_screenshot(
        self,
        *,
        run_id: str,
        webp_bytes: bytes,
    ) -> ArtifactRef:
        ref = _screenshot_ref(run_id, webp_bytes)
        self._objects[ref.path] = bytes(webp_bytes)
        self.uploads.append(ref)
        return ref

    async def create_signed_url(
        self,
        path: str,
        *,
        expires_in_seconds: int = 900,
    ) -> str:
        if not path.strip():
            raise ArtifactValidationError("artifact path must not be blank")
        if expires_in_seconds < 1:
            raise ArtifactValidationError("expires_in_seconds must be positive")
        return f"https://storage.local/{ARTIFACTS_BUCKET}/{path}?expires_in={expires_in_seconds}"


class SupabaseArtifactStore:
    """Supabase Storage adapter targeting the private artifact bucket."""

    def __init__(self, client: Any, bucket: str = ARTIFACTS_BUCKET) -> None:
        if not bucket.strip():
            raise ValueError("artifact bucket must not be blank")
        self._client = client
        self._bucket = bucket

    @classmethod
    def from_settings(cls, settings: Settings) -> SupabaseArtifactStore:
        if not settings.supabase_url:
            raise ValueError("SUPABASE_URL must be configured for artifact storage")
        key = settings.supabase_service_role_key.get_secret_value()
        if not key:
            raise ValueError("SUPABASE_SERVICE_ROLE_KEY must be configured for artifact storage")
        from supabase import create_client

        client = create_client(settings.supabase_url, key)
        return cls(client, bucket=settings.supabase_storage_bucket)

    def _upload_sync(self, path: str, payload: bytes, content_type: str) -> None:
        try:
            self._client.storage.from_(self._bucket).upload(
                path,
                payload,
                {
                    "content-type": content_type,
                    "upsert": "true",
                },
            )
        except Exception as exc:
            raise ArtifactUploadError(f"Supabase upload failed for {path}") from exc

    async def upload_resume(
        self,
        *,
        run_id: str,
        pdf_bytes: bytes,
        variant_hash: str,
    ) -> ArtifactRef:
        ref = _resume_ref(run_id, pdf_bytes, variant_hash)
        await asyncio.to_thread(self._upload_sync, ref.path, pdf_bytes, ref.content_type)
        return ref

    async def upload_screenshot(
        self,
        *,
        run_id: str,
        webp_bytes: bytes,
    ) -> ArtifactRef:
        ref = _screenshot_ref(run_id, webp_bytes)
        await asyncio.to_thread(self._upload_sync, ref.path, webp_bytes, ref.content_type)
        return ref

    def _signed_url_sync(self, path: str, expires_in_seconds: int) -> str:
        if not path.strip():
            raise ArtifactValidationError("artifact path must not be blank")
        if expires_in_seconds < 1:
            raise ArtifactValidationError("expires_in_seconds must be positive")
        try:
            result = self._client.storage.from_(self._bucket).create_signed_url(
                path,
                expires_in_seconds,
            )
        except Exception as exc:
            raise ArtifactUploadError(f"Supabase signed URL failed for {path}") from exc

        if isinstance(result, str) and result:
            return result
        if isinstance(result, dict):
            for key in ("signedURL", "signed_url", "signedUrl"):
                value = result.get(key)
                if isinstance(value, str) and value:
                    return value
        raise ArtifactUploadError(f"Supabase signed URL payload was invalid for {path}")

    async def create_signed_url(
        self,
        path: str,
        *,
        expires_in_seconds: int = 900,
    ) -> str:
        return await asyncio.to_thread(self._signed_url_sync, path, expires_in_seconds)

    def _delete_sync(self, path: str) -> None:
        if not path.strip():
            raise ArtifactValidationError("artifact path must not be blank")
        try:
            self._client.storage.from_(self._bucket).remove([path])
        except Exception as exc:
            raise ArtifactUploadError(f"Supabase delete failed for {path}") from exc

    async def delete_object(self, path: str) -> None:
        """Remove one archived object; used by integration cleanup and pruning."""
        await asyncio.to_thread(self._delete_sync, path)


async def _read_bytes(path: str) -> bytes:
    try:
        return await asyncio.to_thread(Path(path).read_bytes)
    except OSError as exc:
        raise ArtifactValidationError(f"resume artifact is unreadable: {path}") from exc


async def persist_run_artifacts(
    *,
    store: ArtifactStore,
    run_id: str,
    resume_path: str,
    resume_variant_hash: str,
    screenshot_webp_b64: str | None,
) -> PersistedArtifacts:
    """Archive the compiled PDF and final WebP from a completed graph state."""
    resume_ref: ArtifactRef | None = None
    screenshot_ref: ArtifactRef | None = None

    if resume_path:
        payload = await _read_bytes(resume_path)
        resume_ref = await store.upload_resume(
            run_id=run_id,
            pdf_bytes=payload,
            variant_hash=resume_variant_hash,
        )

    if screenshot_webp_b64:
        try:
            screenshot_bytes = base64.b64decode(screenshot_webp_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ArtifactValidationError("screenshot payload is not valid base64") from exc
        screenshot_ref = await store.upload_screenshot(
            run_id=run_id,
            webp_bytes=screenshot_bytes,
        )

    return PersistedArtifacts(resume=resume_ref, screenshot=screenshot_ref)
