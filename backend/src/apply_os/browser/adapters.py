"""Tier-1/Tier-2 browser adapters, ladder routing, and offline replay session."""

from __future__ import annotations

import asyncio
import re
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import structlog
from bs4 import BeautifulSoup, Tag
from patchright.async_api import async_playwright
from PIL import Image, ImageDraw

from apply_os.browser.form_actions import choose_combobox_option
from apply_os.browser.models import (
    BrowserActionError,
    BrowserEscalationError,
    BrowserTier,
    DomSnapshot,
    EscalationReason,
)
from apply_os.browser.pruner import compress_png_to_webp, extract_dom_snapshot
from apply_os.config import get_settings
from apply_os.domain.models import ApplyErrorCode, AtsProvider

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    "BrowserLadderRouter",
    "BrowserSession",
    "FixtureBrowserSession",
    "LightpandaClient",
    "PatchrightClient",
]

logger = structlog.get_logger(__name__)


def _combobox_display_matches(displayed: str, chosen_option: str) -> bool:
    """Accept widget values that render a subset of the chosen option label.

    React Select phone/country widgets show only the dial code (``+91``) after
    selecting ``India +91``, so whole-string equality is not a valid check.
    """
    normalized_display = _WHITESPACE_RE.sub(" ", displayed).strip().casefold()
    normalized_option = _WHITESPACE_RE.sub(" ", chosen_option).strip().casefold()
    if not normalized_display or not normalized_option:
        return False
    if normalized_display == normalized_option:
        return True
    if normalized_display in normalized_option or normalized_option in normalized_display:
        return True
    return bool(set(normalized_display.split()) & set(normalized_option.split()))


_ENTERPRISE_PROVIDERS = frozenset(
    {
        AtsProvider.WORKDAY,
        AtsProvider.ICIMS,
        AtsProvider.SUCCESSFACTORS,
        AtsProvider.SMARTRECRUITERS,
        AtsProvider.ORACLE_HCM,
        AtsProvider.LINKEDIN,
    }
)
_SHADOW_MARKERS = ("shadowroot", "shadow-root", "attachshadow")
_WHITESPACE_RE = re.compile(r"\s+")

# A CAPTCHA only blocks the run when an interactive widget is actually rendered.
# Greenhouse/Lever pages ship passive reCAPTCHA/hCaptcha scripts, zero-height
# placeholders, and the reCAPTCHA privacy badge; none of those gate submission.
_INTERACTIVE_CAPTCHA_PROBE = r"""
() => {
  const selectors = [
    '.g-recaptcha',
    '.h-captcha',
    '#h-captcha',
    '.cf-turnstile',
    '[data-sitekey]',
    'iframe[src*="recaptcha"]',
    'iframe[src*="hcaptcha"]',
    'iframe[src*="funcaptcha"]',
    'iframe[src*="challenges.cloudflare.com"]',
    'iframe[title*="captcha" i]',
    'input[name*="captcha" i]',
    'input[id*="captcha" i]',
    'img[src*="captcha" i]',
  ];
  const passive =
    '.grecaptcha-badge, .grecaptcha-logo, [class*="captcha-badge"], [class*="captcha-logo"]';
  const isInteractive = (element) => {
    if (!(element instanceof Element)) return false;
    if (element.closest(passive)) return false;
    const style = window.getComputedStyle(element);
    if (style.display === 'none' || style.visibility !== 'visible') return false;
    if (Number.parseFloat(style.opacity || '1') === 0) return false;
    if (!element.getClientRects().length) return false;
    const rect = element.getBoundingClientRect();
    return rect.width >= 120 && rect.height >= 40;
  };
  for (const selector of selectors) {
    for (const element of document.querySelectorAll(selector)) {
      if (isInteractive(element)) return true;
    }
  }
  return false;
}
"""

