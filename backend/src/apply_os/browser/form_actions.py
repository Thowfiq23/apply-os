"""Typed ATS form actions, constrained major selection, and mutation tracking.

Everything here is deterministic and testable offline. The module never opens a
browser, database connection, or network socket; it only composes the existing
``BrowserSession`` contract with pure selection and diff helpers.
"""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

import structlog
from pydantic import Field

from apply_os.browser.models import BrowserActionError, ControlType, DomSnapshot, PrunedField
from apply_os.browser.pruner import prefilter_dropdown_options
from apply_os.browser.replay import ReplayAction, ReplayActionType
from apply_os.domain.models import ApplyErrorCode, StrictModel

if TYPE_CHECKING:
    from collections.abc import Sequence

    from apply_os.browser.adapters import BrowserSession

__all__ = [
    "AtsFormActions",
    "ConditionalLoopResult",
    "HumanChallenge",
    "MajorFillResult",
    "MajorSelection",
    "MutationTransition",
    "SnapshotDelta",
    "choose_combobox_option",
    "detect_human_challenge",
    "diff_snapshots",
    "guard_human_challenge",
    "select_major_option",
]

logger = structlog.get_logger(__name__)

_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9+#]+")
_NON_SELECTABLE_LABELS = frozenset(
    {
        "choose",
        "choose an option",
        "n a",
        "na",
        "no preference",
        "none",
        "other",
        "others",
        "select",
        "select an option",
        "unknown",
    }
)
_TEXT_CONTROLS = frozenset(
    {
        ControlType.TEXT,
        ControlType.EMAIL,
        ControlType.TEL,
        ControlType.NUMBER,
        ControlType.TEXTAREA,
    }
)
_ALLOWED_CONTROLS: dict[ReplayActionType, frozenset[ControlType]] = {
    ReplayActionType.FILL_TEXT: _TEXT_CONTROLS,
    ReplayActionType.SELECT_OPTION: frozenset({ControlType.SELECT}),
    ReplayActionType.FILL_COMBOBOX: frozenset({ControlType.COMBOBOX}),
    ReplayActionType.SET_CHECKED: frozenset({ControlType.CHECKBOX, ControlType.RADIO}),
    ReplayActionType.UPLOAD_FILE: frozenset({ControlType.FILE}),
}
_SHORT_DROPDOWN_LIMIT = 50
_LONG_DROPDOWN_SHORTLIST = 20


class HumanChallenge(StrEnum):
    """Human-in-the-loop challenge detected on a pruned snapshot."""

    CAPTCHA = "captcha"
    OTP = "otp"


class MajorSelection(StrictModel):
    """Deterministically chosen major option and the priority that matched it."""

    selected_option: str
    matched_priority: str
    used_fallback: bool
    option_count: int = Field(ge=0)


class SnapshotDelta(StrictModel):
    """Field-level change between two pruned snapshots."""

    before_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    after_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    changed: bool
    revealed_field_ids: list[str]
    removed_field_ids: list[str]


class MutationTransition(StrictModel):
    """One action plus the re-observed state and its field-level delta."""

    action: ReplayAction
    before_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    after_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    after_snapshot: DomSnapshot
    changed: bool
    revealed_field_ids: list[str]
    removed_field_ids: list[str]
    step_indicator: str | None = None


class MajorFillResult(StrictModel):
    """Result of a constrained major selection and the action that applied it."""

    field_id: str
    selection: MajorSelection
    transition: MutationTransition


class ConditionalLoopResult(StrictModel):
    """Outcome of a guarded sequence of conditional form mutations."""

    transitions: list[MutationTransition]
    final_snapshot: DomSnapshot
    revealed_field_ids: list[str]
    iterations: int = Field(ge=0)


def _normalize(value: str) -> str:
    lowered = value.casefold().replace("&", " and ")
    tokens = [token for token in _TOKEN_SPLIT_RE.sub(" ", lowered).split() if token]
    return " ".join(tokens)


def _is_auto_selectable(option: str) -> bool:
    normalized = _normalize(option)
    if not normalized or normalized in _NON_SELECTABLE_LABELS:
        return False
    return not normalized.startswith(("select ", "choose ", "please select", "please choose"))


