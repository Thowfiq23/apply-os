"""Offline tests for local OTP extraction and ATS sender validation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime

import pytest
from pydantic import SecretStr

from apply_os.domain.models import ApplyErrorCode
from apply_os.inbox import (
    ATS_SENDER_DOMAINS,
    MAX_OTP_AGE_SECONDS,
    OtpMatch,
    ParsedEmail,
    extract_otp,
    find_otp,
    is_ats_sender,
    is_fresh,
    parse_email_bytes,
    sender_domain,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _parsed(
    *,
    sender: str = "Workday <donotreply@myworkday.com>",
    subject: str = "Your verification code",
    body: str = "Your verification code is 483920.",
    received_at: datetime | None = NOW,
) -> ParsedEmail:
    return ParsedEmail(
        sender=sender,
        subject=subject,
        body_text=body,
        received_at=received_at,
    )


def test_allowlist_is_exactly_the_ten_documented_domains() -> None:
    assert (
        frozenset(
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
        == ATS_SENDER_DOMAINS
    )
    assert MAX_OTP_AGE_SECONDS == 180


@pytest.mark.parametrize(
    ("sender", "expected"),
    [
        ("no-reply@greenhouse.io", "greenhouse.io"),
        ("Workday <donotreply@myworkday.com>", "myworkday.com"),
        ("SuccessFactors <noreply@mail.successfactors.eu>", "mail.successfactors.eu"),
        ("SMARTRECRUITERS <no-reply@SMARTRECRUITERS.COM>", "smartrecruiters.com"),
    ],
)
def test_sender_domain_parsing(sender: str, expected: str) -> None:
    assert sender_domain(sender) == expected


@pytest.mark.parametrize(
    "sender",
    [
        "recruiter@gmail.com",
        "no-reply@greenhouse.io.evil.com",
        "no-reply@notgreenhouse.io",
        "no-reply@greenhouse.io@evil.com",
        "greenhouse.io <attacker@gmail.com>",
        "not-an-email",
    ],
)
def test_lookalike_and_non_ats_senders_are_rejected(sender: str) -> None:
    assert sender_domain(sender) is None or not is_ats_sender(sender)


def test_all_ten_allowlisted_domains_accept_subdomains() -> None:
    for domain in ATS_SENDER_DOMAINS:
        assert is_ats_sender(f"no-reply@{domain}")
        assert is_ats_sender(f"no-reply@mail.{domain}")


@pytest.mark.parametrize(
    ("sender", "body", "expected"),
    [
        (
            "Workday <donotreply@myworkday.com>",
            "Your Workday verification code is 483920. It expires in 10 minutes.",
            "483920",
        ),
        (
            "Greenhouse <no-reply@greenhouse.io>",
            "Your security code: 204815",
            "204815",
        ),
        (
            "SuccessFactors <noreply@successfactors.eu>",
            "Your one-time passcode is 771204.",
            "771204",
        ),
        (
            "SmartRecruiters <no-reply@smartrecruiters.com>",
            "Your SmartRecruiters verification code: 560213",
            "560213",
        ),
        (
            "Oracle <no-reply@oraclecloud.com>",
            "Use OTP 918273 to continue.",
            "918273",
        ),
        (
            "Lever <no-reply@lever.co>",
            "One-time code 314159",
            "314159",
        ),
        (
            "Ashby <no-reply@ashbyhq.com>",
            "Verification code 271828",
            "271828",
        ),
        (
            "iCIMS <no-reply@icims.com>",
            "Your verification code is 161803.",
            "161803",
        ),
        (
            "Taleo <no-reply@taleo.net>",
            "Security code: 141421",
            "141421",
        ),
        (
            "SuccessFactors <noreply@successfactors.com>",
            "Your passcode is 173205.",
            "173205",
        ),
    ],
)
def test_extracts_six_digit_otp_from_real_ats_templates(
    sender: str,
    body: str,
    expected: str,
) -> None:
    assert is_ats_sender(sender)
    assert extract_otp(body) == expected


@pytest.mark.parametrize(
    "body",
    [
        "Zip code 560001",
        "Postal code: 100001",
        "PIN 560001 is on file.",
        "560001 is the zip code for Bengaluru.",
        "Salary 500000 per annum",
        "Call 9876543210 for support.",
        "Contact +91 98765 43210.",
    ],
)
def test_rejects_zip_phone_and_salary_numbers(body: str) -> None:
    assert extract_otp(body) is None


def test_prefers_the_cued_code_when_multiple_numbers_exist() -> None:
    text = "Order 123456 confirmed. Your verification code is 654321."
    assert extract_otp(text) == "654321"


def test_freshness_window_is_strictly_180_seconds() -> None:
    assert is_fresh(NOW - timedelta(seconds=180), NOW) is True
    assert is_fresh(NOW - timedelta(seconds=181), NOW) is False
    assert is_fresh(NOW + timedelta(seconds=1), NOW) is False
    assert is_fresh(None, NOW) is False


def test_naive_timestamps_are_treated_as_utc() -> None:
    naive = datetime(2026, 1, 1, 11, 59, 0)
    assert is_fresh(naive, NOW) is True


def test_find_otp_filters_senders_and_stale_messages() -> None:
    messages = [
        _parsed(sender="attacker@gmail.com", body="Your code is 111111"),
        _parsed(
            sender="Greenhouse <no-reply@greenhouse.io>",
            body="Your code is 222222",
            received_at=NOW - timedelta(seconds=181),
        ),
        _parsed(
            sender="Workday <donotreply@myworkday.com>",
            body="Your code is 333333",
            received_at=NOW - timedelta(seconds=30),
        ),
    ]

    match = find_otp(messages, NOW, max_age_seconds=MAX_OTP_AGE_SECONDS)

    assert match is not None
    assert match.code.get_secret_value() == "333333"
    assert match.sender_domain == "myworkday.com"


def test_find_otp_prefers_the_newest_fresh_message() -> None:
    messages = [
        _parsed(body="Your code is 111111", received_at=NOW - timedelta(seconds=60)),
        _parsed(body="Your code is 222222", received_at=NOW - timedelta(seconds=5)),
    ]

    match = find_otp(messages, NOW)

    assert match is not None
    assert match.code.get_secret_value() == "222222"


def test_otp_match_never_renders_the_code_in_json_or_repr() -> None:
    match = OtpMatch(
        code=SecretStr("483920"),
        sender_domain="myworkday.com",
        received_at=NOW,
    )

    assert "483920" not in repr(match)
    dumped = str(match.model_dump(mode="json"))
    assert "483920" not in dumped


def test_parse_email_bytes_extracts_headers_and_plain_body() -> None:
    message = EmailMessage()
    message["From"] = "Workday <donotreply@myworkday.com>"
    message["To"] = "jobs@example.com"
    message["Subject"] = "Your verification code"
    message["Date"] = format_datetime(NOW)
    message.set_content("Your verification code is 483920.")
    raw = message.as_bytes()

    parsed = parse_email_bytes(raw)

    assert parsed is not None
    assert parsed.sender == "Workday <donotreply@myworkday.com>"
    assert parsed.subject == "Your verification code"
    assert "483920" in parsed.body_text
    assert parsed.received_at == NOW


def test_parse_email_bytes_returns_none_without_a_sender() -> None:
    message = EmailMessage()
    message["Subject"] = "No sender"
    message.set_content("body")
    assert parse_email_bytes(message.as_bytes()) is None


def test_otp_error_code_is_typed() -> None:
    from apply_os.inbox import OtpListenerError

    assert OtpListenerError("boom").error_code is ApplyErrorCode.NETWORK_TIMEOUT