# React Select keeps the selected label in a sibling ``single-value`` node and
# leaves the real ``input`` empty, so verify against the rendered widget value.
_COMBOBOX_DISPLAY_PROBE = r"""
(element) => {
  const own = (element.value || '').trim();
  if (own) return own;
  if (
    !(element instanceof HTMLInputElement) &&
    !(element instanceof HTMLTextAreaElement)
  ) {
    const ownText = (element.innerText || '').trim();
    if (ownText && !element.querySelector('[role="listbox"]')) return ownText;
  }
  let node = element;
  for (let depth = 0; depth < 5 && node; depth += 1) {
    const selected = node.querySelector
      ? node.querySelector('[class*="single-value"]')
      : null;
    if (selected) {
      const text = (selected.innerText || selected.textContent || '').trim();
      if (text) return text;
    }
    node = node.parentElement;
  }
  return '';
}
"""

# React-controlled inputs and intl-tel-input keep live state in DOM properties,
# which ``page.content()`` cannot see. Mirror it into attributes for snapshotting.
# Password, file, and hidden inputs are excluded so secrets never enter markup.
_SYNC_FORM_VALUES_PROBE = r"""
() => {
  const skip = new Set(['file', 'hidden', 'password']);
  for (const element of document.querySelectorAll('input')) {
    const type = (element.getAttribute('type') || 'text').toLowerCase();
    if (skip.has(type)) continue;
    if (type === 'checkbox' || type === 'radio') {
      if (element.checked) element.setAttribute('checked', '');
      else element.removeAttribute('checked');
      continue;
    }
    element.setAttribute('value', element.value);
  }
  for (const element of document.querySelectorAll('textarea')) {
    element.textContent = element.value;
  }
  for (const element of document.querySelectorAll('select')) {
    for (const option of element.options) {
      if (option.selected) option.setAttribute('selected', '');
      else option.removeAttribute('selected');
    }
  }
  return true;
}
"""


class BrowserSession(Protocol):
    """Browser operations used by the future Agent phase."""

    async def goto(self, url: str) -> DomSnapshot: ...

    async def snapshot(self) -> DomSnapshot: ...

    async def fill_text(self, field_id: str, value: str) -> None: ...

    async def select_option(self, field_id: str, option_text: str) -> None: ...

    async def fill_combobox(self, field_id: str, query: str, option_text: str) -> None: ...

    async def set_checked(self, field_id: str, checked: bool) -> None: ...

    async def upload_file(self, field_id: str, file_path: str) -> None: ...

    async def click_and_settle(
        self,
        field_id: str,
        settle_ms: int = 400,
    ) -> DomSnapshot: ...

    async def capture_webp_screenshot(self) -> bytes: ...

    async def close(self) -> None: ...


