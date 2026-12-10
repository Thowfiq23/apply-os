"""Structured JSON logging with deterministic secret and OTP redaction.

The redaction processor runs before serialization so secrets cannot leak through
top-level fields, nested dictionaries/lists, free-text messages, DSNs, exception
messages, or Pydantic ``SecretStr`` values.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from datetime import date, datetime, time
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

import structlog
from pydantic import BaseModel, SecretBytes, SecretStr

if TYPE_CHECKING:
    from typing import TextIO

    from structlog.typing import EventDict, WrappedLogger

__all__ = [
    "STANDARD_LOG_FIELDS",
    "add_standard_fields",
    "configure_logging",
    "redact_secrets",
    "redact_text",
    "redact_value",
]


STANDARD_LOG_FIELDS = (
    "run_id",
    "job_id",
    "node",
    "tier",
    "resume_track",
    "provider",
    "tokens_in",
    "tokens_out",
    "latency_ms",
)

_REDACTED = "[REDACTED]"
_REDACTED_OTP = "[REDACTED_OTP]"

_SENSITIVE_LOG_KEYS = frozenset(
    {
        "GROQ_API_KEY",
        "NVIDIA_API_KEY",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
        "IMAP_APP_PASSWORD",
        "DATABASE_URL",
        "DATABASE_DIRECT_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "SUPABASE_ACCESS_TOKEN",
    }
)
_SENSITIVE_LOG_SUFFIXES = (
    "_API_KEY",
    "_APP_PASSWORD",
    "_SERVICE_ROLE_KEY",
    "_DATABASE_URL",
    "_DB_URL",
)
_OTP_LOG_KEYS = frozenset({"OTP", "OTP_CODE", "VERIFICATION_CODE", "PASSCODE"})
_OTP_LOG_SUFFIXES = ("_OTP", "_OTP_CODE")

_RAW_KEY_PATTERN = re.compile(r"(?:gsk_|csk_|nvapi-|sb_secret_|AQ\.|AIza|sk-or-v1-)[A-Za-z0-9_\-]+")
_URL_CREDENTIAL_PATTERN = re.compile(
    r"(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)"
    r"(?P<username>[^/\s:@]+):"
    r"(?P<password>[^/\s@]+)@"
)
_SIX_DIGIT_OTP_PATTERN = re.compile(r"(?<!\d)\d{6}(?!\d)")


def _normalize_log_key(key: str) -> str:
    return key.strip().replace("-", "_").upper()


def _is_sensitive_key(key: str) -> bool:
    normalized = _normalize_log_key(key)
    return normalized in _SENSITIVE_LOG_KEYS or normalized.endswith(_SENSITIVE_LOG_SUFFIXES)


def _is_otp_key(key: str) -> bool:
    normalized = _normalize_log_key(key)
    return normalized in _OTP_LOG_KEYS or normalized.endswith(_OTP_LOG_SUFFIXES)


def _redact_url_credentials(match: re.Match[str]) -> str:
    return f"{match.group('scheme')}{match.group('username')}:{_REDACTED}@"


def redact_text(value: str) -> str:
    """Scrub provider key prefixes, URL passwords, and standalone 6-digit OTPs."""
    redacted = _RAW_KEY_PATTERN.sub(_REDACTED, value)
    redacted = _URL_CREDENTIAL_PATTERN.sub(_redact_url_credentials, redacted)
    return _SIX_DIGIT_OTP_PATTERN.sub(_REDACTED_OTP, redacted)


def redact_value(value: Any, key: str | None = None) -> Any:
    """Recursively redact a JSON-like value before it reaches a serializer."""
    if key is not None and _is_sensitive_key(key):
        return _REDACTED
    if key is not None and _is_otp_key(key):
        return _REDACTED

    if isinstance(value, (SecretStr, SecretBytes)):
        return _REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {
            str(item_key): redact_value(item_value, str(item_key))
            for item_key, item_value in value.items()
        }
    if isinstance(value, BaseModel):
        return redact_value(value.model_dump(mode="python"))
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, BaseException):
        return redact_text(f"{type(value).__name__}: {value}")
    if isinstance(value, bytes):
        return _REDACTED
    if isinstance(value, tuple):
        return [redact_value(item) for item in value]
    if isinstance(value, (list, set, frozenset)):
        items = sorted(value, key=str) if isinstance(value, (set, frozenset)) else value
        return [redact_value(item) for item in items]
    return value


def add_standard_fields(
    _logger: WrappedLogger, _method_name: str, event_dict: EventDict
) -> EventDict:
    """Ensure every JSON event carries the standard observability schema."""
    for field_name in STANDARD_LOG_FIELDS:
        event_dict.setdefault(field_name, None)
    return event_dict


def redact_secrets(_logger: WrappedLogger, _method_name: str, event_dict: EventDict) -> EventDict:
    """Structlog processor applying recursive redaction to the whole event."""
    redacted: dict[str, Any] = {
        str(key): redact_value(value, str(key)) for key, value in event_dict.items()
    }
    return redacted


def _json_default(value: object) -> str:
    if isinstance(value, BaseModel):
        return value.model_dump_json()
    return str(value)


def configure_logging(level: str | None = None, stream: TextIO | None = None) -> None:
    """Configure deterministic one-line JSON logging.

    Args:
        level: Optional level override. Defaults to ``LOG_LEVEL`` or ``INFO``.
        stream: Optional destination stream; defaults to stdout.
    """
    resolved_level = (level or os.environ.get("LOG_LEVEL", "INFO")).upper()
    numeric_level = logging.getLevelNamesMapping().get(resolved_level, logging.INFO)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True, key="timestamp"),
            add_standard_fields,
            structlog.processors.format_exc_info,
            redact_secrets,
            structlog.processors.JSONRenderer(default=_json_default, sort_keys=True),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        logger_factory=structlog.PrintLoggerFactory(file=stream),
        cache_logger_on_first_use=False,
    )
