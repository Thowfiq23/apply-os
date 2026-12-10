"""Offline tests for the browser ladder router and deterministic replay session."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from apply_os.browser.adapters import (
    BrowserLadderRouter,
    FixtureBrowserSession,
    LightpandaClient,
    _PlaywrightSession,
)
from apply_os.browser.models import (
    BrowserActionError,
    BrowserEscalationError,
    BrowserTier,
    ControlType,
    DomSnapshot,
    EscalationReason,
)
from apply_os.domain.models import ApplyErrorCode, AtsProvider

if TYPE_CHECKING:
    from apply_os.browser.adapters import BrowserSession

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ats"
_GREENHOUSE_URL = "https://boards.greenhouse.io/acme/jobs/1"
_ASHBY_URL = "https://jobs.ashbyhq.com/acme/1"


def _fixture(name: str) -> str:
    return (_FIXTURES / name).read_text(encoding="utf-8")


def _snapshot(url: str, tier: BrowserTier) -> DomSnapshot:
    return DomSnapshot(
        url=url,
        page_title="Recording session",
        tier_used=tier,
        fields=[],
        dom_state_hash=hashlib.sha256(url.encode("utf-8")).hexdigest(),
    )


class _RecordingSession:
    """Minimal protocol-compatible session that records navigation and closure."""

    def __init__(
        self,
        tier: BrowserTier,
        *,
        fail_on_goto: BrowserEscalationError | None = None,
    ) -> None:
        self.tier = tier
        self.fail_on_goto = fail_on_goto
        self.urls: list[str] = []
        self.closed = False

    async def goto(self, url: str) -> DomSnapshot:
        if self.fail_on_goto is not None:
            raise self.fail_on_goto
        self.urls.append(url)
        return _snapshot(url, self.tier)

    async def snapshot(self) -> DomSnapshot:
        return _snapshot(self.urls[-1] if self.urls else "about:blank", self.tier)

    async def fill_text(self, field_id: str, value: str) -> None:
        del field_id, value

    async def select_option(self, field_id: str, option_text: str) -> None:
        del field_id, option_text

    async def fill_combobox(self, field_id: str, query: str, option_text: str) -> None:
        del field_id, query, option_text

    async def set_checked(self, field_id: str, checked: bool) -> None:
        del field_id, checked

    async def upload_file(self, field_id: str, file_path: str) -> None:
        del field_id, file_path

    async def click_and_settle(
        self,
        field_id: str,
        settle_ms: int = 400,
    ) -> DomSnapshot:
        del field_id, settle_ms
        return await self.snapshot()

    async def capture_webp_screenshot(self) -> bytes:
        return b"RIFF\x00\x00\x00\x00WEBP"

    async def close(self) -> None:
        self.closed = True


@pytest.mark.unit
@pytest.mark.parametrize(
    "provider",
    [
        AtsProvider.WORKDAY,
        AtsProvider.ICIMS,
        AtsProvider.SUCCESSFACTORS,
        AtsProvider.SMARTRECRUITERS,
        AtsProvider.ORACLE_HCM,
        AtsProvider.LINKEDIN,
    ],
)
async def test_enterprise_providers_route_directly_to_tier_two(provider: AtsProvider) -> None:
    tier1 = _RecordingSession(BrowserTier.TIER_1_LIGHTPANDA)
    tier2 = _RecordingSession(BrowserTier.TIER_2_PATCHRIGHT)
    tier1_factory_calls: list[int] = []

    def tier1_factory() -> BrowserSession:
        tier1_factory_calls.append(1)
        return tier1

    router = BrowserLadderRouter(
        tier1_factory=tier1_factory,
        tier2_factory=lambda: tier2,
    )

    session = await router.open(provider, _GREENHOUSE_URL)

    assert session is tier2
    assert tier2.urls == [_GREENHOUSE_URL]
    assert tier1.urls == []
    assert tier1_factory_calls == []


@pytest.mark.unit
async def test_standard_provider_uses_tier_one_when_it_stays_healthy() -> None:
    tier1 = _RecordingSession(BrowserTier.TIER_1_LIGHTPANDA)
    tier2 = _RecordingSession(BrowserTier.TIER_2_PATCHRIGHT)
    router = BrowserLadderRouter(
        tier1_factory=lambda: tier1,
        tier2_factory=lambda: tier2,
    )

    session = await router.open(AtsProvider.GREENHOUSE, _GREENHOUSE_URL)

    assert session is tier1
    assert tier1.urls == [_GREENHOUSE_URL]
    assert tier2.urls == []
    assert tier1.closed is False


@pytest.mark.unit
@pytest.mark.parametrize(
    "reason",
    [
        EscalationReason.IFRAME_BLOCKED,
        EscalationReason.SHADOW_DOM_UNSUPPORTED,
        EscalationReason.ANTI_BOT_CHALLENGE,
        EscalationReason.TIER1_UNAVAILABLE,
    ],
)
async def test_tier_one_escalation_closes_and_reopens_in_tier_two(
    reason: EscalationReason,
) -> None:
    escalation = BrowserEscalationError(reason, "tier-1 cannot render this page")
    tier1 = _RecordingSession(BrowserTier.TIER_1_LIGHTPANDA, fail_on_goto=escalation)
    tier2 = _RecordingSession(BrowserTier.TIER_2_PATCHRIGHT)
    router = BrowserLadderRouter(
        tier1_factory=lambda: tier1,
        tier2_factory=lambda: tier2,
    )

    session = await router.open(AtsProvider.LEVER, "https://jobs.lever.co/acme/1")

    assert session is tier2
    assert tier1.closed is True
    assert tier1.urls == []
    assert tier2.urls == ["https://jobs.lever.co/acme/1"]


class _LiveFormPage:
    """Fake page whose live properties are invisible to serialized HTML."""

    url = "https://example.test/apply"

    def __init__(self) -> None:
        self.events: list[str] = []
        self._html = (
            "<html><head><title>Apply</title></head><body><form>"
            '<label for="phone">Phone</label>'
            '<input id="phone" name="phone" type="tel" value="">'
            '<label for="secret">Password</label>'
            '<input id="secret" name="secret" type="password">'
            "</form></body></html>"
        )

    async def evaluate(self, script: str) -> bool:
        self.events.append("sync")
        assert "password" in script
        self._html = self._html.replace(
            'id="phone" name="phone" type="tel" value=""',
            'id="phone" name="phone" type="tel" value="+91 90000 00000"',
        )
        return True

    async def content(self) -> str:
        self.events.append("content")
        return self._html


class _SnapshotSession(_PlaywrightSession):
    _tier = BrowserTier.TIER_2_PATCHRIGHT

    def __init__(self, page: _LiveFormPage) -> None:
        super().__init__()
        self._page = page

    async def _ensure_page(self) -> _LiveFormPage:
        return self._page


@pytest.mark.unit
async def test_snapshot_syncs_live_form_values_before_serializing() -> None:
    page = _LiveFormPage()
    session = _SnapshotSession(page)

    snapshot = await session.snapshot()
    fields = {field.field_id: field for field in snapshot.fields}

    assert page.events == ["sync", "content"]
    assert fields["#phone"].current_value == "+91 90000 00000"
    assert fields["#secret"].current_value is None


@pytest.mark.unit
async def test_lightpanda_connection_failure_escalates_to_patchright(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FailingStarter:
        async def start(self) -> None:
            raise OSError("cdp endpoint is not listening")

    monkeypatch.setattr(
        "apply_os.browser.adapters.async_playwright",
        lambda: _FailingStarter(),
    )
    client = LightpandaClient("ws://127.0.0.1:9222")

    with pytest.raises(BrowserEscalationError) as excinfo:
        await client.goto(_GREENHOUSE_URL)

    assert excinfo.value.reason is EscalationReason.TIER1_UNAVAILABLE


@pytest.mark.unit
async def test_fixture_session_fills_greenhouse_form_offline() -> None:
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    initial = await session.goto(_GREENHOUSE_URL)
    initial_fields = {field.field_id: field for field in initial.fields}
    assert len(initial_fields["#major"].options) == 65

    await session.fill_text("#first_name", "Ada")
    await session.fill_text("#last_name", "Lovelace")
    await session.fill_text("#email", "ada@example.com")
    await session.fill_text("#phone", "+91 90000 00000")
    await session.fill_text("#linkedin", "https://www.linkedin.com/in/ada")
    await session.select_option("#major", "Artificial Intelligence and Data Science")
    await session.set_checked("#sponsorship_no", True)
    await session.fill_text("#why_join", "I build deterministic, auditable agents.")
    await session.upload_file("#resume", "C:/tmp/ada_resume.pdf")

    snapshot = await session.snapshot()
    fields = {field.field_id: field for field in snapshot.fields}

    assert fields["#first_name"].current_value == "Ada"
    assert fields["#last_name"].current_value == "Lovelace"
    assert fields["#email"].current_value == "ada@example.com"
    assert fields["#phone"].current_value == "+91 90000 00000"
    assert fields["#linkedin"].current_value == "https://www.linkedin.com/in/ada"
    assert fields["#major"].current_value == "Artificial Intelligence and Data Science"
    assert fields["#why_join"].current_value == "I build deterministic, auditable agents."
    assert fields["#resume"].current_value == "ada_resume.pdf"
    assert snapshot.dom_state_hash != initial.dom_state_hash

    webp = await session.capture_webp_screenshot()
    assert webp[:4] == b"RIFF"
    assert webp[8:12] == b"WEBP"

    await session.close()
    assert session.closed is True


@pytest.mark.unit
async def test_fixture_session_react_combobox_updates_state_and_hash() -> None:
    session = FixtureBrowserSession(_fixture("ashby_combobox.html"))
    before = await session.goto(_ASHBY_URL)
    before_fields = {field.field_id: field for field in before.fields}
    assert before_fields["#university-combobox"].control_type is ControlType.COMBOBOX

    await session.fill_combobox(
        "#university-combobox",
        "Mass",
        "Massachusetts Institute of Technology",
    )
    after = await session.snapshot()
    after_fields = {field.field_id: field for field in after.fields}

    assert after_fields["#university-combobox"].current_value == (
        "Massachusetts Institute of Technology"
    )
    assert after.dom_state_hash != before.dom_state_hash


@pytest.mark.unit
async def test_fixture_session_click_and_settle_reveals_conditional_fields() -> None:
    session = FixtureBrowserSession(_fixture("ashby_combobox.html"))
    initial = await session.goto(_ASHBY_URL)
    initial_fields = {field.field_id for field in initial.fields}
    assert "#visa-details-text" not in initial_fields
    assert "#additional-question" not in initial_fields

    revealed = await session.click_and_settle("#visa-yes")
    revealed_fields = {field.field_id: field for field in revealed.fields}

    assert "#visa-details-text" in revealed_fields
    assert revealed_fields["#visa-details-text"].control_type is ControlType.TEXT
    assert "#additional-question" not in revealed_fields


@pytest.mark.unit
async def test_fixture_session_raises_typed_error_for_missing_field() -> None:
    session = FixtureBrowserSession(_fixture("greenhouse_standard.html"))
    await session.goto(_GREENHOUSE_URL)

    with pytest.raises(BrowserActionError) as exc_info:
        await session.fill_text("#does-not-exist", "value")

    assert exc_info.value.error_code is ApplyErrorCode.ATS_SELECTOR_DRIFT
