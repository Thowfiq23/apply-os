"""Offline TDD tests for typed ATS form actions and the conditional mutation loop."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from pydantic import ValidationError
from structlog.testing import capture_logs

from apply_os.browser.adapters import FixtureBrowserSession
from apply_os.browser.form_actions import (
    AtsFormActions,
    HumanChallenge,
    MutationTransition,
    SnapshotDelta,
    choose_combobox_option,
    detect_human_challenge,
    diff_snapshots,
    guard_human_challenge,
    select_major_option,
)
from apply_os.browser.models import (
    BrowserActionError,
    BrowserTier,
    ControlType,
    DomSnapshot,
    PrunedField,
)
from apply_os.browser.replay import (
    ATS_FIXTURES,
    AtsFixtureSpec,
    ReplayAction,
    ReplayActionType,
)
from apply_os.domain.models import ApplyErrorCode

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ats"
_GREENHOUSE_URL = "https://boards.greenhouse.io/acme/jobs/1"
_ASHBY_URL = "https://jobs.ashbyhq.com/acme/1"
_ICIMS_URL = "https://acme.icims.com/jobs/1/application"
_WORKDAY_URL = "https://acme.workday.com/job/1/apply"
_SUCCESSFACTORS_URL = "https://career5.successfactors.eu/career?company=acme"

_CSE_PRIORITIES = (
    "Artificial Intelligence and Data Science",
    "Computer Science and Engineering",
    "Computer Science",
    "Data Science",
    "Information Technology",
)
_AI_DATA_PRIORITIES = (
    "Artificial Intelligence and Data Science",
    "Data Science",
    "Artificial Intelligence",
    "Computer Science and Engineering",
    "Computer Science",
)


def _fixture(name: str) -> str:
    return (_FIXTURES / name).read_text(encoding="utf-8")


def _field_map(snapshot: DomSnapshot) -> dict[str, object]:
    return {field.field_id: field for field in snapshot.fields}


def _is_placeholder(text: str) -> bool:
    lowered = text.strip().casefold()
    return not lowered or lowered.startswith(
        ("select ", "choose ", "please select", "please choose")
    )


def _first_selectable(options: list[str]) -> str | None:
    for option in options:
        if not _is_placeholder(option):
            return option
    return None


@pytest.mark.unit
@pytest.mark.parametrize("spec", ATS_FIXTURES, ids=lambda spec: spec.fixture_name)
async def test_challenge_detectors_and_hash_stability_across_all_fixtures(
    spec: AtsFixtureSpec,
) -> None:
    session = FixtureBrowserSession(_fixture(spec.fixture_name))
    snapshot = await session.goto(f"https://replay.local/{spec.fixture_name}")
    repeated = await session.snapshot()

    assert snapshot.fields
    assert repeated.dom_state_hash == snapshot.dom_state_hash
    assert snapshot.has_captcha is spec.has_captcha
    assert snapshot.has_otp_prompt is spec.has_otp_prompt

    challenge = detect_human_challenge(snapshot)
    if spec.fixture_name == "workday_captcha_otp.html":
        assert challenge is HumanChallenge.CAPTCHA
    else:
        assert challenge is None


@pytest.mark.unit
def test_select_major_option_prefers_exact_priority_match() -> None:
    options = [
        "Select a major",
        "Computer Science and Engineering",
        "Artificial Intelligence and Data Science",
        "Computer Science",
        "Other",
    ]

    selection = select_major_option(options, _AI_DATA_PRIORITIES)

    assert selection.selected_option == "Artificial Intelligence and Data Science"
    assert selection.matched_priority == "Artificial Intelligence and Data Science"
    assert selection.used_fallback is False
    assert selection.option_count == 5


@pytest.mark.unit
def test_select_major_option_uses_ordered_fallback_before_looser_matches() -> None:
    options = [
        "Select a major",
        "Information Technology",
        "Computer Science",
        "Computer Science and Engineering",
        "Other",
    ]

    selection = select_major_option(options, _CSE_PRIORITIES)

    assert selection.selected_option == "Computer Science and Engineering"
    assert selection.matched_priority == "Computer Science and Engineering"
    assert selection.used_fallback is True


@pytest.mark.unit
def test_select_major_option_never_silently_chooses_other() -> None:
    options = ["Select a major", "Other", "Mechanical Engineering"]

    with pytest.raises(BrowserActionError) as exc_info:
        select_major_option(options, _CSE_PRIORITIES)

    assert exc_info.value.error_code is ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED
    assert "option" in str(exc_info.value).casefold()


@pytest.mark.unit
def test_select_major_option_rejects_empty_options_and_priorities() -> None:
    with pytest.raises(BrowserActionError) as exc_info:
        select_major_option([], _CSE_PRIORITIES)
    assert exc_info.value.error_code is ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED

    with pytest.raises(ValueError):
        select_major_option(["Computer Science"], [])


@pytest.mark.unit
async def test_select_major_option_handles_the_successfactors_long_dropdown() -> None:
    session = FixtureBrowserSession(_fixture("successfactors_major_dropdown.html"))
    snapshot = await session.goto(_SUCCESSFACTORS_URL)
    field = next(field for field in snapshot.fields if field.field_id == "#major")

    assert len(field.options) > 50
    selection = select_major_option(field.options, _CSE_PRIORITIES)
    assert selection.selected_option == "Artificial Intelligence and Data Science"


@pytest.mark.unit
def test_choose_combobox_option_prefers_the_country_prefix_over_dom_order() -> None:
    options = [
        "British Indian Ocean Territory +246",
        "India +91",
    ]

    assert choose_combobox_option(options, "India") == 1
    assert choose_combobox_option(options, "India +91") == 1


@pytest.mark.unit
def test_choose_combobox_option_returns_none_without_a_match() -> None:
    assert choose_combobox_option(["Yes", "No"], "Maybe") is None
    assert choose_combobox_option(["Yes", "No"], "   ") is None


@pytest.mark.unit
def test_diff_snapshots_reports_revealed_and_removed_fields() -> None:
    before = _snapshot_with_fields("#first_name", "#email")
    after = _snapshot_with_fields("#email", "#cover-letter", step="Step 2 of 2")

    delta = diff_snapshots(before, after)

    assert delta.changed is True
    assert delta.revealed_field_ids == ["#cover-letter"]
    assert delta.removed_field_ids == ["#first_name"]


@pytest.mark.unit
async def test_form_handlers_cover_every_non_button_control_in_all_fixtures(
    tmp_path: Path,
) -> None:
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 offline")

    for spec in ATS_FIXTURES:
        session = FixtureBrowserSession(_fixture(spec.fixture_name))
        actions = AtsFormActions(session, max_iterations=40)
        snapshot = await actions.navigate(
            f"https://replay.local/{spec.fixture_name}",
            guard=False,
        )
        exercised: set[ControlType] = set()

        for field in snapshot.fields:
            control = field.control_type
            if control in {
                ControlType.BUTTON,
                ControlType.SUBMIT,
            }:
                continue
            if control in {
                ControlType.TEXT,
                ControlType.EMAIL,
                ControlType.TEL,
                ControlType.NUMBER,
                ControlType.TEXTAREA,
            }:
                await actions.fill_text(field.field_id, "replay", guard=False)
            elif control is ControlType.SELECT:
                option = _first_selectable(field.options)
                assert option is not None, (spec.fixture_name, field.field_id)
                await actions.select_option(field.field_id, option, guard=False)
            elif control is ControlType.COMBOBOX:
                option = _first_selectable(field.options)
                assert option is not None, (spec.fixture_name, field.field_id)
                await actions.fill_combobox(
                    field.field_id,
                    query=option[:4],
                    option_text=option,
                    guard=False,
                )
            elif control in {ControlType.RADIO, ControlType.CHECKBOX}:
                await actions.set_checked(field.field_id, True, guard=False)
            elif control is ControlType.FILE:
                await actions.upload_resume(field.field_id, resume, guard=False)
            else:
                raise AssertionError(f"unhandled control {control!r}")
            exercised.add(control)

        expected = {
            field.control_type
            for field in snapshot.fields
            if field.control_type not in {ControlType.BUTTON, ControlType.SUBMIT}
        }
        assert exercised == expected, spec.fixture_name


@pytest.mark.unit
async def test_fill_text_reobserves_value_and_never_logs_the_value() -> None:
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    actions = AtsFormActions(session)
    await actions.navigate(_GREENHOUSE_URL)

    with capture_logs() as logs:
        transition = await actions.fill_text("#email", "confidential@example.com")

    assert transition.changed is True
    assert transition.action.action is ReplayActionType.FILL_TEXT
    snapshot = await actions.observe()
    assert _field_map(snapshot)["#email"].current_value == "confidential@example.com"
    assert logs
    serialized = repr(logs)
    assert "confidential@example.com" not in serialized
    assert "form_action_applied" in serialized


@pytest.mark.unit
@pytest.mark.parametrize(
    ("action", "field_id"),
    [
        (ReplayActionType.FILL_TEXT, "#major"),
        (ReplayActionType.SELECT_OPTION, "#first_name"),
        (ReplayActionType.FILL_COMBOBOX, "#first_name"),
        (ReplayActionType.SET_CHECKED, "#first_name"),
        (ReplayActionType.UPLOAD_FILE, "#first_name"),
    ],
)
async def test_apply_rejects_actions_that_do_not_match_the_control_type(
    action: ReplayActionType,
    field_id: str,
    tmp_path: Path,
) -> None:
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    actions = AtsFormActions(session)
    await actions.navigate(_GREENHOUSE_URL)
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4")

    replay_action = ReplayAction(
        action=action,
        field_id=field_id,
        value=str(resume) if action is ReplayActionType.UPLOAD_FILE else "replay",
        query="replay" if action is ReplayActionType.FILL_COMBOBOX else None,
        option_text="replay"
        if action in {ReplayActionType.FILL_COMBOBOX, ReplayActionType.SELECT_OPTION}
        else None,
        checked=True if action is ReplayActionType.SET_CHECKED else None,
    )

    with pytest.raises(BrowserActionError) as exc_info:
        await actions.apply(replay_action)

    assert exc_info.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT


@pytest.mark.unit
async def test_apply_rejects_a_missing_field() -> None:
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    actions = AtsFormActions(session)
    await actions.navigate(_GREENHOUSE_URL)

    with pytest.raises(BrowserActionError) as exc_info:
        await actions.fill_text("#does-not-exist", "replay")

    assert exc_info.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT
    assert "not present" in str(exc_info.value).casefold()


@pytest.mark.unit
async def test_fill_combobox_search_and_select_updates_the_value() -> None:
    session = FixtureBrowserSession(_fixture("ashby_combobox.html"))
    actions = AtsFormActions(session)
    await actions.navigate(_ASHBY_URL)

    transition = await actions.fill_combobox(
        "#university-combobox",
        query="Mass",
        option_text="Massachusetts Institute of Technology",
    )
    snapshot = await actions.observe()

    assert transition.changed is True
    assert _field_map(snapshot)["#university-combobox"].current_value == (
        "Massachusetts Institute of Technology"
    )


@pytest.mark.unit
async def test_fill_combobox_raises_selector_drift_when_option_is_missing() -> None:
    session = FixtureBrowserSession(_fixture("ashby_combobox.html"))
    actions = AtsFormActions(session)
    await actions.navigate(_ASHBY_URL)

    with pytest.raises(BrowserActionError) as exc_info:
        await actions.fill_combobox(
            "#university-combobox",
            query="Nowhere",
            option_text="Nowhere University",
        )

    assert exc_info.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT


@pytest.mark.unit
async def test_radio_group_selection_is_exclusive() -> None:
    session = FixtureBrowserSession(_fixture("smartrecruiters_standard.html"))
    actions = AtsFormActions(session)
    await actions.navigate("https://jobs.smartrecruiters.com/Acme/1")

    await actions.set_checked("#auth_yes", True)
    fields = _field_map(await actions.observe())
    assert fields["#auth_yes"].checked is True
    assert fields["#auth_no"].checked is False

    await actions.set_checked("#auth_no", True)
    fields = _field_map(await actions.observe())
    assert fields["#auth_yes"].checked is False
    assert fields["#auth_no"].checked is True


@pytest.mark.unit
async def test_checkbox_roundtrip_changes_the_dom_hash() -> None:
    session = FixtureBrowserSession(_fixture("smartrecruiters_standard.html"))
    actions = AtsFormActions(session)
    initial = await actions.navigate("https://jobs.smartrecruiters.com/Acme/1")

    checked = await actions.set_checked("#consent", True)
    unchecked = await actions.set_checked("#consent", False)

    assert checked.changed is True
    assert checked.before_hash == initial.dom_state_hash
    assert unchecked.changed is True
    assert unchecked.after_hash == initial.dom_state_hash


@pytest.mark.unit
async def test_set_checked_rejects_unchecking_a_radio() -> None:
    session = FixtureBrowserSession(_fixture("smartrecruiters_standard.html"))
    actions = AtsFormActions(session)
    await actions.navigate("https://jobs.smartrecruiters.com/Acme/1")

    with pytest.raises(BrowserActionError) as exc_info:
        await actions.set_checked("#auth_yes", False)

    assert exc_info.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT


@pytest.mark.unit
async def test_upload_resume_records_the_basename(tmp_path: Path) -> None:
    resume = tmp_path / "ada_resume.pdf"
    resume.write_bytes(b"%PDF-1.4 offline")
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    actions = AtsFormActions(session)
    await actions.navigate(_GREENHOUSE_URL)

    transition = await actions.upload_resume("#resume", resume)
    snapshot = await actions.observe()

    assert transition.changed is True
    assert _field_map(snapshot)["#resume"].current_value == "ada_resume.pdf"
    assert session.uploaded_files["#resume"] == str(resume)


@pytest.mark.unit
def test_upload_verification_accepts_a_replaced_file_input(tmp_path: Path) -> None:
    resume = tmp_path / "ada_resume.pdf"
    resume.write_bytes(b"%PDF-1.4 offline")
    field = PrunedField(
        field_id="#resume",
        tag="input",
        control_type=ControlType.FILE,
        label="Resume",
    )
    before = DomSnapshot(
        url=_GREENHOUSE_URL,
        page_title="Acme",
        tier_used=BrowserTier.TIER_2_PATCHRIGHT,
        fields=[field],
        dom_state_hash=hashlib.sha256(b"before").hexdigest(),
    )
    after = before.model_copy(
        update={
            "fields": [],
            "dom_state_hash": hashlib.sha256(b"after").hexdigest(),
        }
    )
    action = ReplayAction(
        action=ReplayActionType.UPLOAD_FILE,
        field_id="#resume",
        value=str(resume),
    )

    AtsFormActions._verify_action(field, action, after)


@pytest.mark.unit
def test_upload_verification_rejects_a_different_retained_filename(tmp_path: Path) -> None:
    resume = tmp_path / "ada_resume.pdf"
    resume.write_bytes(b"%PDF-1.4 offline")
    field = PrunedField(
        field_id="#resume",
        tag="input",
        control_type=ControlType.FILE,
        label="Resume",
    )
    before = DomSnapshot(
        url=_GREENHOUSE_URL,
        page_title="Acme",
        tier_used=BrowserTier.TIER_2_PATCHRIGHT,
        fields=[field],
        dom_state_hash=hashlib.sha256(b"before").hexdigest(),
    )
    after = before.model_copy(
        update={
            "fields": [field.model_copy(update={"current_value": "other.pdf"})],
            "dom_state_hash": hashlib.sha256(b"after").hexdigest(),
        }
    )
    action = ReplayAction(
        action=ReplayActionType.UPLOAD_FILE,
        field_id="#resume",
        value=str(resume),
    )

    with pytest.raises(BrowserActionError) as exc_info:
        AtsFormActions._verify_action(field, action, after)

    assert exc_info.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT


@pytest.mark.unit
async def test_upload_resume_rejects_invalid_or_missing_files(tmp_path: Path) -> None:
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    actions = AtsFormActions(session)
    await actions.navigate(_GREENHOUSE_URL)
    invalid = tmp_path / "resume.txt"
    invalid.write_text("not a pdf", encoding="utf-8")

    with pytest.raises(BrowserActionError) as wrong_suffix:
        await actions.upload_resume("#resume", invalid)
    assert wrong_suffix.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT

    with pytest.raises(BrowserActionError) as missing:
        await actions.upload_resume("#resume", tmp_path / "absent.pdf")
    assert missing.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT


@pytest.mark.unit
async def test_fill_major_selects_the_legal_degree_on_successfactors() -> None:
    session = FixtureBrowserSession(_fixture("successfactors_major_dropdown.html"))
    actions = AtsFormActions(session)
    await actions.navigate(_SUCCESSFACTORS_URL)

    result = await actions.fill_major("#major", _CSE_PRIORITIES)

    assert result.selection.selected_option == "Artificial Intelligence and Data Science"
    assert result.selection.used_fallback is False
    assert result.transition.changed is True
    snapshot = await actions.observe()
    assert _field_map(snapshot)["#major"].current_value == (
        "Artificial Intelligence and Data Science"
    )


@pytest.mark.unit
async def test_fill_major_never_selects_other_and_raises_hitl() -> None:
    session = FixtureBrowserSession(
        """
        <html><body><form>
          <label for="major">Major</label>
          <select id="major">
            <option value="">Select a major</option>
            <option value="other">Other</option>
            <option value="mech">Mechanical Engineering</option>
          </select>
        </form></body></html>
        """
    )
    actions = AtsFormActions(session)
    await actions.navigate("https://replay.local/major.html")

    with pytest.raises(BrowserActionError) as exc_info:
        await actions.fill_major("#major", _CSE_PRIORITIES)

    assert exc_info.value.error_code is ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED


@pytest.mark.unit
async def test_conditional_loop_reobserves_ashby_visa_fields() -> None:
    session = FixtureBrowserSession(_fixture("ashby_combobox.html"))
    actions = AtsFormActions(session)
    initial = await actions.navigate(_ASHBY_URL)
    assert "#visa-details-text" not in _field_map(initial)

    result = await actions.run_conditional_loop(
        [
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
    )
    final_fields = _field_map(result.final_snapshot)

    assert result.iterations == 3
    assert "#visa-details-text" in result.revealed_field_ids
    assert "#visa-details-text" in result.transitions[1].revealed_field_ids
    assert final_fields["#visa-details-text"].current_value == "H-1B transfer"


@pytest.mark.unit
async def test_conditional_loop_completes_the_icims_two_step_form(tmp_path: Path) -> None:
    resume = tmp_path / "ada_resume.pdf"
    resume.write_bytes(b"%PDF-1.4 offline")
    session = FixtureBrowserSession(_fixture("icims_multi_step.html"))
    actions = AtsFormActions(session)
    await actions.navigate(_ICIMS_URL)

    result = await actions.run_conditional_loop(
        [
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
                value=str(resume),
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
    )

    assert result.final_snapshot.url.endswith("/thank-you")
    assert result.final_snapshot.step_indicator == "Step 2 of 2"
    assert "#cover-letter" in result.revealed_field_ids
    assert result.transitions[4].step_indicator == "Step 2 of 2"


@pytest.mark.unit
async def test_conditional_loop_raises_selector_drift_on_repeated_dom_hash() -> None:
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    actions = AtsFormActions(session)
    await actions.navigate(_GREENHOUSE_URL)

    with pytest.raises(BrowserActionError) as exc_info:
        await actions.run_conditional_loop(
            [
                ReplayAction(
                    action=ReplayActionType.CLICK_AND_SETTLE,
                    field_id="#first_name",
                ),
                ReplayAction(
                    action=ReplayActionType.CLICK_AND_SETTLE,
                    field_id="#first_name",
                ),
            ]
        )

    assert exc_info.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT
    assert "dom hash" in str(exc_info.value).casefold()


@pytest.mark.unit
async def test_conditional_loop_raises_selector_drift_after_the_step_budget() -> None:
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    actions = AtsFormActions(session, max_iterations=12)
    await actions.navigate(_GREENHOUSE_URL)
    actions_list = [
        ReplayAction(
            action=ReplayActionType.FILL_TEXT,
            field_id="#first_name",
            value=f"Ada {index}",
        )
        for index in range(13)
    ]

    with pytest.raises(BrowserActionError) as exc_info:
        await actions.run_conditional_loop(actions_list)

    assert exc_info.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT
    assert "budget" in str(exc_info.value).casefold()


@pytest.mark.unit
async def test_workday_captcha_is_guarded_before_any_action() -> None:
    session = FixtureBrowserSession(_fixture("workday_captcha_otp.html"))
    actions = AtsFormActions(session)

    with pytest.raises(BrowserActionError) as exc_info:
        await actions.navigate(_WORKDAY_URL)
    assert exc_info.value.error_code is ApplyErrorCode.CAPTCHA_HITL_REQUIRED

    snapshot = await actions.navigate(_WORKDAY_URL, guard=False)
    with pytest.raises(BrowserActionError) as observe_error:
        await actions.observe()
    assert observe_error.value.error_code is ApplyErrorCode.CAPTCHA_HITL_REQUIRED

    otp_only = snapshot.model_copy(
        update={"has_captcha": False, "has_otp_prompt": True},
    )
    with pytest.raises(BrowserActionError) as otp_error:
        guard_human_challenge(otp_only)
    assert otp_error.value.error_code is ApplyErrorCode.OTP_HITL_REQUIRED


@pytest.mark.unit
def test_form_action_models_are_strict() -> None:
    with pytest.raises(ValidationError):
        SnapshotDelta(
            before_hash="a" * 64,
            after_hash="b" * 64,
            changed=True,
            revealed_field_ids=[],
            removed_field_ids=[],
            unexpected=True,
        )

    with pytest.raises(ValidationError):
        MutationTransition(
            action=ReplayAction(
                action=ReplayActionType.FILL_TEXT,
                field_id="#first_name",
                value="Ada",
            ),
            before_hash="a" * 64,
            after_hash="b" * 64,
            changed=True,
            revealed_field_ids=[],
            removed_field_ids=[],
            unexpected=True,
        )


def _snapshot_with_fields(*field_ids: str, step: str | None = None) -> DomSnapshot:
    digest = hashlib.sha256(("|".join(field_ids) + "|" + (step or "")).encode("utf-8")).hexdigest()
    return DomSnapshot(
        url="https://replay.local/form.html",
        page_title="Replay",
        tier_used=BrowserTier.TIER_2_PATCHRIGHT,
        fields=[
            PrunedField(
                field_id=field_id,
                tag="input",
                control_type=ControlType.TEXT,
                label=field_id,
            )
            for field_id in field_ids
        ],
        dom_state_hash=digest,
        step_indicator=step,
    )
