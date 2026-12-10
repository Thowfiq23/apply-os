"""Optional local job-search inbox: read-only OTP and status synchronization."""

from __future__ import annotations

from apply_os.inbox.models import (
    ATS_SENDER_DOMAINS,
    ParsedEmail,
    RawEmail,
    domain_is_allowlisted,
    is_ats_sender,
    parse_email_bytes,
    sender_domain,
)
from apply_os.inbox.otp_listener import (
    MAX_OTP_AGE_SECONDS,
    ImaplibReadOnlyMailbox,
    ImapOtpListener,
    OtpListenerConfigError,
    OtpListenerDisabledError,
    OtpListenerError,
    OtpMatch,
    ReadOnlyMailbox,
    extract_otp,
    find_otp,
    is_fresh,
)
from apply_os.inbox.status_sync import (
    InMemoryStatusSyncStore,
    StatusSyncOutcome,
    StatusSyncResult,
    StatusSyncService,
    StatusSyncStore,
    StatusSyncStoreError,
    classify_status_email,
    match_jobs_for_email,
)

__all__ = [
    "ATS_SENDER_DOMAINS",
    "MAX_OTP_AGE_SECONDS",
    "ImapOtpListener",
    "ImaplibReadOnlyMailbox",
    "InMemoryStatusSyncStore",
    "OtpListenerConfigError",
    "OtpListenerDisabledError",
    "OtpListenerError",
    "OtpMatch",
    "ParsedEmail",
    "RawEmail",
    "ReadOnlyMailbox",
    "StatusSyncOutcome",
    "StatusSyncResult",
    "StatusSyncService",
    "StatusSyncStore",
    "StatusSyncStoreError",
    "classify_status_email",
    "domain_is_allowlisted",
    "extract_otp",
    "find_otp",
    "is_ats_sender",
    "is_fresh",
    "match_jobs_for_email",
    "parse_email_bytes",
    "sender_domain",
]
