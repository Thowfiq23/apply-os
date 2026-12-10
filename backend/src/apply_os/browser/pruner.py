"""Pure HTML/AXTree pruning and prompt-payload compression.

Nothing in this module opens a browser, database connection, or network socket.
It is intentionally deterministic so ATS fixture replay tests run offline.
"""

from __future__ import annotations

import hashlib
import json
import re
from io import BytesIO
from typing import TYPE_CHECKING

from bs4 import BeautifulSoup, Tag
from PIL import Image

from apply_os.browser.models import BrowserTier, ControlType, DomSnapshot, PrunedField

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "compress_png_to_webp",
    "extract_dom_snapshot",
    "prefilter_dropdown_options",
    "serialize_pruned_snapshot",
]

_WHITESPACE_RE = re.compile(r"\s+")
_SIMPLE_ID_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9+#]+")
_STEP_RE = re.compile(r"\b(?:step|stage)\s+\d+\b", re.IGNORECASE)

_CAPTCHA_TOKENS = (
    "g-recaptcha",
    "h-captcha",
    "hcaptcha",
    "cf-turnstile",
    "turnstile",
    "arkose",
    "funcaptcha",
    "recaptcha",
    "captcha",
)
_OTP_PHRASES = (
    "verification code",
    "one-time password",
    "one time password",
    "enter the code sent",
    "security code",
    "passcode",
)
_OTP_WORD_RE = re.compile(r"\botp\b", re.IGNORECASE)
_SUBMIT_HINTS = ("submit", "apply", "next", "continue", "save", "finish")

_INPUT_TYPE_MAP: dict[str, ControlType] = {
    "text": ControlType.TEXT,
    "email": ControlType.EMAIL,
    "tel": ControlType.TEL,
    "number": ControlType.NUMBER,
    "file": ControlType.FILE,
    "radio": ControlType.RADIO,
    "checkbox": ControlType.CHECKBOX,
    "submit": ControlType.SUBMIT,
    "button": ControlType.BUTTON,
    "search": ControlType.TEXT,
    "url": ControlType.TEXT,
    "password": ControlType.TEXT,
}

_SERIALIZATION_TIERS: tuple[tuple[int | None, int, int], ...] = (
    (None, 15, 160),
    (64, 8, 120),
    (48, 4, 100),
    (32, 2, 80),
    (24, 0, 80),
    (16, 0, 60),
    (12, 0, 40),
    (8, 0, 40),
    (5, 0, 40),
    (3, 0, 40),
    (1, 0, 40),
)


def _attr(tag: Tag, name: str) -> str:
    value = tag.get(name)
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(str(item) for item in value)
    return str(value)


def _clean_text(tag: Tag) -> str:
    return _WHITESPACE_RE.sub(" ", tag.get_text(" ", strip=True)).strip()


def _style_hides(style: str) -> bool:
    compact = _WHITESPACE_RE.sub("", style.lower())
    return "display:none" in compact or "visibility:hidden" in compact


def _is_hidden_or_disabled(tag: Tag) -> bool:
    for node in (tag, *tag.parents):
        if not isinstance(node, Tag):
            continue
        if node.has_attr("hidden"):
            return True
        if _attr(node, "aria-hidden").lower() == "true":
            return True
        if _style_hides(_attr(node, "style")):
            return True
        if node.name == "fieldset" and node.has_attr("disabled"):
            return True
    if tag.has_attr("disabled"):
        return True
    return _attr(tag, "aria-disabled").lower() == "true"


def _has_submit_hint(text: str) -> bool:
    normalized = text.casefold()
    return any(hint in normalized for hint in _SUBMIT_HINTS)


def _is_supported_control(tag: Tag) -> bool:
    name = (tag.name or "").lower()
    role = _attr(tag, "role").lower()

    if name == "input":
        return _attr(tag, "type").lower() != "hidden"
    if name in {"textarea", "select"}:
        return True
    if name == "button":
        return _attr(tag, "type").lower() == "submit" or _has_submit_hint(_clean_text(tag))
    return role in {"combobox", "radio", "checkbox"}


def _control_type(tag: Tag) -> ControlType:
    name = (tag.name or "").lower()
    role = _attr(tag, "role").lower()

    if role == "combobox":
        return ControlType.COMBOBOX
    if role == "radio":
        return ControlType.RADIO
    if role == "checkbox":
        return ControlType.CHECKBOX
    if name == "textarea":
        return ControlType.TEXTAREA
    if name == "select":
        return ControlType.SELECT
    if name == "button":
        return (
            ControlType.SUBMIT
            if _attr(tag, "type").lower() == "submit" or _has_submit_hint(_clean_text(tag))
            else ControlType.BUTTON
        )

    input_type = _attr(tag, "type").lower() or "text"
    return _INPUT_TYPE_MAP.get(input_type, ControlType.TEXT)


