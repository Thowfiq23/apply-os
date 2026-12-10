"""Strict browser-ladder contracts shared by Tier-1, Tier-2, and replay sessions."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from apply_os.domain.models import ApplyErrorCode, StrictModel

__all__ = [
    "ActionResult",
    "BrowserActionError",
    "BrowserEscalationError",
    "BrowserTier",
    "ControlType",
    "DomSnapshot",
    "EscalationReason",
    "PrunedField",
]


class BrowserTier(StrEnum):
    """Execution tier that produced a DOM snapshot."""

    TIER_1_LIGHTPANDA = "tier_1_lightpanda"
    TIER_2_PATCHRIGHT = "tier_2_patchright"


class ControlType(StrEnum):
    """Normalized control taxonomy used by the field-fill planner."""

    TEXT = "text"
    EMAIL = "email"
    TEL = "tel"
    NUMBER = "number"
    TEXTAREA = "textarea"
    SELECT = "select"
    COMBOBOX = "combobox"
    RADIO = "radio"
    CHECKBOX = "checkbox"
    FILE = "file"
    BUTTON = "button"
    SUBMIT = "submit"


class PrunedField(StrictModel):
    """A single visible, enabled, interactive form control."""

    field_id: str
    tag: str
    control_type: ControlType
    label: str
    aria_label: str | None = None
    placeholder: str | None = None
    name: str | None = None
    required: bool = False
    maxlength: int | None = Field(default=None, ge=0)
    current_value: str | None = None
    options: list[str] = Field(default_factory=list)
    is_resume_upload: bool = False
    is_submit_button: bool = False
    checked: bool = False


class DomSnapshot(StrictModel):
    """Pruned, deterministic view of the controls on one page."""

    url: str
    page_title: str
    tier_used: BrowserTier
    fields: list[PrunedField]
    dom_state_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    has_captcha: bool = False
    has_otp_prompt: bool = False
    step_indicator: str | None = None


class ActionResult(StrictModel):
    """Typed result of one browser action."""

    success: bool
    snapshot: DomSnapshot
    error_code: ApplyErrorCode | None = None
    detail: str | None = None


class EscalationReason(StrEnum):
    """Reasons Tier-1 Lightpanda must hand the page to Tier-2 Patchright."""

    IFRAME_BLOCKED = "iframe_blocked"
    SHADOW_DOM_UNSUPPORTED = "shadow_dom_unsupported"
    ANTI_BOT_CHALLENGE = "anti_bot_challenge"
    TIER1_UNAVAILABLE = "tier1_unavailable"


class BrowserEscalationError(RuntimeError):
    """Signal that the current page requires the stealth Tier-2 adapter."""

    def __init__(self, reason: EscalationReason, detail: str | None = None) -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(detail if detail is not None else reason.value)


class BrowserActionError(RuntimeError):
    """Typed browser action failure that maps onto the canonical error taxonomy."""

    def __init__(self, error_code: ApplyErrorCode, detail: str | None = None) -> None:
        self.error_code = error_code
        self.detail = detail
        super().__init__(detail if detail is not None else error_code.value)