class _PlaywrightSession:
    """Shared Playwright action protocol for both browser tiers."""

    _tier: BrowserTier

    def __init__(self) -> None:
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._closed = False
        self._last_url = "about:blank"

    async def _ensure_page(self) -> Any:
        raise NotImplementedError

    def _escalate_if_needed(self, snapshot: DomSnapshot, html: str) -> None:
        del snapshot, html

    async def _page_or_raise(self) -> Any:
        if self._closed:
            raise BrowserActionError(
                ApplyErrorCode.NETWORK_TIMEOUT,
                "browser session is already closed",
            )
        return await self._ensure_page()

    async def goto(self, url: str) -> DomSnapshot:
        page = await self._page_or_raise()
        await page.goto(url, wait_until="domcontentloaded")
        await page.wait_for_timeout(300)
        self._last_url = url
        return await self.snapshot()

    async def snapshot(self) -> DomSnapshot:
        page = await self._page_or_raise()
        await page.evaluate(_SYNC_FORM_VALUES_PROBE)
        html = await page.content()
        current_url = page.url if isinstance(page.url, str) else self._last_url
        interactive_captcha = await self._interactive_captcha(page)
        snapshot = extract_dom_snapshot(
            html,
            url=current_url,
            tier_used=self._tier,
            interactive_captcha=interactive_captcha,
        )
        self._escalate_if_needed(snapshot, html)
        return snapshot

    async def _interactive_captcha(self, page: Any) -> bool | None:
        """Return ``None`` so tiers keep the static marker heuristic."""
        return None

    def _locator(self, field_id: str) -> Any:
        return self._page.locator(field_id).first

    async def fill_text(self, field_id: str, value: str) -> None:
        await self._page_or_raise()
        locator = self._locator(field_id)
        await locator.fill(value, timeout=10_000)
        actual = await locator.input_value()
        if actual != value:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"field {field_id} retained value {actual!r}",
            )

    async def select_option(self, field_id: str, option_text: str) -> None:
        await self._page_or_raise()
        await self._locator(field_id).select_option(label=option_text, timeout=10_000)

    async def fill_combobox(self, field_id: str, query: str, option_text: str) -> None:
        await self._page_or_raise()
        combobox = self._locator(field_id)
        await combobox.click()
        await combobox.fill(query)
        options = self._page.locator('[role="option"]:visible')
        try:
            await options.first.wait_for(state="visible", timeout=10_000)
        except Exception as exc:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"combobox {field_id} exposed no selectable options",
            ) from exc
        option_texts = [text for text in await options.all_inner_texts() if text.strip()]
        index = choose_combobox_option(option_texts, option_text)
        if index is None:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"combobox option {option_text!r} not found for {field_id}",
            )
        chosen = option_texts[index]
        await options.nth(index).click()
        await self._page.wait_for_timeout(200)
        displayed = await combobox.evaluate(_COMBOBOX_DISPLAY_PROBE)
        if not _combobox_display_matches(str(displayed), chosen):
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"combobox {field_id} displayed {displayed!r} after selecting {chosen!r}",
            )

    async def set_checked(self, field_id: str, checked: bool) -> None:
        await self._page_or_raise()
        locator = self._locator(field_id)
        if checked:
            await locator.check(timeout=10_000)
        else:
            await locator.uncheck(timeout=10_000)

    async def upload_file(self, field_id: str, file_path: str) -> None:
        await self._page_or_raise()
        locator = self._locator(field_id)
        # File inputs are usually visually hidden behind an "Attach" button, so
        # Locator actionability can time out even though the input is usable.
        handle = await locator.element_handle()
        if handle is None:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"file input {field_id} is not attached",
            )
        await handle.set_input_files(file_path)

    async def click_and_settle(
        self,
        field_id: str,
        settle_ms: int = 400,
    ) -> DomSnapshot:
        await self._page_or_raise()
        await self._locator(field_id).click(timeout=10_000)
        await self._page.wait_for_timeout(settle_ms)
        return await self.snapshot()

    async def capture_webp_screenshot(self) -> bytes:
        await self._page_or_raise()
        png_bytes: bytes = await self._page.screenshot(type="png", full_page=False)
        return compress_png_to_webp(png_bytes)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._browser is not None:
            await self._browser.close()
        if self._playwright is not None:
            await self._playwright.stop()
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None


class LightpandaClient(_PlaywrightSession):
    """Tier-1 CDP client for the low-memory Lightpanda browser."""

    def __init__(self, cdp_url: str) -> None:
        super().__init__()
        self._cdp_url = cdp_url
        self._tier = BrowserTier.TIER_1_LIGHTPANDA

    async def _ensure_page(self) -> Any:
        if self._page is not None:
            return self._page

        try:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.connect_over_cdp(self._cdp_url)
        except Exception as exc:
            if self._playwright is not None:
                await self._playwright.stop()
            self._playwright = None
            self._browser = None
            raise BrowserEscalationError(
                EscalationReason.TIER1_UNAVAILABLE,
                f"Lightpanda CDP endpoint unreachable ({type(exc).__name__})",
            ) from exc
        contexts = self._browser.contexts
        if contexts:
            self._context = contexts[0]
        else:
            self._context = await self._browser.new_context()
        pages = self._context.pages
        self._page = pages[0] if pages else await self._context.new_page()
        return self._page

    def _escalate_if_needed(self, snapshot: DomSnapshot, html: str) -> None:
        if snapshot.has_captcha:
            raise BrowserEscalationError(
                EscalationReason.ANTI_BOT_CHALLENGE,
                "CAPTCHA or anti-bot widget detected",
            )
        lowered = html.casefold()
        if "<iframe" in lowered:
            raise BrowserEscalationError(
                EscalationReason.IFRAME_BLOCKED,
                "form content is hosted inside an iframe",
            )
        if any(marker in lowered for marker in _SHADOW_MARKERS):
            raise BrowserEscalationError(
                EscalationReason.SHADOW_DOM_UNSUPPORTED,
                "shadow DOM content detected",
            )