def _humanize_name(name: str) -> str:
    spaced = re.sub(r"[_-]+", " ", name)
    return _WHITESPACE_RE.sub(" ", spaced).strip()


def _resolve_label(soup: BeautifulSoup, tag: Tag) -> str:
    tag_id = _attr(tag, "id").strip()
    if tag_id:
        label = soup.find("label", attrs={"for": tag_id})
        if isinstance(label, Tag):
            text = _clean_text(label)
            if text:
                return text

    ancestor = tag.find_parent("label")
    if isinstance(ancestor, Tag):
        text = _clean_text(ancestor)
        if text:
            return text

    labelledby = _attr(tag, "aria-labelledby").strip()
    if labelledby:
        referenced: list[str] = []
        for reference in labelledby.split():
            node = soup.find(id=reference)
            if isinstance(node, Tag):
                text = _clean_text(node)
                if text:
                    referenced.append(text)
        if referenced:
            return " ".join(referenced)

    aria_label = _attr(tag, "aria-label").strip()
    if aria_label:
        return aria_label

    placeholder = _attr(tag, "placeholder").strip()
    if placeholder:
        return placeholder

    name = _attr(tag, "name").strip()
    if name:
        return _humanize_name(name)

    return ""


def _field_id(tag: Tag) -> str:
    tag_id = _attr(tag, "id").strip()
    if tag_id:
        if _SIMPLE_ID_RE.fullmatch(tag_id):
            return f"#{tag_id}"
        return f'[id="{tag_id}"]'

    name = _attr(tag, "name").strip()
    if name:
        return f'[name="{name}"]'

    aria_label = _attr(tag, "aria-label").strip()
    if aria_label:
        return f'[aria-label="{aria_label}"]'

    return _css_path(tag)


def _css_path(tag: Tag) -> str:
    parts: list[str] = []
    current: Tag | None = tag
    while current is not None and (current.name or "") not in {"[document]", "html"}:
        name = current.name or "node"
        parent = current.parent
        if isinstance(parent, Tag):
            siblings = [
                child for child in parent.find_all(name, recursive=False) if isinstance(child, Tag)
            ]
            if current in siblings:
                parts.append(f"{name}:nth-of-type({siblings.index(current) + 1})")
            else:
                parts.append(name)
            current = parent
        else:
            parts.append(name)
            current = None
    return " > ".join(reversed(parts))


def _find_listbox(soup: BeautifulSoup, tag: Tag) -> Tag | None:
    for reference in _attr(tag, "aria-controls").split():
        node = soup.find(id=reference)
        if isinstance(node, Tag):
            return node
    node = tag.find_next(attrs={"role": "listbox"})
    return node if isinstance(node, Tag) else None


def _extract_options(soup: BeautifulSoup, tag: Tag, control_type: ControlType) -> list[str]:
    if control_type is ControlType.SELECT:
        return [_clean_text(option) for option in tag.find_all("option") if _clean_text(option)]
    if control_type is ControlType.COMBOBOX:
        listbox = _find_listbox(soup, tag)
        if listbox is not None:
            return [
                _clean_text(option)
                for option in listbox.select('[role="option"]')
                if _clean_text(option)
            ]
    return []


def _combobox_selected_text(tag: Tag) -> str | None:
    """Read the rendered selection of React Select-style combobox wrappers."""
    for ancestor in tag.parents:
        if not isinstance(ancestor, Tag) or (ancestor.name or "").lower() in {
            "body",
            "html",
            "form",
        }:
            break
        data_value = _attr(ancestor, "data-value").strip()
        if data_value:
            return data_value
        selected = ancestor.select_one('[class*="single-value"]')
        if isinstance(selected, Tag):
            text = _clean_text(selected)
            if text:
                return text
    return None


def _current_value(tag: Tag, control_type: ControlType) -> str | None:
    data_value = _attr(tag, "data-value").strip()
    if data_value:
        return data_value

    if control_type is ControlType.SELECT:
        selected = tag.find("option", selected=True)
        return _clean_text(selected) if isinstance(selected, Tag) else None
    if control_type is ControlType.TEXTAREA:
        text = _clean_text(tag)
        return text or None
    if control_type is ControlType.COMBOBOX:
        value = _attr(tag, "value").strip()
        if value:
            return value
        text = _clean_text(tag)
        return text or _combobox_selected_text(tag)

    value = _attr(tag, "value")
    return value or None


