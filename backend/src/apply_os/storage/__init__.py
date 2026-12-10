"""Injectable Supabase Storage boundary for private application artifacts."""

from __future__ import annotations

from apply_os.storage.artifacts import (
    ARTIFACTS_BUCKET,
    MAX_SCREENSHOT_BYTES,
    ArtifactKind,
    ArtifactRef,
    ArtifactStore,
    ArtifactStoreError,
    ArtifactUploadError,
    ArtifactValidationError,
    InMemoryArtifactStore,
    PersistedArtifacts,
    SupabaseArtifactStore,
    build_resume_path,
    build_screenshot_path,
    persist_run_artifacts,
)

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
