"""Unit tests for strict environment-backed settings."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from pydantic import SecretStr, ValidationError

from apply_os.config import Settings, get_settings
from apply_os.domain.models import RunMode

if TYPE_CHECKING:
    from collections.abc import Iterator

_SENSITIVE_FIELDS = (
    "database_url",
    "database_direct_url",
    "supabase_service_role_key",
    "groq_api_key",
    "gemini_api_key",
    "openrouter_api_key",
    "imap_app_password",
)
_OPTIONAL_SECRET_FIELDS = ("nvidia_api_key", "supabase_access_token")


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Keep tests independent of the developer's shell and repository .env file."""
    monkeypatch.chdir(tmp_path)
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name.upper(), raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.unit
def test_defaults_match_env_example_safe_values() -> None:
    settings = Settings(_env_file=None)

    assert settings.app_env == "development"
    assert settings.log_level == "INFO"
    assert settings.default_run_mode is RunMode.DRY_RUN
    assert settings.trace_dir == Path("./data/traces")
    assert settings.resume_output_dir == Path("./data/resumes")
    assert settings.screenshot_dir == Path("./data/screenshots")

    assert settings.supabase_storage_bucket == "applyos-artifacts"
    assert settings.langgraph_strict_msgpack is True

    assert settings.groq_model_small == "openai/gpt-oss-20b"
    assert settings.groq_model_large == "openai/gpt-oss-120b"
    assert settings.groq_daily_token_budget == 200_000
    assert settings.nvidia_api_key is None
    assert settings.nvidia_base_url == "https://integrate.api.nvidia.com/v1"
    assert settings.nvidia_model_small == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert settings.nvidia_model_large == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert settings.nvidia_daily_token_budget == 500_000
    assert settings.gemini_model_flash == "gemini-3.8-flash"
    assert settings.gemini_daily_token_budget == 800_000
    assert settings.openrouter_base_url == "https://openrouter.ai/api/v1"
    assert settings.openrouter_model_free == "openrouter/free"
    assert settings.openrouter_daily_token_budget == 300_000
    assert settings.quota_normal_ceiling_ratio == pytest.approx(0.80)
    assert settings.supabase_project_ref == ""
    assert settings.supabase_access_token is None

    assert settings.fastembed_model == "BAAI/bge-small-en-v1.5"
    assert settings.fastembed_cache_dir == Path("./data/models")

    assert settings.lightpanda_cdp_url == "ws://127.0.0.1:9222"
    assert settings.patchright_profile_dir == Path("./data/browser_profiles/default")
    assert settings.patchright_headless is False
    assert settings.max_daily_applications == 25
    assert settings.ats_min_cooldown_seconds == 45
    assert settings.ats_max_cooldown_seconds == 120

    assert settings.otp_mode.value == "HITL"
    assert settings.imap_host == "imap.gmail.com"
    assert settings.imap_port == 993
    assert settings.otp_max_age_seconds == 180

    assert settings.next_public_api_base_url == "http://127.0.0.1:8000"
    assert settings.cors_origins == ["http://localhost:3000", "http://127.0.0.1:3000"]


@pytest.mark.unit
def test_all_credentials_and_database_urls_are_secret_str() -> None:
    settings = Settings(_env_file=None)

    for field_name in _SENSITIVE_FIELDS:
        assert isinstance(getattr(settings, field_name), SecretStr), field_name


@pytest.mark.unit
def test_optional_secrets_default_to_none_and_wrap_env_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(_env_file=None)
    for field_name in _OPTIONAL_SECRET_FIELDS:
        assert getattr(settings, field_name) is None, field_name

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi_unit_test_key")
    monkeypatch.setenv("SUPABASE_ACCESS_TOKEN", "sbp_unit_test_token")
    overridden = Settings(_env_file=None)

    for field_name in _OPTIONAL_SECRET_FIELDS:
        value = getattr(overridden, field_name)
        assert isinstance(value, SecretStr), field_name


@pytest.mark.unit
def test_environment_overrides_are_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DEFAULT_RUN_MODE", "CO_PILOT")
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "false")
    monkeypatch.setenv("MAX_DAILY_APPLICATIONS", "40")
    monkeypatch.setenv("QUOTA_NORMAL_CEILING_RATIO", "0.75")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_unit_test_key")
    monkeypatch.setenv("CORS_ORIGINS", "https://console.example.dev,http://localhost:3000")

    settings = Settings(_env_file=None)

    assert settings.app_env == "test"
    assert settings.default_run_mode is RunMode.CO_PILOT
    assert settings.langgraph_strict_msgpack is False
    assert settings.max_daily_applications == 40
    assert settings.quota_normal_ceiling_ratio == pytest.approx(0.75)
    assert settings.groq_api_key.get_secret_value() == "gsk_unit_test_key"
    assert settings.cors_origins == ["https://console.example.dev", "http://localhost:3000"]


@pytest.mark.unit
def test_unknown_settings_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, totally_unknown_setting="nope")


@pytest.mark.unit
@pytest.mark.parametrize("ratio", ["0", "-0.1", "1.01"])
def test_quota_ratio_must_be_within_open_closed_unit_interval(
    monkeypatch: pytest.MonkeyPatch, ratio: str
) -> None:
    monkeypatch.setenv("QUOTA_NORMAL_CEILING_RATIO", ratio)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.unit
def test_cooldown_bounds_are_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATS_MIN_COOLDOWN_SECONDS", "200")
    monkeypatch.setenv("ATS_MAX_COOLDOWN_SECONDS", "100")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.unit
def test_invalid_run_mode_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEFAULT_RUN_MODE", "SUBMIT_NOW")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.unit
def test_get_settings_is_cached_and_can_be_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    first = get_settings()
    second = get_settings()
    assert first is second

    monkeypatch.setenv("APP_ENV", "test")
    assert get_settings().app_env == "development"

    get_settings.cache_clear()
    assert get_settings().app_env == "test"
