"""Optional read-only IMAP OTP listener with a strict ATS allowlist.

The listener is disabled by default (``OTP_MODE=HITL``). When explicitly enabled
it performs ``SELECT INBOX READONLY``, accepts only the ten documented ATS sender
domains, enforces a hard 180-second freshness bound, and extracts a six-digit
code with local regex. Raw bodies and OTP values are never logged.
"""

from __future__ import annotations

import asyncio
import imaplib
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

import structlog
from pydantic import Field, SecretStr, field_validator

from apply_os.config import OtpMode, Settings
from apply_os.domain.models import ApplyErrorCode, DatetimeValue, StrictModel
from apply_os.inbox.models import (
    ParsedEmail,
    RawEmail,
    domain_is_allowlisted,
    is_ats_sender,
    parse_email_bytes,
    sender_domain,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

__all__ = [
    "MAX_OTP_AGE_SECONDS",
    "ImapOtpListener",
    "ImaplibReadOnlyMailbox",
    "OtpListenerConfigError",
    "OtpListenerDisabledError",
    "OtpListenerError",
    "OtpMatch",
    "ReadOnlyMailbox",
    "extract_otp",
    "find_otp",
    "is_fresh",
]

logger = structlog.get_logger(__name__)

MAX_OTP_AGE_SECONDS = 180
_CANDIDATE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
_OTP_CONTEXT_RE = re.compile(
    r"\b(?:otp|one[- ]?time|verification|security|passcode|code)\b",
    re.IGNORECASE,
)
_NON_OTP_CONTEXT_RE = re.compile(
    r"\b(?:zip|postal|pincode|pin|phone|mobile|telephone|tel|call|contact|salary|ctc|amount)\b",
    re.IGNORECASE,
)
_NON_OTP_AFTER_RE = re.compile(
    r"^\s*(?:is\s+)?(?:the\s+)?(?:zip|postal|pincode|pin)\b",
    re.IGNORECASE,
)


class OtpListenerError(RuntimeError):
    """Typed, non-silent failure from the optional IMAP boundary."""

    error_code: ApplyErrorCode = ApplyErrorCode.NETWORK_TIMEOUT


class OtpListenerDisabledError(OtpListenerError):
    """The listener was requested while ``OTP_MODE`` is the safe HITL default."""

    error_code = ApplyErrorCode.OTP_HITL_REQUIRED


class OtpListenerConfigError(OtpListenerError):
    """LOCAL_IMAP mode is enabled without usable local credentials."""

    error_code = ApplyErrorCode.OTP_HITL_REQUIRED


class OtpMatch(StrictModel):
    """One fresh, allowlisted OTP; the code itself is always wrapped as a secret."""

    code: SecretStr
    sender_domain: str = Field(min_length=1)
    received_at: DatetimeValue

    @field_validator("sender_domain")
    @classmethod
    def _allowlisted_domain(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not domain_is_allowlisted(normalized):
            raise ValueError("sender domain is not on the ATS allowlist")
        return normalized


class ReadOnlyMailbox(Protocol):
    """Minimal mailbox surface that cannot delete, move, or send mail."""

    def fetch_recent(self, *, since: datetime, limit: int = 20) -> list[RawEmail]: ...

    def close(self) -> None: ...


class _ImapClient(Protocol):
    def select(self, mailbox: str = "INBOX", readonly: bool = False) -> tuple[str, list[Any]]: ...

    def search(self, charset: str | None, *criteria: str) -> tuple[str, list[Any]]: ...

    def fetch(self, message_set: str, message_parts: str) -> tuple[str, list[Any]]: ...

    def logout(self) -> tuple[str, list[Any]]: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def is_fresh(
    received_at: datetime | None,
    now: datetime,
    *,
    max_age_seconds: int = MAX_OTP_AGE_SECONDS,
) -> bool:
    """Accept only timestamps inside the inclusive 180-second window."""
    if received_at is None or max_age_seconds <= 0:
        return False
    age_seconds = (_as_utc(now) - _as_utc(received_at)).total_seconds()
    return 0 <= age_seconds <= max_age_seconds


def extract_otp(text: str) -> str | None:
    """Extract a six-digit OTP locally, skipping zip/postal/phone/amount contexts."""
    cued: list[str] = []
    fallback: list[str] = []
    for match in _CANDIDATE_RE.finditer(text):
        before = text[max(0, match.start() - 48) : match.start()]
        after = text[match.end() : match.end() + 32]
        if _NON_OTP_CONTEXT_RE.search(before) or _NON_OTP_AFTER_RE.search(after):
            continue
        candidate = match.group(1)
        if _OTP_CONTEXT_RE.search(before):
            cued.append(candidate)
        else:
            fallback.append(candidate)
    if cued:
        return cued[0]
    return fallback[0] if len(fallback) == 1 else None


def find_otp(
    messages: Sequence[ParsedEmail],
    now: datetime,
    *,
    max_age_seconds: int = MAX_OTP_AGE_SECONDS,
) -> OtpMatch | None:
    """Return the newest fresh OTP from an allowlisted ATS sender, else ``None``."""
    found: list[OtpMatch] = []
    for message in messages:
        domain = sender_domain(message.sender)
        if domain is None or not is_ats_sender(message.sender):
            continue
        received_at = message.received_at
        if received_at is None or not is_fresh(
            received_at,
            now,
            max_age_seconds=max_age_seconds,
        ):
            continue
        code = extract_otp(f"{message.subject}\n{message.body_text}")
        if code is None:
            continue
        found.append(
            OtpMatch(
                code=SecretStr(code),
                sender_domain=domain,
                received_at=_as_utc(received_at),
            )
        )
    if not found:
        return None
    found.sort(key=lambda item: item.received_at, reverse=True)
    return found[0]


class ImaplibReadOnlyMailbox:
    """Thin adapter that only ever exposes read-only IMAP operations."""

    def __init__(self, client: _ImapClient) -> None:
        self._client = client

    def fetch_recent(self, *, since: datetime, limit: int = 20) -> list[RawEmail]:
        if limit < 1:
            raise ValueError("limit must be positive")
        try:
            status, _ = self._client.select(mailbox="INBOX", readonly=True)
            if status != "OK":
                raise OtpListenerError("IMAP SELECT INBOX failed")
            status, data = self._client.search(
                None,
                "SINCE",
                _as_utc(since).strftime("%d-%b-%Y"),
            )
            if status != "OK":
                raise OtpListenerError("IMAP SEARCH failed")
            uids = data[0].split() if data and data[0] else []
            messages: list[RawEmail] = []
            for uid in uids[-limit:]:
                uid_text = uid.decode("ascii", errors="replace")
                status, parts = self._client.fetch(uid_text, "(RFC822)")
                if status != "OK":
                    raise OtpListenerError("IMAP FETCH failed")
                raw = _first_rfc822(parts)
                if raw is not None:
                    messages.append(RawEmail(uid=uid_text, raw=raw))
            return messages
        except imaplib.IMAP4.error as exc:
            raise OtpListenerError("IMAP read-only fetch failed") from exc
        except OSError as exc:
            raise OtpListenerError("IMAP connection failed") from exc

    def close(self) -> None:
        try:
            self._client.logout()
        except (imaplib.IMAP4.error, OSError) as exc:
            logger.warning(
                "otp_mailbox_close_failed",
                error_type=type(exc).__name__,
                error_code=ApplyErrorCode.NETWORK_TIMEOUT.value,
            )


def _first_rfc822(parts: list[Any]) -> bytes | None:
    for part in parts:
        if isinstance(part, tuple) and len(part) == 2:
            candidate = part[1]
            if isinstance(candidate, bytes):
                return candidate
    return None


def _connect_readonly_mailbox(settings: Settings) -> ImaplibReadOnlyMailbox:
    try:
        client = imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port)
        client.login(
            settings.imap_job_email,
            settings.imap_app_password.get_secret_value(),
        )
    except (imaplib.IMAP4.error, OSError) as exc:
        raise OtpListenerError("IMAP login failed") from exc
    return ImaplibReadOnlyMailbox(client)


class ImapOtpListener:
    """Poll the dedicated job-search inbox for one fresh allowlisted OTP."""

    def __init__(
        self,
        *,
        mailbox_factory: Callable[[], ReadOnlyMailbox],
        max_age_seconds: int = MAX_OTP_AGE_SECONDS,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if max_age_seconds <= 0:
            raise ValueError("max_age_seconds must be positive")
        self._mailbox_factory = mailbox_factory
        self._max_age_seconds = min(max_age_seconds, MAX_OTP_AGE_SECONDS)
        self._clock = clock

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        mailbox_factory: Callable[[], ReadOnlyMailbox] | None = None,
        clock: Callable[[], datetime] = _utc_now,
    ) -> ImapOtpListener:
        if settings.otp_mode is not OtpMode.LOCAL_IMAP:
            raise OtpListenerDisabledError("OTP listener requires OTP_MODE=LOCAL_IMAP")
        if not settings.imap_job_email.strip():
            raise OtpListenerConfigError("IMAP_JOB_EMAIL must be configured")
        if not settings.imap_app_password.get_secret_value():
            raise OtpListenerConfigError("IMAP_APP_PASSWORD must be configured")
        factory = (
            mailbox_factory
            if mailbox_factory is not None
            else lambda: _connect_readonly_mailbox(settings)
        )
        return cls(
            mailbox_factory=factory,
            max_age_seconds=min(settings.otp_max_age_seconds, MAX_OTP_AGE_SECONDS),
            clock=clock,
        )

    async def fetch_otp(self) -> str | None:
        """Return one fresh code for immediate browser fill; never log the value."""
        match = await self.wait_for_otp()
        if match is None:
            return None
        return match.code.get_secret_value()

    async def wait_for_otp(self) -> OtpMatch | None:
        now = _as_utc(self._clock())
        since = now - timedelta(seconds=self._max_age_seconds)
        messages: list[RawEmail] = []
        try:
            mailbox = await asyncio.to_thread(self._mailbox_factory)
            try:
                messages = await asyncio.to_thread(mailbox.fetch_recent, since=since)
            finally:
                await asyncio.to_thread(mailbox.close)
        except OtpListenerError:
            raise
        except (imaplib.IMAP4.error, OSError) as exc:
            raise OtpListenerError("IMAP polling failed") from exc

        parsed = [
            email
            for email in (parse_email_bytes(item.raw) for item in messages)
            if email is not None
        ]
        match = find_otp(parsed, now, max_age_seconds=self._max_age_seconds)
        logger.info(
            "otp_listener_scanned",
            message_count=len(parsed),
            otp_found=match is not None,
            max_age_seconds=self._max_age_seconds,
        )
        return match
