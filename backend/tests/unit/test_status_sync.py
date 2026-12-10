"""Offline tests for deterministic ATS status-email synchronization."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from structlog.testing import capture_logs

from apply_os.domain.models import (
    AtsProvider,
    DomainTag,
    JobRecordModel,
    JobStatus,
)
from apply_os.inbox import (
    InMemoryStatusSyncStore,
    ParsedEmail,
    StatusSyncOutcome,
    StatusSyncService,
    StatusSyncStoreError,
    classify_status_email,
    match_jobs_for_email,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _email(
    subject: str,
    body: str,
    *,
    sender: str = "Greenhouse <no-reply@greenhouse.io>",
) -> ParsedEmail:
    return ParsedEmail(
        sender=sender,
        subject=subject,
        body_text=body,
        received_at=NOW,
    )


def _job(
    *,
    company: str = "Replay Labs",
    status: JobStatus = JobStatus.APPLIED,
    seed: str = "1",
) -> JobRecordModel:
    digest = hashlib.sha256(f"{company}:{status.value}:{seed}".encode()).hexdigest()
    return JobRecordModel(
        external_hash=digest,
        source="manual",
        ats_provider=AtsProvider.GREENHOUSE,
        company=company,
        title="Backend Engineer",
        domain_tag=DomainTag.SWE_BACKEND,
        apply_url="https://replay.local/greenhouse_standard.html",
        jd_text="Build deterministic backend services.",
        hard_filter_passed=True,
        status=status,
    )


def _service(
    jobs: list[JobRecordModel],
) -> tuple[StatusSyncService, InMemoryStatusSyncStore]:
    store = InMemoryStatusSyncStore(jobs)
    return StatusSyncService(store=store, clock=lambda: NOW), store


class _FailingStore(InMemoryStatusSyncStore):
    async def list_jobs_for_status_sync(self) -> list[JobRecordModel]:
        raise StatusSyncStoreError("offline store failure")


@pytest.mark.parametrize(
    ("subject", "body", "expected"),
    [
        (
            "Online Assessment Invitation — Backend Engineer",
            "Please complete the coding assessment at the link below.",
            JobStatus.OA_RECEIVED,
        ),
        (
            "Interview invitation",
            "We would like to schedule an interview with you next week.",
            JobStatus.INTERVIEW,
        ),
        (
            "Update on your application",
            "Unfortunately, we are not moving forward with your candidacy.",
            JobStatus.REJECTED_COMPANY,
        ),
        (
            "Job Offer — Backend Engineer",
            "We are pleased to offer you the position.",
            JobStatus.OFFER,
        ),
        (
            "Application received",
            "Thanks for applying. We will review your materials.",
            None,
        ),
    ],
)
def test_classifies_oa_interview_rejection_and_offer(
    subject: str,
    body: str,
    expected: JobStatus | None,
) -> None:
    assert classify_status_email(_email(subject, body)) is expected


def test_rejection_wins_over_interview_and_assessment_terms() -> None:
    email = _email(
        "Update on your application",
        "Unfortunately, after your online assessment and interview we are not moving forward.",
    )
    assert classify_status_email(email) is JobStatus.REJECTED_COMPANY


def test_offer_wins_over_interview_terms() -> None:
    email = _email(
        "Next steps",
        "Following your interview, we are delighted to offer you the role.",
    )
    assert classify_status_email(email) is JobStatus.OFFER


@pytest.mark.parametrize(
    "sender",
    [
        "recruiter@gmail.com",
        "no-reply@greenhouse.io.evil.com",
        "no-reply@notgreenhouse.io",
    ],
)
async def test_non_ats_senders_are_ignored(sender: str) -> None:
    job = _job()
    service, store = _service([job])

    result = await service.sync(
        _email(
            "Online assessment",
            "Replay Labs invites you to complete the coding assessment.",
            sender=sender,
        )
    )

    assert result.outcome is StatusSyncOutcome.IGNORED_SENDER
    assert (await store.get_job(job.id)).status is JobStatus.APPLIED


async def test_oa_email_updates_only_the_matching_job() -> None:
    job = _job()
    other = _job(company="Other Co", seed="2")
    service, store = _service([job, other])

    result = await service.sync(
        _email(
            "Online assessment",
            "Replay Labs invites you to complete the coding assessment.",
        )
    )

    assert result.outcome is StatusSyncOutcome.UPDATED
    assert result.job_id == job.id
    assert result.status is JobStatus.OA_RECEIVED
    updated = await store.get_job(job.id)
    assert updated is not None
    assert updated.status is JobStatus.OA_RECEIVED
    assert updated.updated_at == NOW
    assert (await store.get_job(other.id)).status is JobStatus.APPLIED


async def test_unmatched_company_never_writes() -> None:
    job = _job()
    service, store = _service([job])

    result = await service.sync(_email("Online assessment", "Complete the coding assessment."))

    assert result.outcome is StatusSyncOutcome.UNMATCHED
    assert result.job_id is None
    assert (await store.get_job(job.id)).status is JobStatus.APPLIED


async def test_ambiguous_company_match_never_writes() -> None:
    first = _job()
    second = _job(seed="2")
    service, store = _service([first, second])

    result = await service.sync(
        _email(
            "Interview invitation",
            "Replay Labs would like to schedule an interview.",
        )
    )

    assert result.outcome is StatusSyncOutcome.AMBIGUOUS
    assert (await store.get_job(first.id)).status is JobStatus.APPLIED
    assert (await store.get_job(second.id)).status is JobStatus.APPLIED


async def test_same_status_is_unchanged_and_not_rewritten() -> None:
    job = _job(status=JobStatus.OA_RECEIVED)
    service, store = _service([job])

    result = await service.sync(_email("Online assessment", "Replay Labs coding assessment link."))

    assert result.outcome is StatusSyncOutcome.UNCHANGED
    updated = await store.get_job(job.id)
    assert updated is not None
    assert updated.status is JobStatus.OA_RECEIVED
    assert updated.updated_at is None


async def test_terminal_offer_cannot_be_downgraded() -> None:
    job = _job(status=JobStatus.OFFER)
    service, store = _service([job])

    result = await service.sync(_email("Online assessment", "Replay Labs coding assessment link."))

    assert result.outcome is StatusSyncOutcome.SKIPPED_TRANSITION
    assert (await store.get_job(job.id)).status is JobStatus.OFFER


async def test_status_sequence_advances_then_terminates() -> None:
    job = _job()
    service, store = _service([job])

    oa = await service.sync(_email("Online assessment", "Replay Labs coding assessment link."))
    interview = await service.sync(
        _email("Interview invitation", "Replay Labs would like to schedule an interview.")
    )
    rejection = await service.sync(
        _email("Application update", "Replay Labs: unfortunately, we are not moving forward.")
    )

    assert oa.status is JobStatus.OA_RECEIVED
    assert interview.status is JobStatus.INTERVIEW
    assert rejection.status is JobStatus.REJECTED_COMPANY
    assert (await store.get_job(job.id)).status is JobStatus.REJECTED_COMPANY


def test_match_jobs_prefers_the_longest_company_name() -> None:
    short = _job(company="Replay")
    long = _job(company="Replay Labs")
    email = _email("Update", "Replay Labs sent an update.")

    matches = match_jobs_for_email(email, [short, long])

    assert [job.id for job in matches] == [long.id]


async def test_store_failure_is_not_silent() -> None:
    service = StatusSyncService(store=_FailingStore([_job()]), clock=lambda: NOW)

    with pytest.raises(StatusSyncStoreError):
        await service.sync(_email("Online assessment", "Replay Labs coding assessment link."))


async def test_logs_never_contain_raw_subject_or_body_pii() -> None:
    job = _job()
    service, _ = _service([job])
    subject = "Replay Labs update for thowfiq@example.com"
    body = "Unfortunately, Replay Labs is not moving forward. Contact +919876543210 for questions."

    with capture_logs() as captured:
        await service.sync(_email(subject, body))

    rendered = json.dumps(captured, default=str)
    assert subject not in rendered
    assert "thowfiq@example.com" not in rendered
    assert "+919876543210" not in rendered
    assert any(event["event"] == "status_sync_processed" for event in captured)


def test_status_sync_result_is_strict() -> None:
    with pytest.raises(ValueError):
        StatusSyncOutcome("not-a-real-outcome")
    assert StatusSyncOutcome.UPDATED.value == "updated"


def test_unknown_kwarg_in_helper_email_model_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ParsedEmail.model_validate(
            {
                "sender": "no-reply@greenhouse.io",
                "subject": "x",
                "body_text": "y",
                "unexpected": True,
            }
        )
