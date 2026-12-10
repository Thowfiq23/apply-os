"""Shared, side-effect-free inbox parsing and ATS sender validation.

Only the optional local job-search inbox uses these helpers. Raw message bodies
never leave this package: callers receive sanitized fields, and OTP extraction
happens locally with regex only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from html import unescape
from typing import TYPE_CHECKING, cast

from pydantic import Field

from apply_os.domain.models import DatetimeValue, StrictModel

if TYPE_CHECKING:
    from datetime import datetime
    from email.message import EmailMessage

__all__ = [
    "ATS_SENDER_DOMAINS",
    "ParsedEmail",
    "RawEmail",
    "domain_is_allowlisted",
    "is_ats_sender",
    "parse_email_bytes",
    "sender_domain",
]

ATS_SENDER_DOMAINS = frozenset(
    {
        "myworkday.com",
        "greenhouse.io",
        "lever.co",
        "ashbyhq.com",
        "icims.com",
        "successfactors.com",
        "successfactors.eu",
        "smartrecruiters.com",
        "oraclecloud.com",
        "taleo.net",
    }
)

_ADDRESS_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+$")
_TAG_RE = re.compile(r"<[^>]+>")


class ParsedEmail(StrictModel):
    """Sanitized envelope fields needed by the OTP and status listeners."""

    sender: str = Field(min_length=1)
    subject: str = ""
    body_text: str = ""
    received_at: DatetimeValue | None = None


@dataclass(frozen=True, slots=True)
class RawEmail:
    """One raw RFC822 payload returned by the read-only mailbox boundary."""

    uid: str
    raw: bytes


def sender_domain(sender: str) -> str | None:
    """Return the lower-cased domain of a single ``From`` address, else ``None``."""
    _, address = parseaddr(sender.strip())
    if _ADDRESS_RE.fullmatch(address) is None:
        return None
    local, _, domain = address.rpartition("@")
    if not local:
        return None
    normalized = domain.strip().lower().strip(".")
    if not normalized or "." not in normalized or ".." in normalized:
        return None
    return normalized


def domain_is_allowlisted(domain: str) -> bool:
    """Match exact ATS domains or their vendor-controlled subdomains only."""
    normalized = domain.strip().lower().strip(".")
    if not normalized or ".." in normalized:
        return False
    return any(
        normalized == allowed or normalized.endswith(f".{allowed}")
        for allowed in ATS_SENDER_DOMAINS
    )


def is_ats_sender(sender: str) -> bool:
    """Return ``True`` only for the strict documented ATS sender allowlist."""
    domain = sender_domain(sender)
    return domain is not None and domain_is_allowlisted(domain)


def parse_email_bytes(raw: bytes) -> ParsedEmail | None:
    """Parse one RFC822 message without retaining attachments or HTML markup."""
    try:
        message = cast("EmailMessage", BytesParser(policy=policy.default).parsebytes(raw))
    except (TypeError, ValueError):
        return None
    sender = str(message.get("From", "")).strip()
    if not sender:
        return None
    return ParsedEmail(
        sender=sender,
        subject=str(message.get("Subject", "")),
        body_text=_body_text(message),
        received_at=_parse_date(message.get("Date")),
    )


def _parse_date(value: object) -> datetime | None:
    if value is None:
        return None
    try:
        return parsedate_to_datetime(str(value))
    except (TypeError, ValueError):
        return None


def _body_text(message: EmailMessage) -> str:
    plain: list[str] = []
    html: list[str] = []
    for part in message.walk():
        if part.get_filename():
            continue
        content_type = part.get_content_type()
        if content_type not in {"text/plain", "text/html"}:
            continue
        try:
            content = part.get_content()
        except (LookupError, UnicodeDecodeError):
            continue
        if isinstance(content, bytes):
            content = content.decode(
                part.get_content_charset() or "utf-8",
                errors="replace",
            )
        if content_type == "text/plain":
            plain.append(content)
        else:
            html.append(unescape(_TAG_RE.sub(" ", content)))
    return "\n".join(plain) if plain else "\n".join(html)
