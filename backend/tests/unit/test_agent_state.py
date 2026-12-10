"""Offline tests for the strictly msgpack-serializable application state."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID

import ormsgpack
import pytest
from pydantic import ValidationError

from apply_os.agent import (
    ApplicationStateModel,
    ObservedControl,
    new_application_state,
    validate_application_state,
)
from apply_os.browser.models import BrowserTier
from apply_os.browser.pruner import extract_dom_snapshot
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    PlannedFieldFill,
    QATranscriptEntry,
    ResumeTrack,
    RunMode,
)


def _snapshot_controls() -> list[dict[str, object]]:
    html = (
        "<html><head><title>Replay</title></head><body><form>"
        '<label for="first_name">First Name</label>'
        '<input id="first_name" name="first_name" type="text" required />'
        '<label for="major">Major</label>'
        '<select id="major" name="major"><option>AI</option></select>'
        "</form></body></html>"
    )
    snapshot = extract_dom_snapshot(
        html,
        url="https://replay.local/form.html",
        tier_used=BrowserTier.TIER_2_PATCHRIGHT,
    )
    return [ObservedControl.from_pruned(field).model_dump(mode="json") for field in snapshot.fields]


def _full_state() -> dict[str, object]:
    state = dict(
        new_application_state(
            run_id="run-1",
            job_id="job-1",
            thread_id="thread-1",
            run_mode=RunMode.DRY_RUN,
            ats_provider=AtsProvider.GREENHOUSE,
            apply_url="https://replay.local/greenhouse_standard.html",
            domain_tag=DomainTag.SWE_BACKEND,
            apply_deadline=datetime(2026, 12, 31, tzinfo=UTC),
        )
    )
    state["observed_fields"] = _snapshot_controls()
    state["planned_fills"] = [
        PlannedFieldFill(
            field_id="#first_name",
            value="Ada",
            tier_used=0,
            confidence=1.0,
            source="user_vault:first_name",
        ).model_dump(mode="json")
    ]
    state["qa_transcript"] = [
        QATranscriptEntry(
            field_label="Why do you want to join?",
            tier_used=2,
            retrieved_chunk_ids=[UUID("00000000-0000-0000-0000-000000000001")],
            answer="Grounded answer.",
            confidence=0.93,
        ).model_dump(mode="json")
    ]
    state["critic_report"] = None
    state["error_code"] = ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED.value
    state["resume_track"] = ResumeTrack.AI_ML_AGENTIC.value
    return state


def test_application_state_round_trips_through_strict_msgpack() -> None:
    state = _full_state()

    packed = ormsgpack.packb(state)
    unpacked = ormsgpack.unpackb(packed)
    normalized = validate_application_state(unpacked)

    assert normalized["run_id"] == "run-1"
    assert normalized["run_mode"] == RunMode.DRY_RUN.value
    assert normalized["resume_track"] == ResumeTrack.AI_ML_AGENTIC.value
    assert normalized["observed_fields"][0]["field_id"] == "#first_name"
    assert normalized["qa_transcript"][0]["retrieved_chunk_ids"] == [
        "00000000-0000-0000-0000-000000000001"
    ]
    assert normalized["error_code"] == ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED.value
    assert json.loads(json.dumps(normalized)) == normalized


def test_validated_state_contains_only_json_primitives() -> None:
    normalized = validate_application_state(_full_state())

    def _assert_primitive(value: object) -> None:
        if isinstance(value, dict):
            for key, nested in value.items():
                assert isinstance(key, str)
                _assert_primitive(nested)
            return
        if isinstance(value, list):
            for nested in value:
                _assert_primitive(nested)
            return
        assert value is None or isinstance(value, (str, int, float, bool))

    _assert_primitive(normalized)


def test_state_model_rejects_unknown_keys_and_bad_enums() -> None:
    state = _full_state()
    state["unexpected"] = True
    with pytest.raises(ValidationError):
        ApplicationStateModel.model_validate(state)

    bad_mode = _full_state()
    bad_mode["run_mode"] = "SOMETIMES"
    with pytest.raises(ValidationError):
        ApplicationStateModel.model_validate(bad_mode)


def test_new_state_is_validated_and_defaults_are_serializable() -> None:
    state = new_application_state(
        run_id="run-2",
        job_id="job-2",
        thread_id="thread-2",
        run_mode=RunMode.CO_PILOT,
        ats_provider=AtsProvider.LEVER,
        apply_url="https://replay.local/lever_standard.html",
        domain_tag=DomainTag.AI_ML_AGENTIC,
    )

    assert state["run_mode"] == "CO_PILOT"
    assert state["resume_track"] == ResumeTrack.AI_ML_AGENTIC.value
    assert state["step_count"] == 0
    assert state["submitted"] is False
    assert ormsgpack.unpackb(ormsgpack.packb(state))["job_id"] == "job-2"
