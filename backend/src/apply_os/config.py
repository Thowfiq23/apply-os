"""Strict environment configuration for ApplyOS.

All values come from process environment variables or a local ``.env`` file.
Secrets are wrapped in :class:`pydantic.SecretStr` so accidental ``repr`` or log
calls cannot reveal credentials.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from apply_os.domain.models import RunMode

__all__ = ["OtpMode", "Settings", "get_settings"]


class OtpMode(StrEnum):
    """OTP acquisition strategy; HITL disables email integration entirely."""

    HITL = "HITL"
    LOCAL_IMAP = "LOCAL_IMAP"


_CorsOrigins = Annotated[list[str], NoDecode]
_VALID_LOG_LEVELS = frozenset({"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG", "NOTSET"})


class Settings(BaseSettings):
    """Environment-backed settings matching ``.env.example`` exactly.

    Extra keys are rejected. Environment input is intentionally decoded in lax
    mode because every value arrives as a string from the OS; domain models stay
    strict.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="forbid",
        validate_default=True,
    )

    # --- Runtime Mode ---
    app_env: str = "development"
    log_level: str = "INFO"
    default_run_mode: RunMode = RunMode.DRY_RUN
    trace_dir: Path = Path("./data/traces")
    resume_output_dir: Path = Path("./data/resumes")
    screenshot_dir: Path = Path("./data/screenshots")

    # --- Database (Supabase Free Tier) ---
    database_url: SecretStr = SecretStr("")
    database_direct_url: SecretStr = SecretStr("")
    supabase_url: str = ""
    supabase_service_role_key: SecretStr = SecretStr("")
    supabase_access_token: SecretStr | None = None
    supabase_project_ref: str = ""
    supabase_storage_bucket: str = "applyos-artifacts"

    # --- LangGraph Security ---
    langgraph_strict_msgpack: bool = True

    # --- Multi-Provider Free LLM Keys ---
    groq_api_key: SecretStr = SecretStr("")
    groq_model_small: str = "openai/gpt-oss-20b"
    groq_model_large: str = "openai/gpt-oss-120b"
    groq_daily_token_budget: int = Field(default=200_000, ge=0)

    nvidia_api_key: SecretStr | None = None
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    nvidia_model_small: str = "nvidia/nemotron-3.5-lightning-30b-a3b"
    nvidia_model_large: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    nvidia_daily_token_budget: int = Field(default=500_000, ge=0)

    gemini_api_key: SecretStr = SecretStr("")
    gemini_model_flash: str = "gemini-3.8-flash"
    gemini_daily_token_budget: int = Field(default=800_000, ge=0)

    openrouter_api_key: SecretStr = SecretStr("")
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model_free: str = "openrouter/free"
    openrouter_daily_token_budget: int = Field(default=300_000, ge=0)

    quota_normal_ceiling_ratio: float = Field(default=0.80, gt=0, le=1)

    # --- Local Embeddings ---
    fastembed_model: str = "BAAI/bge-small-en-v1.5"
    fastembed_cache_dir: Path = Path("./data/models")

    # --- Browser Execution Ladder ---
    lightpanda_cdp_url: str = "ws://127.0.0.1:9222"
    patchright_profile_dir: Path = Path("./data/browser_profiles/default")
    patchright_headless: bool = False
    max_daily_applications: int = Field(default=25, ge=1)
    ats_min_cooldown_seconds: int = Field(default=45, ge=0)
    ats_max_cooldown_seconds: int = Field(default=120, ge=0)

    # --- Dedicated Job-Search Email OTP Listener (optional, read-only) ---
    otp_mode: OtpMode = OtpMode.HITL
    imap_host: str = "imap.gmail.com"
    imap_port: int = Field(default=993, ge=1, le=65_535)
    imap_job_email: str = ""
    imap_app_password: SecretStr = SecretStr("")
    otp_max_age_seconds: int = Field(default=180, gt=0)

    # --- Frontend ---
    next_public_api_base_url: str = "http://127.0.0.1:8000"
    cors_origins: _CorsOrigins = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in _VALID_LOG_LEVELS:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(_VALID_LOG_LEVELS)}")
        return normalized

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @model_validator(mode="after")
    def _validate_cooldown_bounds(self) -> Self:
        if self.ats_min_cooldown_seconds > self.ats_max_cooldown_seconds:
            raise ValueError(
                "ATS_MIN_COOLDOWN_SECONDS must be less than or equal to ATS_MAX_COOLDOWN_SECONDS"
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings singleton.

    Tests can call ``get_settings.cache_clear()`` after monkeypatching the
    environment, or construct ``Settings(_env_file=None)`` directly. Neither
    path requires a live ``.env`` file.
    """
    return Settings()