class PatchrightClient(_PlaywrightSession):
    """Tier-2 stealth client using Patchright with a persistent local profile."""

    def __init__(
        self,
        *,
        profile_dir: Path | None = None,
        headless: bool | None = None,
    ) -> None:
        super().__init__()
        self._profile_dir = profile_dir
        self._headless = headless
        self._tier = BrowserTier.TIER_2_PATCHRIGHT

    async def _ensure_page(self) -> Any:
        if self._page is not None:
            return self._page

        settings = get_settings()
        profile_dir = self._profile_dir or settings.patchright_profile_dir
        headless = self._headless if self._headless is not None else settings.patchright_headless
        await asyncio.to_thread(Path(profile_dir).mkdir, parents=True, exist_ok=True)
        self._playwright = await async_playwright().start()
        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=headless,
            viewport={"width": 1440, "height": 900},
            locale="en-US",
        )
        self._browser = self._context
        pages = self._context.pages
        self._page = pages[0] if pages else await self._context.new_page()
        return self._page

    async def _interactive_captcha(self, page: Any) -> bool | None:
        try:
            result = await page.evaluate(_INTERACTIVE_CAPTCHA_PROBE)
        except Exception as exc:
            logger.warning(
                "captcha_probe_failed",
                error_type=type(exc).__name__,
                detail=str(exc)[:200],
            )
            return None
        return result is True


def _default_tier1_factory() -> BrowserSession:
    return LightpandaClient(get_settings().lightpanda_cdp_url)


def _default_tier2_factory() -> BrowserSession:
    settings = get_settings()
    return PatchrightClient(
        profile_dir=settings.patchright_profile_dir,
        headless=settings.patchright_headless,
    )


class BrowserLadderRouter:
    """Route each ATS to its minimum viable tier and escalate deterministically."""

    def __init__(
        self,
        *,
        tier1_factory: Callable[[], BrowserSession] | None = None,
        tier2_factory: Callable[[], BrowserSession] | None = None,
    ) -> None:
        self._tier1_factory = tier1_factory if tier1_factory is not None else _default_tier1_factory
        self._tier2_factory = tier2_factory if tier2_factory is not None else _default_tier2_factory

    async def open(self, ats_provider: AtsProvider, url: str) -> BrowserSession:
        """Open ``url`` in the correct tier, escalating after a Tier-1 block."""
        if ats_provider in _ENTERPRISE_PROVIDERS:
            tier2 = self._tier2_factory()
            await tier2.goto(url)
            return tier2

        tier1 = self._tier1_factory()
        try:
            await tier1.goto(url)
        except BrowserEscalationError as exc:
            await tier1.close()
            logger.info(
                "browser_tier_escalated",
                ats_provider=ats_provider.value,
                reason=exc.reason.value,
                detail=exc.detail,
            )
            tier2 = self._tier2_factory()
            await tier2.goto(url)
            return tier2
        return tier1


def _normalized(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value.casefold()).strip()


def _clean_tag_text(tag: Tag) -> str:
    return _WHITESPACE_RE.sub(" ", tag.get_text(" ", strip=True)).strip()


