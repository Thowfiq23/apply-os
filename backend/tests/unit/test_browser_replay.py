"""Offline tests for the 7-fixture replay registry, local server, and action runner."""

from __future__ import annotations

import urllib.error
import urllib.request
from pathlib import Path

import pytest
from pydantic import ValidationError

from apply_os.browser.adapters import FixtureBrowserSession
from apply_os.browser.models import BrowserActionError, ControlType
from apply_os.browser.replay import (
    ATS_FIXTURES,
    AtsFixtureSpec,
    FormReplayRunner,
    LocalAtsReplayServer,
    ReplayAction,
    ReplayActionType,
)
from apply_os.domain.models import ApplyErrorCode, AtsProvider

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ats"
_GREENHOUSE_URL = "https://boards.greenhouse.io/acme/jobs/1"
_ASHBY_URL = "https://jobs.ashbyhq.com/acme/1"
_ICIMS_URL = "https://acme.icims.com/jobs/1/application"


def _fixture(name: str) -> str:
    return (_FIXTURES / name).read_text(encoding="utf-8")


@pytest.mark.unit
def test_registry_contains_all_seven_sanitized_ats_fixtures() -> None:
    assert len(ATS_FIXTURES) == 7
    names = [spec.fixture_name for spec in ATS_FIXTURES]
    assert len(set(names)) == 7
    assert {spec.provider for spec in ATS_FIXTURES} == {
        AtsProvider.GREENHOUSE,
        AtsProvider.LEVER,
        AtsProvider.ASHBY,
        AtsProvider.WORKDAY,
        AtsProvider.ICIMS,
        AtsProvider.SUCCESSFACTORS,
        AtsProvider.SMARTRECRUITERS,
    }
    assert "successfactors_major_dropdown.html" in names
    for name in names:
        assert (_FIXTURES / name).is_file(), name


@pytest.mark.unit
@pytest.mark.parametrize("spec", ATS_FIXTURES, ids=lambda spec: spec.fixture_name)
async def test_every_fixture_parses_to_a_populated_snapshot(spec: AtsFixtureSpec) -> None:
    session = FixtureBrowserSession(_fixture(spec.fixture_name))
    snapshot = await session.goto(f"https://replay.local/{spec.fixture_name}")

    assert snapshot.fields
    assert len(snapshot.dom_state_hash) == 64
    if spec.fixture_name == "workday_captcha_otp.html":
        assert snapshot.has_captcha is True
        assert snapshot.has_otp_prompt is True


@pytest.mark.unit
async def test_successfactors_fixture_exposes_a_large_major_dropdown() -> None:
    session = FixtureBrowserSession(_fixture("successfactors_major_dropdown.html"))
    snapshot = await session.goto("https://career5.successfactors.eu/career?company=acme")

    major = next(field for field in snapshot.fields if "major" in field.label.casefold())
    assert major.control_type is ControlType.SELECT
    assert len(major.options) > 50
    assert "Artificial Intelligence and Data Science" in major.options
    assert "Computer Science and Engineering" in major.options


@pytest.mark.unit
def test_local_replay_server_serves_only_allowlisted_fixtures() -> None:
    server = LocalAtsReplayServer(_FIXTURES)

    with server:
        assert server.is_running is True
        with urllib.request.urlopen(
            server.url_for("greenhouse_standard.html"),
            timeout=5,
        ) as response:
            body = response.read().decode("utf-8")
            assert response.status == 200
            assert response.headers.get_content_type() == "text/html"
            assert "<html" in body.casefold()

        with pytest.raises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(f"{server.base_url}/missing.html", timeout=5)
        assert missing.value.code == 404

        with pytest.raises(urllib.error.HTTPError) as traversal:
            urllib.request.urlopen(
                f"{server.base_url}/..%2Fpyproject.toml",
                timeout=5,
            )
        assert traversal.value.code == 404

        with pytest.raises(ValueError):
            server.url_for("missing.html")

    assert server.is_running is False


@pytest.mark.unit
async def test_replay_runner_fills_greenhouse_form_and_captures_receipt() -> None:
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    runner = FormReplayRunner(session, fixture_name="greenhouse_standard.html")
    actions = [
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#first_name",
            value="Ada",
        ),
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#last_name",
            value="Lovelace",
        ),
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#email",
            value="ada@example.com",
        ),
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#phone",
            value="+91 90000 00000",
        ),
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#linkedin",
            value="https://www.linkedin.com/in/ada",
        ),
        ReplayAction(
            action=ReplayActionType.SELECT_OPTION,
            field_id="#major",
            option_text="Artificial Intelligence and Data Science",
        ),
        ReplayAction(
            action=ReplayActionType.SET_CHECKED,
            field_id="#sponsorship_no",
            checked=True,
        ),
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#why_join",
            value="I build deterministic agents.",
        ),
        ReplayAction(
            action=ReplayActionType.UPLOAD_FILE,
            field_id="#resume",
            value="C:/tmp/ada_resume.pdf",
        ),
        ReplayAction(
            action=ReplayActionType.CLICK_AND_SETTLE,
            field_id="#submit_application",
        ),
    ]

    result = await runner.run(_GREENHOUSE_URL, actions)
    fields = {field.field_id: field for field in result.receipt.final_snapshot.fields}

    assert result.receipt.step_count == len(actions)
    assert len(result.steps) == len(actions)
    assert result.steps[0].index == 1
    assert result.receipt.fixture_name == "greenhouse_standard.html"
    assert fields["#first_name"].current_value == "Ada"
    assert fields["#major"].current_value == "Artificial Intelligence and Data Science"
    assert fields["#resume"].current_value == "ada_resume.pdf"
    assert result.receipt.confirmation_detected is False
    assert result.receipt.screenshot_webp[:4] == b"RIFF"
    assert result.receipt.screenshot_webp[8:12] == b"WEBP"