def _priority_matches(priority: str, option: str) -> bool:
    priority_normalized = _normalize(priority)
    option_normalized = _normalize(option)
    if not priority_normalized or not option_normalized:
        return False
    if priority_normalized == option_normalized:
        return True
    if priority_normalized in option_normalized or option_normalized in priority_normalized:
        return True
    priority_tokens = set(priority_normalized.split())
    option_tokens = set(option_normalized.split())
    return bool(priority_tokens) and priority_tokens <= option_tokens


def select_major_option(
    options: Sequence[str],
    priorities: Sequence[str],
) -> MajorSelection:
    """Choose the first ordered major option without ever falling back to ``Other``."""
    normalized_priorities = [priority for priority in priorities if _normalize(priority)]
    if not normalized_priorities:
        raise ValueError("at least one major priority is required")

    selectable = [option for option in options if _is_auto_selectable(option)]
    if not selectable:
        raise BrowserActionError(
            ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED,
            f"no selectable major option among {len(options)} available options",
        )

    for priority_index, priority in enumerate(normalized_priorities):
        for option in selectable:
            if _normalize(priority) == _normalize(option):
                return MajorSelection(
                    selected_option=option,
                    matched_priority=priority,
                    used_fallback=priority_index > 0,
                    option_count=len(options),
                )

    shortlist = selectable
    if len(selectable) > _SHORT_DROPDOWN_LIMIT:
        shortlist = prefilter_dropdown_options(
            selectable,
            normalized_priorities,
            top_k=min(_LONG_DROPDOWN_SHORTLIST, len(selectable)),
        )

    for candidate_pool in (shortlist, selectable):
        for priority_index, priority in enumerate(normalized_priorities):
            for option in candidate_pool:
                if _priority_matches(priority, option):
                    return MajorSelection(
                        selected_option=option,
                        matched_priority=priority,
                        used_fallback=priority_index > 0,
                        option_count=len(options),
                    )

    raise BrowserActionError(
        ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED,
        f"no constrained major option matched {len(options)} available options",
    )


def choose_combobox_option(options: Sequence[str], query: str) -> int | None:
    """Pick the deterministic best combobox option index for ``query``.

    Exact matches win over prefix matches, prefix matches over whole-word
    matches, and whole-word matches over loose substrings. Ranking avoids
    selecting ``British Indian Ocean Territory`` when the requested value is
    ``India`` simply because it appears first in the DOM.
    """
    normalized_query = _normalize(query)
    if not normalized_query:
        return None

    best: tuple[int, int] | None = None
    for index, option in enumerate(options):
        normalized_option = _normalize(option)
        if not normalized_option:
            continue
        score: int | None = None
        if normalized_option == normalized_query:
            score = 0
        elif normalized_option.startswith(normalized_query) and _is_word_boundary(
            normalized_option, len(normalized_query)
        ):
            score = 1
        elif normalized_query.startswith(normalized_option) and _is_word_boundary(
            normalized_query, len(normalized_option)
        ):
            score = 2
        elif re.search(rf"(?<!\w){re.escape(normalized_query)}(?!\w)", normalized_option):
            score = 3
        elif normalized_query in normalized_option:
            score = 4
        if score is None:
            continue
        candidate = (score, index)
        if best is None or candidate < best:
            best = candidate
    return best[1] if best is not None else None


def _is_word_boundary(value: str, index: int) -> bool:
    return len(value) == index or not value[index].isalnum()


def detect_human_challenge(snapshot: DomSnapshot) -> HumanChallenge | None:
    """Map a pruned snapshot onto the human-in-the-loop challenge taxonomy."""
    if snapshot.has_captcha:
        return HumanChallenge.CAPTCHA
    if snapshot.has_otp_prompt:
        return HumanChallenge.OTP
    return None


def guard_human_challenge(snapshot: DomSnapshot) -> None:
    """Raise the canonical HITL error before any automated action can continue."""
    challenge = detect_human_challenge(snapshot)
    if challenge is HumanChallenge.CAPTCHA:
        raise BrowserActionError(
            ApplyErrorCode.CAPTCHA_HITL_REQUIRED,
            "CAPTCHA challenge requires human interaction",
        )
    if challenge is HumanChallenge.OTP:
        raise BrowserActionError(
            ApplyErrorCode.OTP_HITL_REQUIRED,
            "OTP verification requires human interaction",
        )


