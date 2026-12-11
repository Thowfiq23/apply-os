"""Offline tests for the read-only IMAP OTP listener boundary."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime
from typing import Any

import pytest
import structlog
from structlog.testing import capture_logs

from apply_os.config import OtpMode, Settings
from apply_os.domain.models import ApplyErrorCode
from apply_os.inbox import (
    ImaplibReadOnlyMailbox,
    ImapOtpListener,
    OtpListenerConfigError,
    OtpListenerDisabledError,
    OtpListenerError,
    RawEmail,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _raw_email(
    *,
    sender: str = "Workday <donotreply@myworkday.com>",
    subject: str = "Your verification code",
    body: str = "Your verification code is 483920.",
    received_at: datetime = NOW,
) -> bytes:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = "jobs@example.com"
    message["Subject"] = subject
    message["Date"] = format_datetime(received_at)
    message.set_content(body)
    return message.as_bytes()


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "otp_mode": OtpMode.LOCAL_IMAP,
        "imap_host": "imap.example.com",
        "imap_port": 993,
        "imap_job_email": "jobs@example.com",
        "imap_app_password": "app-password",
        "otp_max_age_seconds": 180,
    }
    values.update(overrides)
    return Settings(**values)


class _FakeMailbox:
    def __init__(self, messages: list[RawEmail]) -> None:
        self.messages = messages
        self.since: datetime | None = None
        self.closed = False

    def fetch_recent(self, *, since: datetime, limit: int = 20) -> list[RawEmail]:
        self.since = since
        return list(self.messages)

    def close(self) -> None:
        self.closed = True


class _BrokenMailbox:
    def fetch_recent(self, *, since: datetime, limit: int = 20) -> list[RawEmail]:
        del since, limit
        raise OSError("offline imap failure")

    def close(self) -> None:
        return None


def test_hitl_mode_disables_the_listener_before_connecting() -> None:
    settings = _settings(otp_mode=OtpMode.HITL)
    factory_calls = 0

    def _factory() -> _FakeMailbox:
        nonlocal factory_calls
        factory_calls += 1
        return _FakeMailbox([])

    with pytest.raises(OtpListenerDisabledError) as exc_info:
        ImapOtpListener.from_settings(settings, mailbox_factory=_factory)

    assert exc_info.value.error_code is ApplyErrorCode.OTP_HITL_REQUIRED
    assert factory_calls == 0


def test_local_imap_mode_requires_credentials() -> None:
    settings = _settings(imap_job_email="", imap_app_password="")

    with pytest.raises(OtpListenerConfigError) as exc_info:
        ImapOtpListener.from_settings(settings)

    assert exc_info.value.error_code is ApplyErrorCode.OTP_HITL_REQUIRED


async def test_listener_returns_fresh_allowlisted_otp_and_closes_mailbox() -> None:
    mailbox = _FakeMailbox(
        [
            RawEmail(
                uid="1",
                raw=_raw_email(
                    sender="SmartRecruiters <no-reply@smartrecruiters.com>",
                    body="Your verification code: 560213",
                ),
            )
        ]
    )
    listener = ImapOtpListener(
        mailbox_factory=lambda: mailbox,
        max_age_seconds=180,
        clock=lambda: NOW,
    )

    match = await listener.wait_for_otp()

    assert match is not None
    assert match.code.get_secret_value() == "560213"
    assert match.sender_domain == "smartrecruiters.com"
    assert mailbox.since == NOW - timedelta(seconds=180)
    assert mailbox.closed is True


async def test_configured_window_can_never_exceed_180_seconds() -> None:
    mailbox = _FakeMailbox(
        [
            RawEmail(
                uid="1",
                raw=_raw_email(received_at=NOW - timedelta(seconds=200)),
            )
        ]
    )
    listener = ImapOtpListener.from_settings(
        _settings(otp_max_age_seconds=900),
        mailbox_factory=lambda: mailbox,
        clock=lambda: NOW,
    )

    assert await listener.wait_for_otp() is None
    assert mailbox.since == NOW - timedelta(seconds=180)


async def test_fetch_otp_returns_a_plain_code_without_logging_it() -> None:
    mailbox = _FakeMailbox(
        [
            RawEmail(
                uid="1",
                raw=_raw_email(body="Your verification code: 607214"),
            )
        ]
    )
    listener = ImapOtpListener(
        mailbox_factory=lambda: mailbox,
        max_age_seconds=180,
        clock=lambda: NOW,
    )

    with capture_logs() as captured:
        code = await listener.fetch_otp()

    assert code == "607214"
    assert "607214" not in json.dumps(captured, default=str)


async def test_fetch_otp_returns_none_when_no_fresh_message_exists() -> None:
    listener = ImapOtpListener(
        mailbox_factory=lambda: _FakeMailbox([]),
        max_age_seconds=180,
        clock=lambda: NOW,
    )

    assert await listener.fetch_otp() is None


async def test_mailbox_failure_maps_to_typed_error() -> None:
    listener = ImapOtpListener(
        mailbox_factory=lambda: _BrokenMailbox(),
        max_age_seconds=180,
        clock=lambda: NOW,
    )

    with pytest.raises(OtpListenerError) as exc_info:
        await listener.wait_for_otp()

    assert exc_info.value.error_code is ApplyErrorCode.NETWORK_TIMEOUT


async def test_listener_logs_never_include_otp_or_email_body() -> None:
    body = "Your verification code is 483920. Reply to thowfiq@example.com or call +919876543210."
    mailbox = _FakeMailbox([RawEmail(uid="1", raw=_raw_email(body=body))])
    listener = ImapOtpListener(
        mailbox_factory=lambda: mailbox,
        max_age_seconds=180,
        clock=lambda: NOW,
    )

    with capture_logs() as captured:
        match = await listener.wait_for_otp()

    assert match is not None
    rendered = json.dumps(captured, default=str)
    assert "483920" not in rendered
    assert "thowfiq@example.com" not in rendered
    assert "+919876543210" not in rendered
    assert "app-password" not in rendered
    assert any(event["event"] == "otp_listener_scanned" for event in captured)


class _FakeImapClient:
    def __init__(self, raw: bytes) -> None:
        self.raw = raw
        self.select_calls: list[tuple[str, bool]] = []
        self.search_calls: list[tuple[str | None, tuple[str, ...]]] = []
        self.fetch_calls: list[tuple[str, str]] = []
        self.logout_called = False

    def select(self, mailbox: str = "INBOX", readonly: bool = False) -> tuple[str, list[bytes]]:
        self.select_calls.append((mailbox, readonly))
        return ("OK", [b"1"])

    def search(self, charset: str | None, *criteria: str) -> tuple[str, list[bytes]]:
        self.search_calls.append((charset, criteria))
        return ("OK", [b"1"])

    def fetch(self, message_set: str, message_parts: str) -> tuple[str, list[Any]]:
        self.fetch_calls.append((message_set, message_parts))
        return ("OK", [(b"1 (RFC822 {100}", self.raw), b")"])

    def logout(self) -> tuple[str, list[bytes]]:
        self.logout_called = True
        return ("BYE", [])


def test_imaplib_mailbox_always_selects_inbox_readonly() -> None:
    raw = _raw_email()
    client = _FakeImapClient(raw)
    mailbox = ImaplibReadOnlyMailbox(client)

    messages = mailbox.fetch_recent(since=NOW - timedelta(seconds=180))
    mailbox.close()

    assert client.select_calls == [("INBOX", True)]
    assert client.search_calls == [(None, ("SINCE", NOW.astimezone(UTC).strftime("%d-%b-%Y")))]
    assert client.fetch_calls == [("1", "(RFC822)")]
    assert messages == [RawEmail(uid="1", raw=raw)]
    assert client.logout_called is True


def test_imaplib_mailbox_wraps_select_failures() -> None:
    class _SelectFails(_FakeImapClient):
        def select(self, mailbox: str = "INBOX", readonly: bool = False) -> tuple[str, list[bytes]]:
            return ("NO", [])

    mailbox = ImaplibReadOnlyMailbox(_SelectFails(b""))

    with pytest.raises(OtpListenerError):
        mailbox.fetch_recent(since=NOW)


def test_listener_module_never_logs_at_import() -> None:
    with capture_logs() as captured:
        structlog.get_logger("apply_os.inbox").info("probe")
    assert len(captured) == 1