@pytest.mark.unit
async def test_replay_runner_reobserves_ashby_conditional_fields() -> None:
    session = FixtureBrowserSession(_fixture("ashby_combobox.html"))
    runner = FormReplayRunner(session, fixture_name="ashby_combobox.html")
    actions = [
        ReplayAction(
            action=ReplayActionType.FILL_COMBOBOX,
            field_id="#university-combobox",
            query="Mass",
            option_text="Massachusetts Institute of Technology",
        ),
        ReplayAction(
            action=ReplayActionType.CLICK_AND_SETTLE,
            field_id="#visa-yes",
        ),
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#visa-details-text",
            value="H-1B transfer",
        ),
    ]

    result = await runner.run(_ASHBY_URL, actions)
    after_selection = result.steps[1].result.snapshot
    after_selection_fields = {field.field_id: field for field in after_selection.fields}
    final_fields = {field.field_id: field for field in result.receipt.final_snapshot.fields}

    assert "#visa-details-text" in after_selection_fields
    assert final_fields["#visa-details-text"].current_value == "H-1B transfer"
    assert final_fields["#university-combobox"].current_value == (
        "Massachusetts Institute of Technology"
    )
    assert result.receipt.step_count == 3


@pytest.mark.unit
async def test_replay_runner_handles_multistep_fixture_and_captures_confirmation() -> None:
    session = FixtureBrowserSession(_fixture("icims_multi_step.html"))
    runner = FormReplayRunner(session, fixture_name="icims_multi_step.html")
    actions = [
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#first_name",
            value="Ada",
        ),
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#last_name",
            value="Lovelace",
        ),
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#email",
            value="ada@example.com",
        ),
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#phone",
            value="+91 90000 00000",
        ),
        ReplayAction(
            action=ReplayActionType.CLICK_AND_SETTLE,
            field_id="#continue-to-step-two",
        ),
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#cover-letter",
            value="I would like to build reliable backend systems.",
        ),
        ReplayAction(
            action=ReplayActionType.UPLOAD_FILE,
            field_id="#resume",
            value="C:/tmp/ada_resume.pdf",
        ),
        ReplayAction(
            action=ReplayActionType.SET_CHECKED,
            field_id="#certify",
            checked=True,
        ),
        ReplayAction(
            action=ReplayActionType.CLICK_AND_SETTLE,
            field_id="#submit-application",
        ),
    ]

    result = await runner.run(_ICIMS_URL, actions)
    step_two = result.steps[4].result.snapshot
    step_two_fields = {field.field_id: field for field in step_two.fields}
    final_fields = {field.field_id: field for field in result.receipt.final_snapshot.fields}
    final = result.receipt.final_snapshot

    assert step_two.step_indicator == "Step 2 of 2"
    assert "#first_name" not in step_two_fields
    assert "#cover-letter" in step_two_fields
    assert final_fields["#cover-letter"].current_value == (
        "I would like to build reliable backend systems."
    )
    assert final.url.endswith("/thank-you")
    assert "Application submitted" in final.page_title
    assert result.receipt.confirmation_detected is True
    assert result.receipt.screenshot_webp[:4] == b"RIFF"


@pytest.mark.unit
async def test_replay_runner_raises_selector_drift_on_repeated_dom_hash() -> None:
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    runner = FormReplayRunner(session, fixture_name="greenhouse_standard.html")
    actions = [
        ReplayAction(
            action=ReplayActionType.CLICK_AND_SETTLE,
            field_id="#first_name",
        ),
        ReplayAction(
            action=ReplayActionType.CLICK_AND_SETTLE,
            field_id="#first_name",
        ),
    ]

    with pytest.raises(BrowserActionError) as exc_info:
        await runner.run(_GREENHOUSE_URL, actions)

    assert exc_info.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT
    assert "dom hash" in str(exc_info.value).casefold()


@pytest.mark.unit
async def test_replay_runner_raises_selector_drift_after_twelve_steps() -> None:
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    runner = FormReplayRunner(session, fixture_name="greenhouse_standard.html")
    actions = [
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#first_name",
            value=f"Ada {index}",
        )
        for index in range(13)
    ]

    with pytest.raises(BrowserActionError) as exc_info:
        await runner.run(_GREENHOUSE_URL, actions)

    assert exc_info.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT
    assert "budget" in str(exc_info.value).casefold()


@pytest.mark.unit
def test_replay_action_rejects_unknown_fields_and_incomplete_payloads() -> None:
    with pytest.raises(ValidationError):
        ReplayAction.model_validate(
            {
                "action": ReplayActionType.FILL_TEXT,
                "field_id": "#first_name",
                "value": "Ada",
                "unexpected": True,
            }
        )

    with pytest.raises(ValidationError):
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#first_name",
        )

    with pytest.raises(ValidationError):
        ReplayAction(
            action=ReplayActionType.FILL_COMBOBOX,
            field_id="#university-combobox",
            option_text="Massachusetts Institute of Technology",
        )