def _is_checked(tag: Tag) -> bool:
    name = (tag.name or "").lower()
    role = _attr(tag, "role").lower()
    if name == "input" and _attr(tag, "type").lower() in {"radio", "checkbox"}:
        return tag.has_attr("checked")
    if role in {"radio", "checkbox"}:
        return _attr(tag, "aria-checked").lower() == "true"
    return False


def _maxlength(tag: Tag) -> int | None:
    raw = _attr(tag, "maxlength").strip()
    if raw.isdigit():
        return int(raw)
    return None


def _is_resume_upload(
    tag: Tag,
    control_type: ControlType,
    label: str,
    *,
    single_file_input: bool,
) -> bool:
    if control_type is not ControlType.FILE:
        return False
    hints = " ".join(
        (
            _attr(tag, "id"),
            _attr(tag, "name"),
            _attr(tag, "accept"),
            _attr(tag, "aria-label"),
            label,
        )
    ).casefold()
    if "resume" in hints or re.search(r"\bcv\b", hints):
        return True
    return single_file_input


def _is_submit_button(tag: Tag, control_type: ControlType) -> bool:
    if control_type is not ControlType.SUBMIT:
        return False
    name = (tag.name or "").lower()
    if name == "input":
        return True
    return _attr(tag, "type").lower() == "submit" or _has_submit_hint(_clean_text(tag))


def _has_captcha(soup: BeautifulSoup) -> bool:
    for tag in soup.find_all(True):
        attributes = " ".join(
            (
                _attr(tag, "class"),
                _attr(tag, "id"),
                _attr(tag, "name"),
                _attr(tag, "src"),
                _attr(tag, "data-sitekey"),
            )
        ).casefold()
        if any(token in attributes for token in _CAPTCHA_TOKENS):
            return True
    text = _clean_text(soup).casefold()
    return "captcha" in text or "i'm not a robot" in text


def _has_otp_prompt(soup: BeautifulSoup) -> bool:
    text = _clean_text(soup).casefold()
    if any(phrase in text for phrase in _OTP_PHRASES):
        return True
    if _OTP_WORD_RE.search(text):
        return True
    for tag in soup.find_all(["input", "textarea"]):
        hints = " ".join(
            (_attr(tag, "id"), _attr(tag, "name"), _attr(tag, "autocomplete"))
        ).casefold()
        if "otp" in hints or "verificationcode" in hints or "verification_code" in hints:
            return True
        if "one-time-code" in hints:
            return True
    return False


def _step_indicator(soup: BeautifulSoup) -> str | None:
    for tag in soup.find_all(True):
        marker = " ".join((_attr(tag, "class"), _attr(tag, "id"))).casefold()
        if "step" not in marker and "progress" not in marker and "wizard" not in marker:
            continue
        text = _clean_text(tag)
        if text and _STEP_RE.search(text):
            return text
    for tag in soup.find_all(["div", "span", "p", "li"]):
        text = _clean_text(tag)
        if len(text) <= 80 and _STEP_RE.search(text):
            return text
    return None


