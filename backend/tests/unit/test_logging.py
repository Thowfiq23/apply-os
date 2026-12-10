"""Unit tests for structured JSON logging and deterministic secret redaction."""

from __future__ import annotations

import io
import json
from typing import TYPE_CHECKING, cast

import pytest
import structlog
from pydantic import SecretStr

from apply_os.logging import STANDARD_LOG_FIELDS, configure_logging

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def log_stream() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    configure_logging(level="DEBUG", stream=stream)
    try:
        yield stream
    finally:
        structlog.reset_defaults()


def _last_event(stream: io.StringIO) -> dict[str, object]:
    lines = [line for line in stream.getvalue().splitlines() if line.strip()]
    assert lines, "expected at least one JSON log line"
    return cast("dict[str, object]", json.loads(lines[-1]))


def _serialized(stream: io.StringIO) -> str:
    return stream.getvalue()


@pytest.mark.unit
def test_json_logger_emits_all_standard_fields(log_stream: io.StringIO) -> None:
    logger = structlog.get_logger("apply_os.tests")

    logger.info("run.started", run_id="run-1", job_id="job-1", node="preflight_and_tailor")
    event = _last_event(log_stream)

    for field_name in STANDARD_LOG_FIELDS:
        assert field_name in event
    assert event["event"] == "run.started"
    assert event["level"] == "info"
    assert event["run_id"] == "run-1"
    assert event["job_id"] == "job-1"
    assert event["node"] == "preflight_and_tailor"
    assert event["tier"] is None
    assert event["resume_track"] is None
    assert event["provider"] is None
    assert event["tokens_in"] is None
    assert event["tokens_out"] is None
    assert event["latency_ms"] is None
    assert isinstance(event["timestamp"], str)


@pytest.mark.unit
def test_standard_field_values_are_not_overwritten(log_stream: io.StringIO) -> None:
    logger = structlog.get_logger("apply_os.tests")

    logger.info(
        "llm.completed",
        tier=1,
        resume_track="ai_ml_agentic",
        provider="groq",
        tokens_in=321,
        tokens_out=123,
        latency_ms=45.6,
    )
    event = _last_event(log_stream)

    assert event["tier"] == 1
    assert event["resume_track"] == "ai_ml_agentic"
    assert event["provider"] == "groq"
    assert event["tokens_in"] == 321
    assert event["tokens_out"] == 123
    assert event["latency_ms"] == 45.6


@pytest.mark.unit
def test_top_level_secret_keys_are_fully_redacted(log_stream: io.StringIO) -> None:
    logger = structlog.get_logger("apply_os.tests")

    logger.info(
        "secrets.present",
        GROQ_API_KEY="gsk_top_secret",
        NVIDIA_API_KEY="nvapi_top_secret",
        GEMINI_API_KEY="AIzaTopSecret",
        OPENROUTER_API_KEY="sk-or-v1-top_secret",
        IMAP_APP_PASSWORD="abcd-efgh-ijkl-mnop",
        DATABASE_URL="postgresql+asyncpg://postgres.ref:db-password@host:6543/postgres",
        SUPABASE_SERVICE_ROLE_KEY="supabase-service-role-secret",
        SUPABASE_ACCESS_TOKEN="sbp_top_secret",
    )
    event = _last_event(log_stream)

    for key in (
        "GROQ_API_KEY",
        "NVIDIA_API_KEY",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
        "IMAP_APP_PASSWORD",
        "DATABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "SUPABASE_ACCESS_TOKEN",
    ):
        assert event[key] == "[REDACTED]"

    serialized = _serialized(log_stream)
    for leaked in (
        "gsk_top_secret",
        "nvapi_top_secret",
        "AIzaTopSecret",
        "sk-or-v1-top_secret",
        "abcd-efgh-ijkl-mnop",
        "db-password",
        "supabase-service-role-secret",
        "sbp_top_secret",
    ):
        assert leaked not in serialized


