"""Small deterministic parsers shared by discovery adapters."""

from __future__ import annotations

import html
import math
import re
from datetime import UTC, date, datetime

from bs4 import BeautifulSoup

__all__ = [
    "as_bool",
    "clean_optional_text",
    "format_company_name",
    "is_remote_location",
    "parse_epoch_millis",
    "parse_iso_datetime",
    "strip_html_fragment",
]

_EMPTY_SENTINELS = frozenset({"", "nan", "none", "null", "nat", "<na>"})


def strip_html_fragment(value: str) -> str:
    """HTML-unescape and reduce a markup fragment to clean selectable text."""
    if not value:
        return ""
    soup = BeautifulSoup(html.unescape(value), "lxml")
    text = soup.get_text(" ", strip=True)
    text = re.sub(r"\s+([,.;:!?%])", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def clean_optional_text(value: object) -> str | None:
    """Convert a possibly-NaN/None scalar to stripped text or ``None``."""
    if value is None:
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    text = value if isinstance(value, str) else str(value)
    text = text.strip()
    if text.casefold() in _EMPTY_SENTINELS:
        return None
    return text


def is_remote_location(location: str | None) -> bool:
    """Deterministically detect remote roles from a location string."""
    return location is not None and "remote" in location.casefold()


def format_company_name(token: str) -> str:
    """Render a board token/slug as a readable company name."""
    return token.replace("-", " ").replace("_", " ").strip().title()


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def parse_iso_datetime(value: object) -> datetime | None:
    """Parse ISO-8601 strings, dates, datetimes, and pandas timestamps."""
    if value is None:
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, datetime):
        return _ensure_utc(value)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)

    to_pydatetime = getattr(value, "to_pydatetime", None)
    if callable(to_pydatetime):
        converted = to_pydatetime()
        if isinstance(converted, datetime):
            return _ensure_utc(converted)

    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text.casefold() in _EMPTY_SENTINELS:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return _ensure_utc(parsed)


def parse_epoch_millis(value: object) -> datetime | None:
    """Convert integer/float/string epoch milliseconds to UTC."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if not isinstance(value, (int, float, str)):
        return None
    try:
        milliseconds = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(milliseconds):
        return None
    try:
        return datetime.fromtimestamp(milliseconds / 1_000.0, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def as_bool(value: object) -> bool | None:
    """Interpret booleans and common textual/numeric boolean sentinels."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        if value == 1.0:
            return True
        if value == 0.0:
            return False
        return None
    if isinstance(value, int):
        if value == 1:
            return True
        if value == 0:
            return False
        return None
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "yes", "1"}:
            return True
        if normalized in {"false", "no", "0"}:
            return False
    return None