def _canonical_hash(
    *,
    url: str,
    page_title: str,
    step_indicator: str | None,
    has_captcha: bool,
    has_otp_prompt: bool,
    fields: Sequence[PrunedField],
) -> str:
    controls = [
        {
            "id": field.field_id,
            "tag": field.tag,
            "type": field.control_type.value,
            "label": field.label,
            "name": field.name,
            "value": field.current_value,
            "checked": field.checked,
            "options": field.options,
            "required": field.required,
            "maxlength": field.maxlength,
            "resume": field.is_resume_upload,
            "submit": field.is_submit_button,
        }
        for field in sorted(fields, key=lambda item: item.field_id)
    ]
    payload = {
        "url": url,
        "title": page_title,
        "step": step_indicator,
        "captcha": has_captcha,
        "otp": has_otp_prompt,
        "controls": controls,
    }
    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def extract_dom_snapshot(
    html: str,
    *,
    url: str,
    tier_used: BrowserTier,
    interactive_captcha: bool | None = None,
) -> DomSnapshot:
    """Prune an HTML document to visible, enabled, interactive form controls.

    ``interactive_captcha`` lets a live browser tier replace the static marker
    heuristic with a runtime visibility probe: passive reCAPTCHA/hCaptcha
    badges and zero-sized challenge placeholders are not gates, while an
    actually rendered widget is. ``None`` keeps the static heuristic so the
    offline fixture replay stays deterministic.
    """
    soup = BeautifulSoup(html, "lxml")

    control_tags = [
        tag
        for tag in soup.find_all(True)
        if isinstance(tag, Tag) and _is_supported_control(tag) and not _is_hidden_or_disabled(tag)
    ]
    single_file_input = (
        sum(1 for tag in control_tags if _control_type(tag) is ControlType.FILE) == 1
    )

    fields: list[PrunedField] = []
    seen_ids: set[str] = set()
    for tag in control_tags:
        control_type = _control_type(tag)
        label = _resolve_label(soup, tag)
        field_id = _field_id(tag)
        if field_id in seen_ids:
            continue
        seen_ids.add(field_id)

        fields.append(
            PrunedField(
                field_id=field_id,
                tag=tag.name or "input",
                control_type=control_type,
                label=label,
                aria_label=_attr(tag, "aria-label").strip() or None,
                placeholder=_attr(tag, "placeholder").strip() or None,
                name=_attr(tag, "name").strip() or None,
                required=tag.has_attr("required") or _attr(tag, "aria-required") == "true",
                maxlength=_maxlength(tag),
                current_value=_current_value(tag, control_type),
                options=_extract_options(soup, tag, control_type),
                is_resume_upload=_is_resume_upload(
                    tag,
                    control_type,
                    label,
                    single_file_input=single_file_input,
                ),
                is_submit_button=_is_submit_button(tag, control_type),
                checked=_is_checked(tag),
            )
        )

    title = soup.title
    page_title = _clean_text(title) if isinstance(title, Tag) else ""
    step_indicator = _step_indicator(soup)
    has_captcha = interactive_captcha if interactive_captcha is not None else _has_captcha(soup)
    has_otp_prompt = _has_otp_prompt(soup)

    return DomSnapshot(
        url=url,
        page_title=page_title,
        tier_used=tier_used,
        fields=fields,
        dom_state_hash=_canonical_hash(
            url=url,
            page_title=page_title,
            step_indicator=step_indicator,
            has_captcha=has_captcha,
            has_otp_prompt=has_otp_prompt,
            fields=fields,
        ),
        has_captcha=has_captcha,
        has_otp_prompt=has_otp_prompt,
        step_indicator=step_indicator,
    )


def _normalize_tokens(value: str) -> list[str]:
    lowered = value.casefold().replace("&", " and ")
    normalized = _TOKEN_SPLIT_RE.sub(" ", lowered)
    return [token for token in normalized.split() if token]


def _option_score(option: str, candidate_queries: Sequence[str]) -> float:
    option_tokens = set(_normalize_tokens(option))
    option_normalized = " ".join(_normalize_tokens(option))
    score = 0.0

    for query in candidate_queries:
        query_tokens = set(_normalize_tokens(query))
        query_normalized = " ".join(_normalize_tokens(query))
        if not query_tokens or not query_normalized:
            continue
        overlap = len(option_tokens & query_tokens)
        score += float(overlap)
        score += overlap / len(query_tokens)
        if option_normalized == query_normalized:
            score += 12.0
        elif query_normalized in option_normalized:
            score += 6.0
        elif option_normalized in query_normalized:
            score += 3.0

    return score


def prefilter_dropdown_options(
    options: Sequence[str],
    candidate_queries: Sequence[str],
    top_k: int = 15,
) -> list[str]:
    """Keep short dropdowns intact and rank long ones for compact LLM prompts."""
    if len(options) <= 50:
        return list(options)
    if top_k <= 0:
        return []

    ranked = sorted(
        enumerate(options),
        key=lambda item: (-_option_score(item[1], candidate_queries), item[0]),
    )
    return [options[index] for index, _ in ranked[:top_k]]


def _field_priority(field: PrunedField) -> int:
    if field.is_submit_button:
        return 5
    if field.is_resume_upload:
        return 4

    score = 0
    if field.required:
        score += 2
    if field.control_type in {
        ControlType.SELECT,
        ControlType.COMBOBOX,
        ControlType.RADIO,
        ControlType.CHECKBOX,
        ControlType.FILE,
    }:
        score += 2
    if field.control_type is ControlType.TEXTAREA:
        score += 1
    return score


def _select_fields(fields: Sequence[PrunedField], field_limit: int | None) -> list[PrunedField]:
    if field_limit is None or len(fields) <= field_limit:
        return list(fields)

    ranked = sorted(
        enumerate(fields),
        key=lambda item: (-_field_priority(item[1]), item[0]),
    )
    selected = ranked[:field_limit]
    return [field for _, field in sorted(selected, key=lambda item: item[0])]


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    if limit <= 3:
        return value[:limit]
    return f"{value[: limit - 3]}..."