def diff_snapshots(before: DomSnapshot, after: DomSnapshot) -> SnapshotDelta:
    """Report hash changes plus revealed and removed controls between snapshots."""
    before_ids = {field.field_id for field in before.fields}
    after_ids = {field.field_id for field in after.fields}
    return SnapshotDelta(
        before_hash=before.dom_state_hash,
        after_hash=after.dom_state_hash,
        changed=before.dom_state_hash != after.dom_state_hash,
        revealed_field_ids=[
            field.field_id for field in after.fields if field.field_id not in before_ids
        ],
        removed_field_ids=[
            field.field_id for field in before.fields if field.field_id not in after_ids
        ],
    )


class AtsFormActions:
    """Execute typed form actions with verification, guards, and re-observation."""

    def __init__(
        self,
        session: BrowserSession,
        *,
        max_iterations: int = 12,
        stall_repeat_limit: int = 3,
    ) -> None:
        if max_iterations < 1:
            raise ValueError("max_iterations must be at least 1")
        if stall_repeat_limit < 2:
            raise ValueError("stall_repeat_limit must be at least 2")
        self._session = session
        self._max_iterations = max_iterations
        self._stall_repeat_limit = stall_repeat_limit

    async def navigate(self, url: str, *, guard: bool = True) -> DomSnapshot:
        """Navigate to ``url`` and optionally enforce the human-challenge guard."""
        snapshot = await self._session.goto(url)
        self._guard(snapshot, enabled=guard)
        return snapshot

    async def observe(self, *, guard: bool = True) -> DomSnapshot:
        """Re-observe the current page and optionally enforce the challenge guard."""
        snapshot = await self._session.snapshot()
        self._guard(snapshot, enabled=guard)
        return snapshot

    async def apply(
        self,
        action: ReplayAction,
        *,
        guard: bool = True,
    ) -> MutationTransition:
        """Apply one typed action, re-observe the DOM, and verify the mutation."""
        before = await self.observe(guard=guard)
        return await self._apply_with_before(before, action, guard=guard)

    async def fill_text(
        self,
        field_id: str,
        value: str,
        *,
        guard: bool = True,
    ) -> MutationTransition:
        return await self.apply(
            ReplayAction(
                action=ReplayActionType.FILL_TEXT,
                field_id=field_id,
                value=value,
            ),
            guard=guard,
        )

    async def select_option(
        self,
        field_id: str,
        option_text: str,
        *,
        guard: bool = True,
    ) -> MutationTransition:
        return await self.apply(
            ReplayAction(
                action=ReplayActionType.SELECT_OPTION,
                field_id=field_id,
                option_text=option_text,
            ),
            guard=guard,
        )

    async def fill_combobox(
        self,
        field_id: str,
        query: str,
        option_text: str,
        *,
        guard: bool = True,
    ) -> MutationTransition:
        return await self.apply(
            ReplayAction(
                action=ReplayActionType.FILL_COMBOBOX,
                field_id=field_id,
                query=query,
                option_text=option_text,
            ),
            guard=guard,
        )

    async def set_checked(
        self,
        field_id: str,
        checked: bool,
        *,
        guard: bool = True,
    ) -> MutationTransition:
        return await self.apply(
            ReplayAction(
                action=ReplayActionType.SET_CHECKED,
                field_id=field_id,
                checked=checked,
            ),
            guard=guard,
        )

    async def upload_resume(
        self,
        field_id: str,
        file_path: str | Path,
        *,
        guard: bool = True,
    ) -> MutationTransition:
        """Upload a locally generated PDF resume through a file input."""
        return await self.apply(
            ReplayAction(
                action=ReplayActionType.UPLOAD_FILE,
                field_id=field_id,
                value=str(file_path),
            ),
            guard=guard,
        )

    async def click(
        self,
        field_id: str,
        *,
        settle_ms: int = 400,
        guard: bool = True,
    ) -> MutationTransition:
        return await self.apply(
            ReplayAction(
                action=ReplayActionType.CLICK_AND_SETTLE,
                field_id=field_id,
                settle_ms=settle_ms,
            ),
            guard=guard,
        )

    async def fill_major(
        self,
        field_id: str,
        priorities: Sequence[str],
        *,
        guard: bool = True,
    ) -> MajorFillResult:
        """Select the first available constrained major without using ``Other``."""
        before = await self.observe(guard=guard)
        field = self._field(before, field_id)
        if field.control_type is ControlType.SELECT:
            selection = select_major_option(field.options, priorities)
            action = ReplayAction(
                action=ReplayActionType.SELECT_OPTION,
                field_id=field_id,
                option_text=selection.selected_option,
            )
        elif field.control_type is ControlType.COMBOBOX:
            selection = select_major_option(field.options, priorities)
            action = ReplayAction(
                action=ReplayActionType.FILL_COMBOBOX,
                field_id=field_id,
                query=selection.selected_option,
                option_text=selection.selected_option,
            )
        else:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"field {field_id} is not a major dropdown or combobox",
            )

        transition = await self._apply_with_before(before, action, guard=guard)
        logger.info(
            "form_major_selected",
            field_id=field_id,
            used_fallback=selection.used_fallback,
            option_count=selection.option_count,
        )
        return MajorFillResult(
            field_id=field_id,
            selection=selection,
            transition=transition,
        )

    async def run_conditional_loop(
        self,
        actions: Sequence[ReplayAction],
        *,
        guard: bool = True,
    ) -> ConditionalLoopResult:
        """Run mutations sequentially, re-observing after each and detecting stalls."""
        if len(actions) > self._max_iterations:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"replay step budget exceeded ({self._max_iterations})",
            )

        initial = await self.observe(guard=guard)
        last_hash = initial.dom_state_hash
        hash_repeats = 1
        transitions: list[MutationTransition] = []
        revealed: list[str] = []

        for action in actions:
            transition = await self.apply(action, guard=guard)
            transitions.append(transition)
            for field_id in transition.revealed_field_ids:
                if field_id not in revealed:
                    revealed.append(field_id)

            if transition.after_hash == last_hash:
                hash_repeats += 1
            else:
                last_hash = transition.after_hash
                hash_repeats = 1
            if hash_repeats >= self._stall_repeat_limit:
                raise BrowserActionError(
                    ApplyErrorCode.ATS_SELECTOR_DRIFT,
                    f"DOM hash repeated {hash_repeats} times without progress",
                )

        final_snapshot = transitions[-1].after_snapshot if transitions else initial
        return ConditionalLoopResult(
            transitions=transitions,
            final_snapshot=final_snapshot,
            revealed_field_ids=revealed,
            iterations=len(transitions),
        )

    async def _apply_with_before(
        self,
        before: DomSnapshot,
        action: ReplayAction,
        *,
        guard: bool,
    ) -> MutationTransition:
        field = self._field(before, action.field_id)
        self._validate_action(field, action)
        after = await self._execute(action)
        if after is None:
            after = await self.observe(guard=guard)
        else:
            self._guard(after, enabled=guard)

        self._verify_action(field, action, after)
        delta = diff_snapshots(before, after)
        logger.info(
            "form_action_applied",
            action=action.action.value,
            field_id=action.field_id,
            control_type=field.control_type.value,
            changed=delta.changed,
            revealed=len(delta.revealed_field_ids),
        )
        return MutationTransition(
            action=action,
            before_hash=before.dom_state_hash,
            after_hash=after.dom_state_hash,
            after_snapshot=after,
            changed=delta.changed,
            revealed_field_ids=delta.revealed_field_ids,
            removed_field_ids=delta.removed_field_ids,
            step_indicator=after.step_indicator,
        )

    async def _execute(self, action: ReplayAction) -> DomSnapshot | None:
        session = self._session
        match action.action:
            case ReplayActionType.FILL_TEXT:
                await session.fill_text(
                    action.field_id,
                    self._required(action.value, "value"),
                )
            case ReplayActionType.SELECT_OPTION:
                await session.select_option(
                    action.field_id,
                    self._required(action.option_text, "option_text"),
                )
            case ReplayActionType.FILL_COMBOBOX:
                await session.fill_combobox(
                    action.field_id,
                    self._required(action.query, "query"),
                    self._required(action.option_text, "option_text"),
                )
            case ReplayActionType.SET_CHECKED:
                checked = action.checked
                if checked is None:
                    raise BrowserActionError(
                        ApplyErrorCode.ATS_SELECTOR_DRIFT,
                        "set_checked requires a checked value",
                    )
                await session.set_checked(action.field_id, checked)
            case ReplayActionType.UPLOAD_FILE:
                path = self._validated_resume(self._required(action.value, "value"))
                await session.upload_file(action.field_id, str(path))
            case ReplayActionType.CLICK_AND_SETTLE:
                return await session.click_and_settle(
                    action.field_id,
                    settle_ms=action.settle_ms,
                )
        return None

    @staticmethod
    def _field(snapshot: DomSnapshot, field_id: str) -> PrunedField:
        for field in snapshot.fields:
            if field.field_id == field_id:
                return field
        raise BrowserActionError(
            ApplyErrorCode.ATS_SELECTOR_DRIFT,
            f"field is not present on the current page: {field_id}",
        )

    @staticmethod
    def _validate_action(field: PrunedField, action: ReplayAction) -> None:
        allowed = _ALLOWED_CONTROLS.get(action.action)
        if allowed is None:
            return
        if field.control_type not in allowed:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"{action.action.value} is incompatible with {field.control_type.value} "
                f"control {field.field_id}",
            )
        if (
            action.action is ReplayActionType.SET_CHECKED
            and field.control_type is ControlType.RADIO
            and action.checked is not True
        ):
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"radio {field.field_id} can only be selected, not unchecked",
            )

    @staticmethod
    def _verify_action(
        before_field: PrunedField,
        action: ReplayAction,
        after: DomSnapshot,
    ) -> None:
        if action.action is ReplayActionType.CLICK_AND_SETTLE:
            return

        if action.action is ReplayActionType.UPLOAD_FILE:
            # Successful attachments replace the file input with an attachment
            # chip, so an absent field is proof the upload was accepted.
            after_field = next(
                (field for field in after.fields if field.field_id == action.field_id),
                None,
            )
            if after_field is None:
                return
        else:
            after_field = AtsFormActions._field(after, action.field_id)

        if action.action is ReplayActionType.SET_CHECKED:
            expected = action.checked is True
            if after_field.checked is not expected:
                raise BrowserActionError(
                    ApplyErrorCode.ATS_SELECTOR_DRIFT,
                    f"checkbox state for {action.field_id} was not applied",
                )
            if before_field.control_type is ControlType.RADIO and expected:
                group_name = after_field.name
                if group_name:
                    members = [
                        field
                        for field in after.fields
                        if field.control_type is ControlType.RADIO and field.name == group_name
                    ]
                    if sum(1 for field in members if field.checked) != 1:
                        raise BrowserActionError(
                            ApplyErrorCode.ATS_SELECTOR_DRIFT,
                            f"radio group {group_name} is not exclusively selected",
                        )
            return

        if action.action is ReplayActionType.UPLOAD_FILE:
            actual = after_field.current_value
            if actual is not None:
                expected_name = Path(AtsFormActions._required(action.value, "value")).name
                if _normalize(actual) != _normalize(expected_name):
                    raise BrowserActionError(
                        ApplyErrorCode.ATS_SELECTOR_DRIFT,
                        f"file input {action.field_id} retained a different filename",
                    )
            return

        if action.action is ReplayActionType.FILL_COMBOBOX:
            # Widgets may render only part of the chosen label (for example a
            # country selector showing ``+91`` for ``India +91``). The session
            # already ranked and clicked a specific option, so a non-empty
            # value change proves the mutation applied.
            after_value = _normalize(after_field.current_value or "")
            before_value = _normalize(before_field.current_value or "")
            if after_value and after_value != before_value:
                return

        expected_value = (
            action.value if action.action is ReplayActionType.FILL_TEXT else action.option_text
        )
        expected_text = AtsFormActions._required(expected_value, "value")
        if _normalize(after_field.current_value or "") != _normalize(expected_text):
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"field {action.field_id} did not retain the requested value",
            )

    @staticmethod
    def _required(value: str | None, name: str) -> str:
        if value is None:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"replay action is missing {name}",
            )
        return value

    @staticmethod
    def _validated_resume(file_path: str) -> Path:
        path = Path(file_path)
        if path.suffix.casefold() != ".pdf":
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                "resume upload requires a .pdf artifact",
            )
        if not path.is_file():
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                "resume artifact is not available locally",
            )
        return path

    @staticmethod
    def _guard(snapshot: DomSnapshot, *, enabled: bool) -> None:
        if not enabled:
            return
        challenge = detect_human_challenge(snapshot)
        if challenge is None:
            return
        logger.warning(
            "form_human_challenge_detected",
            challenge=challenge.value,
        )
        guard_human_challenge(snapshot)