class FixtureBrowserSession:
    """Deterministic offline replay of an HTML fixture with mutable form state."""

    def __init__(self, html: str, *, url: str = "about:blank") -> None:
        self._base_html = html
        self._soup = BeautifulSoup(html, "lxml")
        self._url = url
        self._closed = False
        self._uploads: dict[str, str] = {}

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def uploaded_files(self) -> dict[str, str]:
        return dict(self._uploads)

    async def goto(self, url: str) -> DomSnapshot:
        if self._closed:
            raise BrowserActionError(
                ApplyErrorCode.NETWORK_TIMEOUT,
                "fixture session is already closed",
            )
        self._soup = BeautifulSoup(self._base_html, "lxml")
        self._url = url
        self._uploads.clear()
        return await self.snapshot()

    async def snapshot(self) -> DomSnapshot:
        if self._closed:
            raise BrowserActionError(
                ApplyErrorCode.NETWORK_TIMEOUT,
                "fixture session is already closed",
            )
        return extract_dom_snapshot(
            str(self._soup),
            url=self._url,
            tier_used=BrowserTier.TIER_2_PATCHRIGHT,
        )

    def _find(self, field_id: str) -> Tag:
        try:
            node = self._soup.select_one(field_id)
        except Exception as exc:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"invalid fixture selector {field_id!r}",
            ) from exc
        if not isinstance(node, Tag):
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"fixture field not found: {field_id}",
            )
        return node

    async def fill_text(self, field_id: str, value: str) -> None:
        node = self._find(field_id)
        if (node.name or "").lower() == "textarea":
            node.clear()
            node.append(value)
        else:
            node["value"] = value

    async def select_option(self, field_id: str, option_text: str) -> None:
        node = self._find(field_id)
        target_option: Tag | None = None
        for option in node.find_all("option"):
            if _normalized(_clean_tag_text(option)) == _normalized(option_text):
                target_option = option
                break
        if target_option is None:
            raise BrowserActionError(
                ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED,
                f"option {option_text!r} not present in {field_id}",
            )
        for option in node.find_all("option"):
            option.attrs.pop("selected", None)
        target_option["selected"] = "selected"

    def _find_listbox(self, combobox: Tag) -> Tag | None:
        for reference in str(combobox.get("aria-controls", "")).split():
            node = self._soup.find(id=reference)
            if isinstance(node, Tag):
                return node
        node = combobox.find_next(attrs={"role": "listbox"})
        return node if isinstance(node, Tag) else None

    async def fill_combobox(self, field_id: str, query: str, option_text: str) -> None:
        combobox = self._find(field_id)
        listbox = self._find_listbox(combobox)
        if listbox is None:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"no listbox associated with {field_id}",
            )

        options = listbox.select('[role="option"]')
        target: Tag | None = None
        for option in options:
            if _normalized(_clean_tag_text(option)) == _normalized(option_text):
                target = option
                break
        if target is None:
            for option in options:
                if _normalized(option_text) in _normalized(_clean_tag_text(option)):
                    target = option
                    break
        if target is None:
            for option in options:
                if _normalized(query) in _normalized(_clean_tag_text(option)):
                    target = option
                    break
        if target is None:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"combobox option {option_text!r} not found for {field_id}",
            )

        for option in options:
            option.attrs.pop("aria-selected", None)
        target["aria-selected"] = "true"
        combobox["data-value"] = option_text
        combobox["aria-expanded"] = "false"
        combobox.clear()
        combobox.append(option_text)

    def _reveal(self, selector: str) -> None:
        node = self._soup.select_one(selector)
        if not isinstance(node, Tag):
            return
        current: Tag | None = node
        while current is not None and (current.name or "").lower() != "body":
            current.attrs.pop("hidden", None)
            current.attrs.pop("aria-hidden", None)
            style = str(current.get("style", ""))
            if style:
                declarations = [
                    declaration
                    for declaration in style.split(";")
                    if declaration.strip()
                    and "display:none" not in _WHITESPACE_RE.sub("", declaration.lower())
                    and "visibility:hidden" not in _WHITESPACE_RE.sub("", declaration.lower())
                ]
                rebuilt = ";".join(declarations).strip()
                if rebuilt:
                    current["style"] = rebuilt
                else:
                    current.attrs.pop("style", None)
            parent = current.parent
            current = parent if isinstance(parent, Tag) else None

    def _hide(self, selector: str) -> None:
        node = self._soup.select_one(selector)
        if isinstance(node, Tag):
            node["hidden"] = "hidden"

    def _set_step_text(self, text: str) -> None:
        indicator = self._soup.select_one("[data-step-indicator], .step-indicator, .progress")
        if isinstance(indicator, Tag):
            indicator.clear()
            indicator.append(text)

    def _advance_from(self, node: Tag) -> None:
        next_url = str(node.get("data-next-url", "")).strip()
        if next_url:
            self._url = next_url

        next_title = str(node.get("data-next-title", "")).strip()
        if next_title:
            title = self._soup.title
            if isinstance(title, Tag):
                title.clear()
                title.append(next_title)

        next_step = str(node.get("data-next-step", "")).strip()
        if next_step:
            self._set_step_text(next_step)

    def _reveal_from(self, node: Tag) -> None:
        selectors = str(node.get("data-reveal-on-click", ""))
        if selectors:
            for selector in selectors.split(","):
                if selector.strip():
                    self._reveal(selector.strip())
        checked_targets = str(node.get("data-reveal-on-check", ""))
        if checked_targets:
            for selector in checked_targets.split(","):
                if selector.strip():
                    self._reveal(selector.strip())

    def _apply_checked(self, node: Tag, checked: bool) -> None:
        name = (node.name or "").lower()
        if name == "input":
            if checked:
                node["checked"] = "checked"
            else:
                node.attrs.pop("checked", None)
        else:
            node["aria-checked"] = "true" if checked else "false"
        if checked:
            self._reveal_from(node)

    async def set_checked(self, field_id: str, checked: bool) -> None:
        node = self._find(field_id)
        if (
            (node.name or "").lower() == "input"
            and str(node.get("type", "")).lower() == "radio"
            and checked
        ):
            group = str(node.get("name", ""))
            if group:
                for sibling in self._soup.find_all(
                    "input",
                    attrs={"type": "radio", "name": group},
                ):
                    if isinstance(sibling, Tag):
                        sibling.attrs.pop("checked", None)
        self._apply_checked(node, checked)

    async def upload_file(self, field_id: str, file_path: str) -> None:
        node = self._find(field_id)
        if str(node.get("type", "")).lower() != "file":
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"field {field_id} is not a file input",
            )
        filename = Path(file_path).name
        node["data-value"] = filename
        self._uploads[field_id] = file_path

    async def click_and_settle(
        self,
        field_id: str,
        settle_ms: int = 400,
    ) -> DomSnapshot:
        del settle_ms
        node = self._find(field_id)
        if (node.name or "").lower() == "input" and str(node.get("type", "")).lower() in {
            "radio",
            "checkbox",
        }:
            await self.set_checked(field_id, True)
        hides = str(node.get("data-hide-on-click", ""))
        if hides:
            for selector in hides.split(","):
                if selector.strip():
                    self._hide(selector.strip())
        self._advance_from(node)
        self._reveal_from(node)
        return await self.snapshot()

    async def capture_webp_screenshot(self) -> bytes:
        if self._closed:
            raise BrowserActionError(
                ApplyErrorCode.NETWORK_TIMEOUT,
                "fixture session is already closed",
            )
        image = Image.new("RGB", (1280, 720), (247, 249, 252))
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, 1279, 96), fill=(19, 78, 74))
        draw.text((32, 36), "ApplyOS offline ATS fixture", fill=(255, 255, 255))
        draw.rectangle((48, 144, 1232, 672), outline=(148, 163, 184), width=2)
        draw.text((72, 176), self._url[:110], fill=(15, 23, 42))
        png_buffer = BytesIO()
        image.save(png_buffer, format="PNG")
        return compress_png_to_webp(png_buffer.getvalue())

    async def close(self) -> None:
        self._closed = True