def _field_payload(
    field: PrunedField,
    candidate_hints: Mapping[str, Sequence[str]],
    *,
    option_limit: int,
    label_limit: int,
) -> dict[str, object]:
    options: list[str] = []
    if option_limit > 0 and field.options:
        if len(field.options) > 50:
            options = prefilter_dropdown_options(
                field.options,
                candidate_hints.get(field.field_id, ()),
                top_k=option_limit,
            )
        else:
            options = list(field.options[:option_limit])
    options = [_truncate(option, 80) for option in options]

    payload: dict[str, object] = {
        "id": field.field_id,
        "tag": field.tag,
        "type": field.control_type.value,
        "label": _truncate(field.label, label_limit),
    }
    if field.required:
        payload["required"] = True
    if field.current_value:
        payload["value"] = _truncate(field.current_value, 200)
    if field.checked:
        payload["checked"] = True
    if options:
        payload["options"] = options
    if field.is_resume_upload:
        payload["resume"] = True
    if field.is_submit_button:
        payload["submit"] = True
    if field.maxlength is not None:
        payload["maxlength"] = field.maxlength
    if field.placeholder:
        payload["placeholder"] = _truncate(field.placeholder, 80)
    return payload


def _build_payload(
    snapshot: DomSnapshot,
    candidate_hints: Mapping[str, Sequence[str]],
    *,
    field_limit: int | None,
    option_limit: int,
    label_limit: int,
) -> dict[str, object]:
    selected_fields = _select_fields(snapshot.fields, field_limit)
    payload: dict[str, object] = {
        "url": snapshot.url,
        "title": _truncate(snapshot.page_title, 120),
        "tier": snapshot.tier_used.value,
        "hash": snapshot.dom_state_hash,
        "fields": [
            _field_payload(
                field,
                candidate_hints,
                option_limit=option_limit,
                label_limit=label_limit,
            )
            for field in selected_fields
        ],
    }
    if snapshot.has_captcha:
        payload["captcha"] = True
    if snapshot.has_otp_prompt:
        payload["otp"] = True
    if snapshot.step_indicator:
        payload["step"] = _truncate(snapshot.step_indicator, 80)
    omitted = len(snapshot.fields) - len(selected_fields)
    if omitted > 0:
        payload["omitted"] = omitted
    return payload


def _render(payload: Mapping[str, object]) -> str:
    return json.dumps(
        payload,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def serialize_pruned_snapshot(
    snapshot: DomSnapshot,
    *,
    candidate_hints: Mapping[str, Sequence[str]] | None = None,
    max_bytes: int = 3800,
) -> str:
    """Serialize a snapshot as compact JSON strictly below ``max_bytes``."""
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")

    hints = candidate_hints if candidate_hints is not None else {}
    for field_limit, option_limit, label_limit in _SERIALIZATION_TIERS:
        payload = _build_payload(
            snapshot,
            hints,
            field_limit=field_limit,
            option_limit=option_limit,
            label_limit=label_limit,
        )
        serialized = _render(payload)
        if len(serialized.encode("utf-8")) < max_bytes:
            return serialized

    minimal: dict[str, object] = {
        "url": snapshot.url,
        "hash": snapshot.dom_state_hash,
        "fields": [],
        "omitted": len(snapshot.fields),
    }
    serialized = _render(minimal)
    if len(serialized.encode("utf-8")) < max_bytes:
        return serialized
    raise ValueError("max_bytes is too small for a valid snapshot payload")


def compress_png_to_webp(
    png_bytes: bytes,
    *,
    quality: int = 80,
    max_width: int = 1280,
) -> bytes:
    """Downscale a PNG screenshot and encode compact WebP bytes with Pillow."""
    if not 1 <= quality <= 100:
        raise ValueError("quality must be between 1 and 100")
    if max_width <= 0:
        raise ValueError("max_width must be positive")

    with Image.open(BytesIO(png_bytes)) as source:
        source.load()
        image = source if source.mode in {"RGB", "RGBA"} else source.convert("RGB")
        if image.width > max_width:
            height = max(1, round(image.height * (max_width / image.width)))
            image = image.resize((max_width, height), Image.Resampling.LANCZOS)

        output = BytesIO()
        image.save(output, format="WEBP", quality=quality, method=4)

    return output.getvalue()