@pytest.mark.unit
def test_nested_secrets_urls_key_prefixes_and_otps_are_redacted(log_stream: io.StringIO) -> None:
    logger = structlog.get_logger("apply_os.tests")

    logger.info(
        "nested.payload",
        context={
            "headers": {"NVIDIA_API_KEY": "nvapi_nested_secret"},
            "dsn": "postgresql+asyncpg://postgres.ref:s3cr3t-pass@aws.example:6543/postgres",
            "notes": [
                "OTP is 123456",
                "key=AIzaSyExampleKey",
                "OPENROUTER=sk-or-v1-abc123",
                "nvidia=nvapi-abc123",
                "supabase=sb_secret_abc123",
                "gemini=AQ.Ab8ExampleKey",
            ],
            "provider_keys": [{"GEMINI_API_KEY": "AIzaNestedKey"}],
        },
        detail={"inner": {"DATABASE_URL": "postgresql://user:url-password@db:5432/postgres"}},
    )
    event = _last_event(log_stream)

    context = cast("dict[str, object]", event["context"])
    headers = cast("dict[str, object]", context["headers"])
    notes = cast("list[object]", context["notes"])
    provider_keys = cast("list[object]", context["provider_keys"])
    first_provider = cast("dict[str, object]", provider_keys[0])
    detail = cast("dict[str, object]", event["detail"])
    inner = cast("dict[str, object]", detail["inner"])

    assert headers["NVIDIA_API_KEY"] == "[REDACTED]"
    assert (
        context["dsn"] == "postgresql+asyncpg://postgres.ref:[REDACTED]@aws.example:6543/postgres"
    )
    assert notes[0] == "OTP is [REDACTED_OTP]"
    assert notes[1] == "key=[REDACTED]"
    assert notes[2] == "OPENROUTER=[REDACTED]"
    assert notes[3] == "nvidia=[REDACTED]"
    assert notes[4] == "supabase=[REDACTED]"
    assert notes[5] == "gemini=[REDACTED]"
    assert first_provider["GEMINI_API_KEY"] == "[REDACTED]"
    assert inner["DATABASE_URL"] == "[REDACTED]"

    serialized = _serialized(log_stream)
    for leaked in (
        "nvapi_nested_secret",
        "s3cr3t-pass",
        "123456",
        "AIzaSyExampleKey",
        "sk-or-v1-abc123",
        "nvapi-abc123",
        "sb_secret_abc123",
        "AQ.Ab8ExampleKey",
        "AIzaNestedKey",
        "url-password",
    ):
        assert leaked not in serialized


@pytest.mark.unit
def test_free_text_secrets_and_url_credentials_are_redacted(log_stream: io.StringIO) -> None:
    logger = structlog.get_logger("apply_os.tests")

    logger.info(
        "message.payload",
        message="Use gsk_live_abc123 and passcode 654321 before retrying.",
        note="https://bob:hunter2@example.dev/path",
    )
    event = _last_event(log_stream)

    assert event["message"] == "Use [REDACTED] and passcode [REDACTED_OTP] before retrying."
    assert event["note"] == "https://bob:[REDACTED]@example.dev/path"
    assert "gsk_live_abc123" not in _serialized(log_stream)
    assert "654321" not in _serialized(log_stream)
    assert "hunter2" not in _serialized(log_stream)


@pytest.mark.unit
def test_secretstr_values_are_redacted(log_stream: io.StringIO) -> None:
    logger = structlog.get_logger("apply_os.tests")

    logger.info("secretstr", opaque=SecretStr("raw-secret-value"), visible="keep-me")
    event = _last_event(log_stream)

    assert event["opaque"] == "[REDACTED]"
    assert event["visible"] == "keep-me"
    assert "raw-secret-value" not in _serialized(log_stream)


@pytest.mark.unit
def test_only_six_digit_sequences_are_treated_as_otps(log_stream: io.StringIO) -> None:
    logger = structlog.get_logger("apply_os.tests")

    logger.info("numbers", seven_digits="1234567", five_digits="12345")
    event = _last_event(log_stream)

    assert event["seven_digits"] == "1234567"
    assert event["five_digits"] == "12345"
