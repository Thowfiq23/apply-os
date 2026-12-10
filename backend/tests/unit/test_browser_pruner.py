"""Offline tests for the pure DOM pruner and WebP compression helpers."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from apply_os.browser.models import BrowserTier, ControlType, DomSnapshot, PrunedField
from apply_os.browser.pruner import (
    compress_png_to_webp,
    extract_dom_snapshot,
    prefilter_dropdown_options,
    serialize_pruned_snapshot,
)

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ats"
_URL = "https://boards.greenhouse.io/acme/jobs/1"


def _fixture(name: str) -> str:
    return (_FIXTURES / name).read_text(encoding="utf-8")


@pytest.mark.unit
def test_greenhouse_fixture_extracts_labels_controls_and_resume_upload() -> None:
    snapshot = extract_dom_snapshot(
        _fixture("greenhouse_standard.html"),
        url=_URL,
        tier_used=BrowserTier.TIER_1_LIGHTPANDA,
    )
    fields = {field.field_id: field for field in snapshot.fields}

    first = fields["#first_name"]
    assert first.label == "First Name"
    assert first.control_type is ControlType.TEXT
    assert first.required is True
    assert fields["#last_name"].label == "Last Name"
    assert fields["#email"].control_type is ControlType.EMAIL
    assert fields["#phone"].control_type is ControlType.TEL
    assert fields["#linkedin"].label == "LinkedIn Profile"

    major = fields["#major"]
    assert major.control_type is ControlType.SELECT
    assert len(major.options) == 65
    assert "Artificial Intelligence and Data Science" in major.options

    resume = fields["#resume"]
    assert resume.control_type is ControlType.FILE
    assert resume.is_resume_upload is True

    sponsorship = [field for field in snapshot.fields if field.control_type is ControlType.RADIO]
    assert {field.label for field in sponsorship} == {"Yes", "No"}

    essay = fields["#why_join"]
    assert essay.control_type is ControlType.TEXTAREA
    assert essay.maxlength == 500

    submit = fields["#submit_application"]
    assert submit.control_type is ControlType.SUBMIT
    assert submit.is_submit_button is True

    assert "#token" not in fields
    assert "#middle_name" not in fields
    assert "#aria_hidden_input" not in fields
    assert "#display_none_input" not in fields
    assert "#visibility_hidden_input" not in fields


@pytest.mark.unit
def test_ashby_fixture_extracts_react_combobox_and_hides_conditional_fields() -> None:
    snapshot = extract_dom_snapshot(
        _fixture("ashby_combobox.html"),
        url="https://jobs.ashbyhq.com/acme/1",
        tier_used=BrowserTier.TIER_2_PATCHRIGHT,
    )
    fields = {field.field_id: field for field in snapshot.fields}

    combobox = fields["#university-combobox"]
    assert combobox.control_type is ControlType.COMBOBOX
    assert combobox.label == "University"
    assert "#visa-details-text" not in fields
    assert "#additional-question" not in fields
    assert snapshot.has_captcha is False


@pytest.mark.unit
def test_react_select_combobox_reports_the_rendered_selection() -> None:
    html = """
    <form>
      <label id="country-label" for="country">Country *</label>
      <div class="select__control">
        <div class="select__value-container select__value-container--has-value">
          <div class="select__single-value"><div class="iti__flag"></div><span>+91</span></div>
          <div class="select__input-container" data-value="">
            <input id="country" role="combobox" aria-labelledby="country-label"
                   aria-required="true" class="select__input" value="">
          </div>
        </div>
      </div>
      <div id="country-listbox" role="listbox">
        <div role="option">British Indian Ocean Territory +246</div>
        <div role="option">India +91</div>
      </div>
    </form>
    """

    snapshot = extract_dom_snapshot(
        html,
        url="https://job-boards.greenhouse.io/embed/job_app?for=acme&token=1",
        tier_used=BrowserTier.TIER_2_PATCHRIGHT,
    )
    fields = {field.field_id: field for field in snapshot.fields}

    country = fields["#country"]
    assert country.control_type is ControlType.COMBOBOX
    assert country.required is True
    assert country.current_value == "+91"
    assert "India +91" in country.options


@pytest.mark.unit
def test_workday_fixture_detects_captcha_otp_and_step_indicator() -> None:
    snapshot = extract_dom_snapshot(
        _fixture("workday_captcha_otp.html"),
        url="https://acme.wd1.myworkdayjobs.com/en-US/External/job/1",
        tier_used=BrowserTier.TIER_2_PATCHRIGHT,
    )

    assert snapshot.has_captcha is True
    assert snapshot.has_otp_prompt is True
    assert snapshot.step_indicator is not None
    assert "2" in snapshot.step_indicator
    fields = {field.field_id: field for field in snapshot.fields}
    assert fields["#verificationCode"].control_type is ControlType.TEXT


@pytest.mark.unit
def test_captcha_gate_defers_to_runtime_interaction_probe() -> None:
    html = """
    <form>
      <div class="g-recaptcha" data-sitekey="offline-test-site-key"></div>
      <input id="email" name="email" type="email" required>
    </form>
    """
    static = extract_dom_snapshot(
        html,
        url="https://example.com/apply",
        tier_used=BrowserTier.TIER_2_PATCHRIGHT,
    )
    passive = extract_dom_snapshot(
        html,
        url="https://example.com/apply",
        tier_used=BrowserTier.TIER_2_PATCHRIGHT,
        interactive_captcha=False,
    )
    active = extract_dom_snapshot(
        html,
        url="https://example.com/apply",
        tier_used=BrowserTier.TIER_2_PATCHRIGHT,
        interactive_captcha=True,
    )

    assert static.has_captcha is True
    assert passive.has_captcha is False
    assert active.has_captcha is True
    assert passive.dom_state_hash != active.dom_state_hash


@pytest.mark.unit
def test_runtime_probe_can_flag_a_captcha_the_markup_hides() -> None:
    snapshot = extract_dom_snapshot(
        "<form><input id='email' name='email' type='email'></form>",
        url="https://example.com/apply",
        tier_used=BrowserTier.TIER_2_PATCHRIGHT,
        interactive_captcha=True,
    )

    assert snapshot.has_captcha is True


@pytest.mark.unit
def test_extract_ignores_hidden_disabled_and_aria_hidden_controls() -> None:
    html = """
    <form>
      <input id="visible" name="visible">
      <input id="hidden_type" name="hidden_type" type="hidden">
      <input id="disabled_input" name="disabled_input" disabled>
      <div hidden><input id="hidden_attr" name="hidden_attr"></div>
      <div aria-hidden="true"><input id="aria_hidden" name="aria_hidden"></div>
      <div style="display: none"><input id="display_none" name="display_none"></div>
      <div style="visibility:hidden"><input id="visibility_hidden" name="visibility_hidden"></div>
    </form>
    """

    snapshot = extract_dom_snapshot(
        html,
        url="https://example.com/apply",
        tier_used=BrowserTier.TIER_1_LIGHTPANDA,
    )

    assert {field.field_id for field in snapshot.fields} == {"#visible"}


@pytest.mark.unit
def test_label_resolution_follows_documented_priority_order() -> None:
    html = """
    <form>
      <label for="a">For Label</label><input id="a">
      <label>Wrapped Label<input id="b"></label>
      <span id="c-label">Labelled By</span><input id="c" aria-labelledby="c-label">
      <input id="d" aria-label="Aria Label">
      <input id="e" placeholder="Placeholder Label">
      <input id="f" name="fallback_name">
    </form>
    """

    snapshot = extract_dom_snapshot(
        html,
        url="https://example.com/apply",
        tier_used=BrowserTier.TIER_1_LIGHTPANDA,
    )
    fields = {field.field_id: field for field in snapshot.fields}

    assert fields["#a"].label == "For Label"
    assert fields["#b"].label == "Wrapped Label"
    assert fields["#c"].label == "Labelled By"
    assert fields["#d"].label == "Aria Label"
    assert fields["#e"].label == "Placeholder Label"
    assert fields["#f"].label == "fallback name"


@pytest.mark.unit
def test_dom_state_hash_is_stable_and_tracks_url_and_values() -> None:
    first_html = '<form><input id="x" name="x" value="1"></form>'
    reordered_html = "<form>\n  <input name='x' value='1' id='x'>\n</form>"
    changed_html = '<form><input id="x" name="x" value="2"></form>'

    first = extract_dom_snapshot(
        first_html,
        url="https://example.com/apply",
        tier_used=BrowserTier.TIER_1_LIGHTPANDA,
    )
    reordered = extract_dom_snapshot(
        reordered_html,
        url="https://example.com/apply",
        tier_used=BrowserTier.TIER_1_LIGHTPANDA,
    )
    changed = extract_dom_snapshot(
        changed_html,
        url="https://example.com/apply",
        tier_used=BrowserTier.TIER_1_LIGHTPANDA,
    )
    other_url = extract_dom_snapshot(
        first_html,
        url="https://example.com/apply?step=2",
        tier_used=BrowserTier.TIER_1_LIGHTPANDA,
    )

    assert len(first.dom_state_hash) == 64
    assert int(first.dom_state_hash, 16) >= 0
    assert first.dom_state_hash == reordered.dom_state_hash
    assert first.dom_state_hash != changed.dom_state_hash
    assert first.dom_state_hash != other_url.dom_state_hash


@pytest.mark.unit
def test_prefilter_returns_all_short_lists_and_ranks_large_lists() -> None:
    short = ["Alpha", "Beta", "Gamma"]
    assert prefilter_dropdown_options(short, ["Beta"], top_k=1) == short

    options = [f"Program {index}" for index in range(80)]
    options[37] = "Artificial Intelligence and Data Science"
    options[60] = "Computer Science and Engineering"

    filtered = prefilter_dropdown_options(
        options,
        ["Artificial Intelligence and Data Science", "Computer Science"],
        top_k=15,
    )

    assert len(filtered) == 15
    assert "Artificial Intelligence and Data Science" in filtered
    assert "Computer Science and Engineering" in filtered
    assert filtered == prefilter_dropdown_options(
        options,
        ["Artificial Intelligence and Data Science", "Computer Science"],
        top_k=15,
    )


@pytest.mark.unit
def test_serialize_snapshot_stays_under_four_kilobytes() -> None:
    snapshot = extract_dom_snapshot(
        _fixture("greenhouse_standard.html"),
        url=_URL,
        tier_used=BrowserTier.TIER_1_LIGHTPANDA,
    )

    serialized = serialize_pruned_snapshot(
        snapshot,
        candidate_hints={"#major": ["Artificial Intelligence and Data Science"]},
    )

    assert len(serialized.encode("utf-8")) < 3800
    payload = json.loads(serialized)
    assert payload["url"] == snapshot.url
    assert "#major" in serialized


@pytest.mark.unit
def test_serialize_snapshot_reduces_oversized_payloads() -> None:
    fields = [
        PrunedField(
            field_id=f"#field_{index}",
            tag="input",
            control_type=ControlType.TEXT,
            label="Long label " * 40,
            options=["Option " * 20 for _ in range(40)],
        )
        for index in range(120)
    ]
    snapshot = DomSnapshot(
        url="https://example.com/apply",
        page_title="Huge form",
        tier_used=BrowserTier.TIER_1_LIGHTPANDA,
        fields=fields,
        dom_state_hash="a" * 64,
    )

    serialized = serialize_pruned_snapshot(snapshot)

    assert len(serialized.encode("utf-8")) < 3800
    assert json.loads(serialized)["url"] == snapshot.url


@pytest.mark.unit
def test_compress_png_to_webp_downscales_and_returns_webp_bytes() -> None:
    source = Image.new("RGB", (2000, 1200), (30, 120, 220))
    buffer = BytesIO()
    source.save(buffer, format="PNG")

    webp = compress_png_to_webp(buffer.getvalue(), quality=80, max_width=1280)

    assert webp[:4] == b"RIFF"
    assert webp[8:12] == b"WEBP"
    assert len(webp) < 80 * 1024
    with Image.open(BytesIO(webp)) as result:
        assert result.format == "WEBP"
        assert result.width == 1280
        assert result.height == 768
