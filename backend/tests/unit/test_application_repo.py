"""Offline tests for the immutable ``application_logs`` audit repository."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from apply_os.db.application_repo import (
    ApplicationOutcome,
    ApplicationRunRecord,
    InMemoryApplicationLogStore,
    utc_day_start,
)
from apply_os.domain.models import (
    ApplyErrorCode,
    BrowserTier,
    CriticReport,
    QATranscriptEntry,
    ResumeTrack,
    RunMode,
)


def _record(
    job_id: UUID, *, outcome: ApplicationOutcome = ApplicationOutcome.DRY_RUN_PASSED
) -> ApplicationRunRecord:
    return ApplicationRunRecord(
        job_id=job_id,
        run_mode=RunMode.DRY_RUN.value,
        browser_tier_used=BrowserTier.TIER_2_PATCHRIGHT.value,
        resume_track=ResumeTrack.AI_ML_AGENTIC.value,
        resume_variant_hash="a" * 64,
        selected_chunk_ids=[uuid4()],
        resume_storage_path="runs/run-1/resume_aaaaaaaaaaaaaaaa.pdf",
        screenshot_storage_path="runs/run-1/final.webp",
        qa_transcript=[
            QATranscriptEntry(
                field_label="Why do you want to join?",
                tier_used=2,
                retrieved_chunk_ids=[],
                answer="Grounded answer.",
                confidence=0.95,
            )
        ],
        critic_report=CriticReport(
            passed=True,
            checked_at=datetime(2026, 1, 1, tzinfo=UTC),
            resume_track=ResumeTrack.AI_ML_AGENTIC,
        ),
        total_tokens_used=42,
        duration_ms=1200,
        outcome=outcome.value,
        applied_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_application_record_is_strict_and_round_trips_json() -> None:
    job_id = uuid4()
    record = _record(job_id)

    assert record.outcome is ApplicationOutcome.DRY_RUN_PASSED
    assert record.run_mode == "DRY_RUN"
    assert record.resume_track == "ai_ml_agentic"

    with pytest.raises(ValidationError):
        ApplicationRunRecord.model_validate({**record.model_dump(mode="json"), "unexpected": True})

    with pytest.raises(ValidationError):
        ApplicationRunRecord.model_validate(
            {**record.model_dump(mode="json"), "run_mode": "SOMETIMES"}
        )


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (ApplicationOutcome.APPLIED, "applied"),
        (ApplicationOutcome.DRY_RUN_PASSED, "dry_run_passed"),
        (ApplicationOutcome.FAILED, "failed"),
    ],
)
def test_application_outcome_values_match_job_status(
    outcome: ApplicationOutcome,
    expected: str,
) -> None:
    assert outcome.value == expected


async def test_in_memory_application_log_store_returns_copies_newest_first() -> None:
    job_id = uuid4()
    store = InMemoryApplicationLogStore()
    first = _record(job_id)
    second = first.model_copy(
        update={
            "id": uuid4(),
            "applied_at": datetime(2026, 1, 2, tzinfo=UTC),
            "outcome": ApplicationOutcome.FAILED,
            "critic_report": None,
        }
    )

    await store.record_run(first)
    await store.record_run(second)
    rows = await store.list_runs(job_id)

    assert [row.applied_at for row in rows] == [
        datetime(2026, 1, 2, tzinfo=UTC),
        datetime(2026, 1, 1, tzinfo=UTC),
    ]
    rows[0].outcome = ApplicationOutcome.APPLIED
    assert (await store.list_runs(job_id))[0].outcome is ApplicationOutcome.FAILED


async def test_in_memory_application_log_store_filters_by_job() -> None:
    store = InMemoryApplicationLogStore()
    kept_job = uuid4()
    other_job = uuid4()
    await store.record_run(_record(kept_job))
    await store.record_run(_record(other_job))

    rows = await store.list_runs(kept_job)

    assert len(rows) == 1
    assert rows[0].job_id == kept_job


async def test_count_applied_since_only_counts_in_window_applied_rows() -> None:
    store = InMemoryApplicationLogStore()
    applied = _record(uuid4(), outcome=ApplicationOutcome.APPLIED)
    earlier = _record(uuid4(), outcome=ApplicationOutcome.APPLIED).model_copy(
        update={"id": uuid4(), "applied_at": datetime(2025, 12, 31, tzinfo=UTC)}
    )
    dry_run = _record(uuid4())
    await store.record_run(applied)
    await store.record_run(earlier)
    await store.record_run(dry_run)

    count = await store.count_applied_since(datetime(2026, 1, 1, tzinfo=UTC))

    assert count == 1


def test_utc_day_start_normalizes_to_utc_midnight() -> None:
    moment = datetime(2026, 1, 1, 23, 59, 59, tzinfo=UTC)

    assert utc_day_start(moment) == datetime(2026, 1, 1, tzinfo=UTC)


def test_record_rejects_invalid_error_shape() -> None:
    record = _record(uuid4())
    with pytest.raises(ValidationError):
        ApplicationRunRecord.model_validate(
            {
                **record.model_dump(mode="json"),
                "outcome": "what",
            }
        )
    assert ApplyErrorCode.CRITIC_VALIDATION_FAILED.value == "CRITIC_VALIDATION_FAILED"
