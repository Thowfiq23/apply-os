"""Six-node LangGraph application state machine with deterministic safety gates.

Flow:
    preflight_and_tailor -> observe_and_prune -> tier0_deterministic_fill
    -> plan_creative_qa -> safety_critic_gate -> act_and_verify -> finalize_log

The graph only ever sees msgpack-safe :class:`ApplicationState` values. Live
browser, LLM, quota, resume, and trace dependencies are injected through
:class:`AgentRuntime`.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

import structlog
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from apply_os.agent.checkpointing import build_unit_checkpointer, configure_strict_msgpack
from apply_os.agent.hitl import HitlReason
from apply_os.agent.prompts import (
    build_creative_system_prompt,
    build_creative_user_prompt,
    positioning_hint,
    select_context_chunks,
)
from apply_os.agent.runtime import (
    AgentRuntime,
    CreativeAnswer,
    QAMemoryMatch,
)
from apply_os.agent.state import (
    ApplicationState,
    CreativeQuestion,
    ObservedControl,
    SerializedSnapshot,
    validate_application_state,
)
from apply_os.browser.form_actions import AtsFormActions, HumanChallenge, MutationTransition
from apply_os.browser.models import BrowserActionError, ControlType, DomSnapshot
from apply_os.domain.models import (
    ApplyErrorCode,
    CriticReport,
    DomainTag,
    FormFieldSnapshot,
    PlannedFieldFill,
    QATranscriptEntry,
    ResumeTrack,
    RunMode,
)
from apply_os.domain.safety_critic import DeterministicSafetyCritic
from apply_os.domain.tier0_mapper import (
    map_tier0_fields,
    normalize_text,
    parse_boolean,
)
from apply_os.inbox.otp_listener import OtpListenerError
from apply_os.llm.router import LLMRequest, QuotaExhaustedError, TaskTier

if TYPE_CHECKING:
    from langgraph.checkpoint.base import BaseCheckpointSaver, RunnableConfig
    from langgraph.graph.state import CompiledStateGraph

__all__ = [
    "MAX_STEPS",
    "STALL_REPEAT_LIMIT",
    "AgentRunResult",
    "ApplicationAgent",
    "HitlReason",
    "build_application_graph",
]

logger = structlog.get_logger(__name__)

MAX_STEPS = 12
STALL_REPEAT_LIMIT = 3
_LOW_CONFIDENCE_THRESHOLD = 0.85
_QUOTA_CRITICAL_WINDOW = timedelta(hours=24)


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    """One start/resume turn: validated state plus any pending interrupt."""

    state: ApplicationState
    interrupt: dict[str, Any] | None = None


def _thread_config(thread_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": thread_id}}


def _run_result(raw: dict[str, Any]) -> AgentRunResult:
    interrupts = raw.pop("__interrupt__", None)
    payload: dict[str, Any] | None = None
    if interrupts:
        first = interrupts[0]
        value = getattr(first, "value", first)
        payload = value if isinstance(value, dict) else {"value": value}
    return AgentRunResult(
        state=validate_application_state(raw),
        interrupt=payload,
    )


def _audit_entries(
    state: ApplicationState,
    node: str,
    at: str,
    **detail: str | int | float | bool | None,
) -> list[dict[str, Any]]:
    entries = [dict(item) for item in state.get("audit", [])]
    entries.append({"node": node, "at": at, "detail": dict(detail)})
    return entries


def _append_audit(
    entries: list[dict[str, Any]],
    node: str,
    at: str,
    **detail: str | int | float | bool | None,
) -> list[dict[str, Any]]:
    entries.append({"node": node, "at": at, "detail": dict(detail)})
    return entries


def _append_unique(values: list[str], value: str) -> list[str]:
    if value not in values:
        values.append(value)
    return values


def _controls(snapshot: DomSnapshot) -> list[ObservedControl]:
    return [ObservedControl.from_pruned(field) for field in snapshot.fields]


def _dump_controls(controls: list[ObservedControl]) -> list[dict[str, Any]]:
    return [control.model_dump(mode="json") for control in controls]


def _next_repeats(last_hash: str, repeats: int, new_hash: str) -> tuple[str, int]:
    if new_hash == last_hash:
        return last_hash, repeats + 1
    return new_hash, 1


def _challenges_in_snapshot(snapshot: DomSnapshot) -> list[HumanChallenge]:
    found: list[HumanChallenge] = []
    if snapshot.has_captcha:
        found.append(HumanChallenge.CAPTCHA)
    if snapshot.has_otp_prompt:
        found.append(HumanChallenge.OTP)
    return found


def _looks_like_otp_field(control: ObservedControl) -> bool:
    text = normalize_text(
        " ".join(
            part
            for part in (
                control.field_id,
                control.label,
                control.name,
                control.placeholder,
            )
            if part
        )
    )
    return any(
        token in text
        for token in (
            "otp",
            "verification",
            "one time",
            "passcode",
            "security code",
        )
    )


def _challenge_completed(response: object) -> bool:
    if isinstance(response, bool):
        return response
    if isinstance(response, str):
        return response.strip().casefold() in {"completed", "approved", "done", "resolved", "yes"}
    if isinstance(response, dict):
        for key in ("completed", "approved", "resolved"):
            if response.get(key) is True:
                return True
    return False


def _otp_code(response: object) -> str | None:
    """Return an operator-supplied OTP without ever logging the value."""
    if not isinstance(response, dict):
        return None
    value = response.get("otp_code")
    if not isinstance(value, str):
        return None
    code = value.strip()
    if not code.isdigit() or not 4 <= len(code) <= 10:
        return None
    return code


def _approved(response: object) -> bool:
    if isinstance(response, bool):
        return response
    if isinstance(response, str):
        return response.strip().casefold() in {"approved", "approve", "yes", "submit"}
    if isinstance(response, dict):
        return response.get("approved") is True
    return False


def _manual_answers(response: object) -> dict[str, str]:
    if not isinstance(response, dict):
        return {}
    raw = response.get("answers")
    if not isinstance(raw, dict):
        return {}
    answers: dict[str, str] = {}
    for key, value in raw.items():
        if isinstance(key, str) and isinstance(value, str) and value.strip():
            answers[key.strip()] = value.strip()
    return answers


def _manual_answer_for(question: CreativeQuestion, answers: dict[str, str]) -> str | None:
    if question.label in answers:
        return answers[question.label]
    normalized = {normalize_text(key): value for key, value in answers.items()}
    return normalized.get(normalize_text(question.label))


def _match_option(answer: str, options: list[str]) -> str | None:
    normalized_answer = normalize_text(answer)
    if not normalized_answer:
        return None
    for option in options:
        if normalize_text(option) == normalized_answer:
            return option
    for option in options:
        normalized_option = normalize_text(option)
        if not normalized_option:
            continue
        if normalized_answer in normalized_option or normalized_option in normalized_answer:
            return option
    return None


def _extract_major_option(response: object) -> str | None:
    if isinstance(response, str):
        text = response.strip()
        return text or None
    if not isinstance(response, dict):
        return None
    for key in ("option", "value", "major"):
        candidate = response.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


def _option_from_control(option: str, control: ObservedControl) -> str | None:
    return _match_option(option, control.options)


def _text_value(value: str | bool | list[str]) -> str:
    if isinstance(value, list):
        return ", ".join(value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return value


def _expected_checked(value: str | bool | list[str]) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return parse_boolean(value)
    return None


def _value_matches(
    control: ObservedControl,
    fill: PlannedFieldFill,
    resume_name: str,
) -> bool:
    if control.control_type == ControlType.FILE.value:
        return bool(resume_name) and normalize_text(control.current_value or "") == normalize_text(
            resume_name
        )
    if control.control_type in {ControlType.CHECKBOX.value, ControlType.RADIO.value}:
        expected = _expected_checked(fill.value)
        return expected is not None and control.checked is expected
    return normalize_text(control.current_value or "") == normalize_text(_text_value(fill.value))


def _is_final_submit(control: ObservedControl) -> bool:
    if not control.is_submit_button:
        return False
    text = normalize_text(f" {control.field_id} {control.label} {control.name or ''} ")
    return "submit" in text or "apply" in text


def _is_navigation_button(control: ObservedControl) -> bool:
    return control.is_submit_button and not _is_final_submit(control)


_CREDENTIAL_HINTS = (
    "password",
    "passcode",
    "passphrase",
    "credential",
    "api key",
    "private key",
    "secret",
)


def _looks_like_credential(control: ObservedControl) -> bool:
    """Credential fields are never answered by the LLM or the Q&A cache."""
    text = normalize_text(
        " ".join(
            (
                control.field_id,
                control.label,
                control.name or "",
                control.placeholder or "",
            )
        )
    )
    return any(hint in text for hint in _CREDENTIAL_HINTS)


def _cache_eligible(control: ObservedControl) -> bool:
    if _looks_like_credential(control):
        return False
    return control.control_type in {
        ControlType.TEXT.value,
        ControlType.EMAIL.value,
        ControlType.TEL.value,
        ControlType.NUMBER.value,
        ControlType.TEXTAREA.value,
        ControlType.SELECT.value,
        ControlType.COMBOBOX.value,
    }


def _creative_eligible(control: ObservedControl) -> bool:
    return _cache_eligible(control)


def _critic_fields(controls: list[ObservedControl], resume_name: str) -> list[FormFieldSnapshot]:
    fields: list[FormFieldSnapshot] = []
    for control in controls:
        field = control.to_form_field()
        if control.control_type == ControlType.FILE.value and resume_name:
            field = field.model_copy(update={"current_value": resume_name})
        fields.append(field)
    return fields


def _report_violations(report: CriticReport) -> list[dict[str, str | None]]:
    return [
        {
            "rule": violation.rule,
            "message": violation.message,
            "field_label": violation.field_label,
        }
        for violation in report.violations
    ]


def _low_confidence_drafts(
    transcript: list[QATranscriptEntry],
    controls: list[ObservedControl],
) -> list[dict[str, str]]:
    """Return one auditable draft row per low-confidence free-text answer."""
    field_id_by_label = {
        normalize_text(control.label): control.field_id
        for control in controls
        if control.label.strip()
    }
    drafts: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in transcript:
        if entry.confidence >= _LOW_CONFIDENCE_THRESHOLD:
            continue
        field_id = entry.field_id or field_id_by_label.get(normalize_text(entry.field_label), "")
        key = field_id or normalize_text(entry.field_label)
        if key in seen:
            continue
        seen.add(key)
        drafts.append(
            {
                "field_id": field_id or entry.field_label,
                "field_label": entry.field_label,
                "draft_answer": entry.answer,
            }
        )
    return drafts


def _replace_low_confidence(
    transcript: list[QATranscriptEntry],
    planned: list[PlannedFieldFill],
    answers: dict[str, str],
    controls: list[ObservedControl],
) -> tuple[list[QATranscriptEntry], list[PlannedFieldFill]]:
    """Apply operator answers by field id or label to transcript and planned fills."""
    normalized = {normalize_text(key): value for key, value in answers.items()}
    field_id_by_label = {
        normalize_text(control.label): control.field_id
        for control in controls
        if control.label.strip()
    }
    replacements: dict[str, str] = {}
    replaced: list[QATranscriptEntry] = []
    for entry in transcript:
        answer = answers.get(entry.field_id) if entry.field_id else None
        if answer is None and entry.field_id is not None:
            answer = normalized.get(normalize_text(entry.field_id))
        if answer is None:
            answer = normalized.get(normalize_text(entry.field_label))
        if entry.confidence >= _LOW_CONFIDENCE_THRESHOLD or answer is None:
            replaced.append(entry)
            continue
        field_id = entry.field_id or field_id_by_label.get(normalize_text(entry.field_label))
        if field_id:
            replacements[field_id] = answer
        replacements[normalize_text(entry.field_label)] = answer
        replaced.append(
            entry.model_copy(
                update={
                    "answer": answer,
                    "confidence": 1.0,
                    "field_id": field_id or entry.field_id,
                }
            )
        )

    updated_planned: list[PlannedFieldFill] = []
    for fill in planned:
        answer = replacements.get(fill.field_id)
        if answer is None:
            updated_planned.append(fill)
            continue
        updated_planned.append(
            fill.model_copy(
                update={
                    "value": answer,
                    "confidence": 1.0,
                    "tier_used": 0,
                    "source": "user:low_confidence_edit",
                }
            )
        )
    return replaced, updated_planned


def _approve_low_confidence(
    transcript: list[QATranscriptEntry],
    planned: list[PlannedFieldFill],
    controls: list[ObservedControl],
) -> tuple[list[QATranscriptEntry], list[PlannedFieldFill]]:
    """Promote human-approved drafts to full confidence without forcing edits."""
    field_id_by_label = {
        normalize_text(control.label): control.field_id
        for control in controls
        if control.label.strip()
    }
    approved_ids: set[str] = set()
    approved_labels: set[str] = set()
    approved_transcript: list[QATranscriptEntry] = []
    for entry in transcript:
        if entry.confidence >= _LOW_CONFIDENCE_THRESHOLD:
            approved_transcript.append(entry)
            continue
        field_id = entry.field_id or field_id_by_label.get(normalize_text(entry.field_label), "")
        if field_id:
            approved_ids.add(field_id)
        approved_labels.add(normalize_text(entry.field_label))
        approved_transcript.append(
            entry.model_copy(
                update={
                    "confidence": 1.0,
                    "field_id": field_id or entry.field_id,
                }
            )
        )

    approved_planned: list[PlannedFieldFill] = []
    for fill in planned:
        if fill.field_id in approved_ids or normalize_text(fill.field_id) in approved_labels:
            approved_planned.append(
                fill.model_copy(
                    update={
                        "confidence": 1.0,
                        "tier_used": 0,
                        "source": "user:low_confidence_approved",
                    }
                )
            )
        else:
            approved_planned.append(fill)
    return approved_transcript, approved_planned


def _write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def _write_text(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload, encoding="utf-8")


class _ApplicationNodes:
    """Async node implementations bound to one runtime container."""

    def __init__(self, runtime: AgentRuntime) -> None:
        self._runtime = runtime

    def _actions(self) -> AtsFormActions:
        return AtsFormActions(
            self._runtime.browser,
            max_iterations=MAX_STEPS,
            stall_repeat_limit=STALL_REPEAT_LIMIT,
        )

    def _now(self) -> datetime:
        return self._runtime.clock()

    async def _fetch_otp(self, state: ApplicationState) -> str | None:
        provider = self._runtime.otp_provider
        if provider is None:
            return None
        try:
            return await provider.fetch_otp()
        except OtpListenerError as exc:
            logger.warning(
                "agent_otp_fetch_failed",
                run_id=state.get("run_id"),
                job_id=state.get("job_id"),
                error_code=exc.error_code.value,
            )
            return None

    def _node_at(self) -> str:
        return self._now().isoformat()

    def _log(
        self,
        state: ApplicationState,
        node: str,
        **extra: str | int | float | bool | None,
    ) -> None:
        record: dict[str, Any] = {
            "run_id": state.get("run_id"),
            "job_id": state.get("job_id"),
            "node": node,
            "tier": "browser" if state.get("observed_fields") else "domain",
            "resume_track": state.get("resume_track"),
            "error_code": state.get("error_code"),
        }
        record.update(extra)
        logger.info("agent_node_completed", **record)

    async def preflight_and_tailor(self, state: ApplicationState) -> dict[str, Any]:
        at = self._node_at()
        now = self._now()
        deadline_raw = state.get("apply_deadline")
        critical = False
        if deadline_raw is not None:
            deadline = datetime.fromisoformat(str(deadline_raw).replace("Z", "+00:00"))
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=UTC)
            if deadline <= now:
                audit = _audit_entries(
                    state,
                    "preflight_and_tailor",
                    at,
                    outcome="deadline_expired",
                )
                self._log(
                    state, "preflight_and_tailor", error_code=ApplyErrorCode.JOB_EXPIRED.value
                )
                return {
                    "error_code": ApplyErrorCode.JOB_EXPIRED.value,
                    "hitl_reason": "JOB_EXPIRED",
                    "needs_loop": False,
                    "audit": audit,
                }
            critical = deadline - now <= _QUOTA_CRITICAL_WINDOW

        quota_available = True
        try:
            quota_available = await self._runtime.quota_probe.can_spend(is_critical=critical)
        except QuotaExhaustedError:
            quota_available = False
        emergency = not quota_available

        if not quota_available and not critical:
            audit = _audit_entries(
                state,
                "preflight_and_tailor",
                at,
                outcome="quota_ceiling_paused",
            )
            self._log(
                state,
                "preflight_and_tailor",
                error_code=ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED.value,
            )
            return {
                "emergency_deterministic": True,
                "quota_paused": True,
                "hitl_reason": "QUOTA_PAUSED",
                "error_code": ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED.value,
                "needs_loop": False,
                "audit": audit,
            }

        track = ResumeTrack(str(state.get("resume_track", ResumeTrack.SWE_BACKEND.value)))
        artifact = await self._runtime.resume_service.tailor(
            vault=self._runtime.vault,
            track=track,
            chunks=self._runtime.chunks,
            output_dir=self._runtime.artifact_dir,
            jd_text=str(state.get("jd_text", "")),
        )
        if artifact.resume_track is not track:
            audit = _audit_entries(
                state,
                "preflight_and_tailor",
                at,
                outcome="resume_track_mismatch",
            )
            return {
                "error_code": ApplyErrorCode.TYPST_COMPILE_ERROR.value,
                "hitl_reason": "RESUME_TRACK_MISMATCH",
                "needs_loop": False,
                "audit": audit,
            }
        legal_title = self._runtime.vault.profile_json.degree_legal_title
        if legal_title not in artifact.resume_text:
            audit = _audit_entries(
                state,
                "preflight_and_tailor",
                at,
                outcome="legal_degree_title_missing",
            )
            return {
                "error_code": ApplyErrorCode.TYPST_COMPILE_ERROR.value,
                "hitl_reason": "LEGAL_DEGREE_TITLE_MISSING",
                "needs_loop": False,
                "audit": audit,
            }

        snapshot = await self._actions().navigate(str(state["apply_url"]), guard=False)
        controls = _controls(snapshot)
        audit = _audit_entries(
            state,
            "preflight_and_tailor",
            at,
            resume_variant_hash=artifact.resume_variant_hash,
            resume_track=track.value,
            selected_chunks=len(artifact.selected_chunk_ids),
            emergency_deterministic=emergency,
            controls=len(controls),
        )
        self._log(
            state,
            "preflight_and_tailor",
            resume_variant_hash=artifact.resume_variant_hash,
            emergency_deterministic=emergency,
        )
        return {
            "resume_track": track.value,
            "resume_path": artifact.pdf_path,
            "resume_variant_hash": artifact.resume_variant_hash,
            "resume_text": artifact.resume_text,
            "selected_chunk_ids": [str(chunk_id) for chunk_id in artifact.selected_chunk_ids],
            "emergency_deterministic": emergency,
            "observed_fields": _dump_controls(controls),
            "last_dom_hash": "",
            "dom_hash_repeats": 0,
            "hitl_reason": None,
            "audit": audit,
        }

    async def observe_and_prune(self, state: ApplicationState) -> dict[str, Any]:
        at = self._node_at()
        actions = self._actions()
        snapshot = await actions.observe(guard=False)
        controls = _controls(snapshot)
        cleared = list(state.get("cleared_challenges", []))
        blockers = list(state.get("hitl_blockers", []))
        human_owned = set(state.get("human_owned_field_ids", []))
        challenge_error: ApplyErrorCode | None = None

        for challenge in _challenges_in_snapshot(snapshot):
            if challenge.value in cleared:
                continue
            if challenge is HumanChallenge.OTP:
                auto_code = await self._fetch_otp(state)
                otp_control = next(
                    (control for control in controls if _looks_like_otp_field(control)),
                    None,
                )
                if auto_code is not None and otp_control is not None:
                    try:
                        await actions.fill_text(otp_control.field_id, auto_code, guard=False)
                    except BrowserActionError as exc:
                        logger.warning(
                            "agent_otp_fill_failed",
                            run_id=state.get("run_id"),
                            job_id=state.get("job_id"),
                            error_code=exc.error_code.value,
                        )
                    else:
                        cleared = _append_unique(cleared, challenge.value)
                        logger.info(
                            "agent_otp_auto_filled",
                            run_id=state.get("run_id"),
                            job_id=state.get("job_id"),
                        )
                        continue
            response = interrupt(
                {
                    "reason": (
                        HitlReason.CAPTCHA.value
                        if challenge is HumanChallenge.CAPTCHA
                        else HitlReason.OTP.value
                    ),
                    "challenge": challenge.value,
                    "run_id": state.get("run_id"),
                    "job_id": state.get("job_id"),
                    "url": snapshot.url,
                    "step_indicator": snapshot.step_indicator,
                }
            )
            resumed_code = _otp_code(response) if challenge is HumanChallenge.OTP else None
            if resumed_code is not None:
                otp_control = next(
                    (control for control in controls if _looks_like_otp_field(control)),
                    None,
                )
                if otp_control is None:
                    resumed_code = None
                else:
                    try:
                        await actions.fill_text(otp_control.field_id, resumed_code, guard=False)
                    except BrowserActionError as exc:
                        logger.warning(
                            "agent_otp_fill_failed",
                            run_id=state.get("run_id"),
                            job_id=state.get("job_id"),
                            error_code=exc.error_code.value,
                        )
                        resumed_code = None
            if _challenge_completed(response) or resumed_code is not None:
                cleared = _append_unique(cleared, challenge.value)
                logger.info(
                    "agent_hitl_resolved",
                    run_id=state.get("run_id"),
                    job_id=state.get("job_id"),
                    node="observe_and_prune",
                    reason=(
                        HitlReason.CAPTCHA.value
                        if challenge is HumanChallenge.CAPTCHA
                        else HitlReason.OTP.value
                    ),
                )
            else:
                reason = (
                    HitlReason.CAPTCHA.value
                    if challenge is HumanChallenge.CAPTCHA
                    else HitlReason.OTP.value
                )
                blockers = _append_unique(blockers, reason)
                challenge_error = ApplyErrorCode(reason)
                break

        if snapshot.has_otp_prompt:
            for control in controls:
                if _looks_like_otp_field(control):
                    human_owned.add(control.field_id)

        last_hash = str(state.get("last_dom_hash", ""))
        repeats = int(state.get("dom_hash_repeats", 0))
        if last_hash and last_hash == snapshot.dom_state_hash:
            repeats += 1
        else:
            repeats = 1

        error_code: str | None = challenge_error.value if challenge_error else None
        if error_code is None and repeats >= STALL_REPEAT_LIMIT:
            error_code = ApplyErrorCode.ATS_SELECTOR_DRIFT.value
        if error_code is None and int(state.get("step_count", 0)) >= MAX_STEPS:
            error_code = ApplyErrorCode.ATS_SELECTOR_DRIFT.value

        audit = _audit_entries(
            state,
            "observe_and_prune",
            at,
            controls=len(controls),
            hash_repeats=repeats,
            captcha=snapshot.has_captcha,
            otp=snapshot.has_otp_prompt,
            outcome=error_code or "observed",
        )
        self._log(state, "observe_and_prune", controls=len(controls), error_code=error_code)
        return {
            "observed_fields": _dump_controls(controls),
            "last_dom_hash": snapshot.dom_state_hash,
            "dom_hash_repeats": repeats,
            "cleared_challenges": cleared,
            "hitl_blockers": blockers,
            "human_owned_field_ids": sorted(human_owned),
            "error_code": error_code,
            "hitl_reason": challenge_error.value if challenge_error else None,
            "needs_loop": False,
            "audit": audit,
        }

    async def tier0_deterministic_fill(self, state: ApplicationState) -> dict[str, Any]:
        at = self._node_at()
        controls = [
            ObservedControl.model_validate(item) for item in state.get("observed_fields", [])
        ]
        control_by_id = {control.field_id: control for control in controls}
        human_owned = set(state.get("human_owned_field_ids", []))
        domain_tag = DomainTag(str(state["domain_tag"]))
        fields = [
            control.to_form_field() for control in controls if control.field_id not in human_owned
        ]
        mapping = map_tier0_fields(fields, self._runtime.vault, domain_tag)

        planned = [PlannedFieldFill.model_validate(item) for item in state.get("planned_fills", [])]
        transcript = [
            QATranscriptEntry.model_validate(item) for item in state.get("qa_transcript", [])
        ]
        existing = {fill.field_id for fill in planned}
        overrides = dict(state.get("major_overrides", {}))
        blockers = list(state.get("hitl_blockers", []))

        for trigger in mapping.hitl_triggers:
            if trigger.field_id in overrides:
                continue
            control = control_by_id.get(trigger.field_id)
            response = interrupt(
                {
                    "reason": HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED.value,
                    "field_id": trigger.field_id,
                    "field_label": trigger.field_label,
                    "options": list(control.options) if control is not None else [],
                    "message": trigger.message,
                    "run_id": state.get("run_id"),
                    "job_id": state.get("job_id"),
                }
            )
            raw_option = _extract_major_option(response)
            selected = (
                _option_from_control(raw_option, control)
                if raw_option is not None and control is not None
                else None
            )
            if selected is None:
                blockers = _append_unique(
                    blockers,
                    HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED.value,
                )
                audit = _audit_entries(
                    state,
                    "tier0_deterministic_fill",
                    at,
                    outcome="major_unresolved",
                    triggers=len(mapping.hitl_triggers),
                )
                self._log(
                    state,
                    "tier0_deterministic_fill",
                    error_code=ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED.value,
                )
                return {
                    "planned_fills": [fill.model_dump(mode="json") for fill in planned],
                    "qa_transcript": [entry.model_dump(mode="json") for entry in transcript],
                    "hitl_blockers": blockers,
                    "hitl_reason": HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED.value,
                    "error_code": ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED.value,
                    "needs_loop": False,
                    "audit": audit,
                }
            overrides[trigger.field_id] = selected

        for field_id, option in overrides.items():
            if field_id in existing:
                continue
            planned.append(
                PlannedFieldFill(
                    field_id=field_id,
                    value=option,
                    tier_used=0,
                    confidence=1.0,
                    source="user_vault:major_override",
                )
            )
            existing.add(field_id)

        for fill in mapping.planned_fills:
            if fill.field_id in existing:
                continue
            planned.append(fill)
            existing.add(fill.field_id)

        qa_cache_hits = int(state.get("qa_cache_hits", 0))
        track = ResumeTrack(str(state["resume_track"]))
        for field in mapping.unresolved_fields:
            if field.field_id in existing or field.field_id in human_owned:
                continue
            control = control_by_id.get(field.field_id)
            if control is None or not _cache_eligible(control):
                continue
            match: QAMemoryMatch | None = await self._runtime.qa_cache.lookup(
                question=field.label,
                track=track,
                min_similarity=0.90,
            )
            if match is None or match.similarity < 0.90 or not match.answer_text.strip():
                continue
            value = match.answer_text.strip()
            if control.control_type in {
                ControlType.SELECT.value,
                ControlType.COMBOBOX.value,
            }:
                matched = _match_option(value, control.options)
                if matched is None:
                    continue
                value = matched
            planned.append(
                PlannedFieldFill(
                    field_id=field.field_id,
                    value=value,
                    tier_used=1,
                    confidence=match.similarity,
                    source="qa_memory",
                )
            )
            transcript.append(
                QATranscriptEntry(
                    field_label=field.label,
                    field_id=field.field_id,
                    tier_used=1,
                    retrieved_chunk_ids=list(match.cited_chunk_ids),
                    answer=match.answer_text,
                    confidence=match.similarity,
                    cache_hit=True,
                )
            )
            existing.add(field.field_id)
            qa_cache_hits += 1

        questions = [
            CreativeQuestion.model_validate(item) for item in state.get("creative_questions", [])
        ]
        known_questions = {question.field_id for question in questions}
        for field in mapping.unresolved_fields:
            if (
                field.field_id in existing
                or field.field_id in human_owned
                or field.field_id in known_questions
            ):
                continue
            control = control_by_id.get(field.field_id)
            if control is None or not _creative_eligible(control):
                continue
            if not control.required and control.control_type != ControlType.TEXTAREA.value:
                # Optional dropdowns (EEO fields, widget search boxes) must not
                # consume an LLM call. Optional long-form essays still may.
                continue
            questions.append(
                CreativeQuestion(
                    field_id=field.field_id,
                    label=field.label,
                    control_type=control.control_type,
                    options=list(control.options),
                    max_length=control.maxlength,
                    placeholder=control.placeholder,
                )
            )
            known_questions.add(field.field_id)

        audit = _audit_entries(
            state,
            "tier0_deterministic_fill",
            at,
            planned=len(planned),
            unresolved=len(mapping.unresolved_fields),
            cache_hits=qa_cache_hits,
            creative_questions=len(questions),
            major_overrides=len(overrides),
        )
        self._log(
            state,
            "tier0_deterministic_fill",
            planned=len(planned),
            creative_questions=len(questions),
            cache_hits=qa_cache_hits,
        )
        return {
            "planned_fills": [fill.model_dump(mode="json") for fill in planned],
            "qa_transcript": [entry.model_dump(mode="json") for entry in transcript],
            "creative_questions": [question.model_dump(mode="json") for question in questions],
            "major_overrides": overrides,
            "qa_cache_hits": qa_cache_hits,
            "hitl_blockers": blockers,
            "hitl_reason": None,
            "error_code": None,
            "needs_loop": False,
            "audit": audit,
        }

    async def plan_creative_qa(self, state: ApplicationState) -> dict[str, Any]:
        at = self._node_at()
        current_ids = {str(item["field_id"]) for item in state.get("observed_fields", [])}
        planned = [PlannedFieldFill.model_validate(item) for item in state.get("planned_fills", [])]
        existing = {fill.field_id for fill in planned}
        transcript = [
            QATranscriptEntry.model_validate(item) for item in state.get("qa_transcript", [])
        ]
        human_owned = set(state.get("human_owned_field_ids", []))
        questions = [
            CreativeQuestion.model_validate(item)
            for item in state.get("creative_questions", [])
            if str(item["field_id"]) in current_ids
            and str(item["field_id"]) not in existing
            and str(item["field_id"]) not in human_owned
        ]

        track = ResumeTrack(str(state["resume_track"]))
        hint = positioning_hint(track)
        if not questions:
            audit = _audit_entries(
                state,
                "plan_creative_qa",
                at,
                questions=0,
                outcome="nothing_to_plan",
            )
            self._log(state, "plan_creative_qa", questions=0)
            return {"positioning_hint": hint, "audit": audit, "needs_loop": False}

        chunks = select_context_chunks(self._runtime.chunks, track, limit=3)
        total_tokens = int(state.get("total_tokens_used", 0))
        llm_calls = int(state.get("llm_calls", 0))
        blockers = list(state.get("hitl_blockers", []))
        answers: list[tuple[CreativeQuestion, CreativeAnswer, str]] = []

        if bool(state.get("emergency_deterministic", False)):
            response = interrupt(
                {
                    "reason": HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH.value,
                    "run_id": state.get("run_id"),
                    "job_id": state.get("job_id"),
                    "questions": [question.label for question in questions],
                }
            )
            manual = _manual_answers(response)
            if not manual:
                blockers = _append_unique(
                    blockers,
                    HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH.value,
                )
                audit = _audit_entries(
                    state,
                    "plan_creative_qa",
                    at,
                    questions=len(questions),
                    outcome="quota_manual_finish",
                )
                self._log(
                    state,
                    "plan_creative_qa",
                    questions=len(questions),
                    error_code=HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH.value,
                )
                return {
                    "emergency_deterministic": True,
                    "positioning_hint": hint,
                    "hitl_blockers": blockers,
                    "hitl_reason": HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH.value,
                    "error_code": ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED.value,
                    "needs_loop": False,
                    "audit": audit,
                }
            for question in questions:
                manual_text = _manual_answer_for(question, manual)
                if manual_text is not None:
                    answers.append(
                        (
                            question,
                            CreativeAnswer(
                                angle="user_supplied",
                                answer=manual_text,
                                cited_chunk_ids=[],
                                confidence=1.0,
                            ),
                            "user:manual",
                        )
                    )
        else:
            for index, question in enumerate(questions):
                user_prompt = build_creative_user_prompt(question, chunks)
                request = LLMRequest(
                    system_prompt=build_creative_system_prompt(track),
                    user_prompt=user_prompt,
                    task_tier=TaskTier.TIER_2_REASONING,
                    estimated_input_tokens=min(
                        6_000,
                        max(
                            1,
                            (len(build_creative_system_prompt(track)) + len(user_prompt)) // 4,
                        ),
                    ),
                    max_output_tokens=500,
                    run_id=state.get("run_id"),
                    job_id=state.get("job_id"),
                    node="plan_creative_qa",
                )
                try:
                    answer = await self._runtime.llm.complete_json(request, CreativeAnswer)
                except QuotaExhaustedError as exc:
                    response = interrupt(
                        {
                            "reason": HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH.value,
                            "detail": str(exc),
                            "run_id": state.get("run_id"),
                            "job_id": state.get("job_id"),
                            "questions": [item.label for item in questions[index:]],
                        }
                    )
                    manual = _manual_answers(response)
                    if not manual:
                        blockers = _append_unique(
                            blockers,
                            HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH.value,
                        )
                        audit = _audit_entries(
                            state,
                            "plan_creative_qa",
                            at,
                            questions=len(questions),
                            outcome="quota_exhausted",
                        )
                        self._log(
                            state,
                            "plan_creative_qa",
                            questions=len(questions),
                            error_code=HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH.value,
                        )
                        return {
                            "emergency_deterministic": True,
                            "positioning_hint": hint,
                            "hitl_blockers": blockers,
                            "hitl_reason": HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH.value,
                            "error_code": ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED.value,
                            "total_tokens_used": total_tokens,
                            "llm_calls": llm_calls,
                            "needs_loop": False,
                            "audit": audit,
                        }
                    for pending in questions[index:]:
                        manual_answer = _manual_answer_for(pending, manual)
                        if manual_answer is not None:
                            answers.append(
                                (
                                    pending,
                                    CreativeAnswer(
                                        angle="user_supplied",
                                        answer=manual_answer,
                                        cited_chunk_ids=[],
                                        confidence=1.0,
                                    ),
                                    "user:manual",
                                )
                            )
                    break
                answers.append((question, answer, "llm:creative"))
                total_tokens += request.estimated_input_tokens + request.max_output_tokens
                llm_calls += 1

        for question, answer, source in answers:
            value = answer.answer.strip()
            if not value:
                continue
            if question.control_type in {
                ControlType.SELECT.value,
                ControlType.COMBOBOX.value,
            }:
                matched = _match_option(value, question.options)
                if matched is None:
                    continue
                value = matched
            planned.append(
                PlannedFieldFill(
                    field_id=question.field_id,
                    value=value,
                    tier_used=2,
                    confidence=answer.confidence,
                    source=source,
                )
            )
            transcript.append(
                QATranscriptEntry(
                    field_label=question.label,
                    field_id=question.field_id,
                    tier_used=2,
                    retrieved_chunk_ids=list(answer.cited_chunk_ids),
                    answer=answer.answer,
                    confidence=answer.confidence,
                    cache_hit=False,
                )
            )

        audit = _audit_entries(
            state,
            "plan_creative_qa",
            at,
            questions=len(questions),
            answers=len(answers),
            tokens=total_tokens,
            llm_calls=llm_calls,
        )
        self._log(
            state,
            "plan_creative_qa",
            questions=len(questions),
            answers=len(answers),
            tokens=total_tokens,
            llm_calls=llm_calls,
        )
        return {
            "planned_fills": [fill.model_dump(mode="json") for fill in planned],
            "qa_transcript": [entry.model_dump(mode="json") for entry in transcript],
            "positioning_hint": hint,
            "total_tokens_used": total_tokens,
            "llm_calls": llm_calls,
            "hitl_blockers": blockers,
            "hitl_reason": None,
            "error_code": None,
            "needs_loop": False,
            "audit": audit,
        }

    async def safety_critic_gate(self, state: ApplicationState) -> dict[str, Any]:
        at = self._node_at()
        controls = [
            ObservedControl.model_validate(item) for item in state.get("observed_fields", [])
        ]
        resume_name = Path(str(state.get("resume_path", ""))).name
        fields = _critic_fields(controls, resume_name)
        planned = [PlannedFieldFill.model_validate(item) for item in state.get("planned_fills", [])]
        transcript = [
            QATranscriptEntry.model_validate(item) for item in state.get("qa_transcript", [])
        ]
        chunk_ids = [UUID(chunk_id) for chunk_id in state.get("selected_chunk_ids", [])]

        def _critic(current_transcript: list[QATranscriptEntry]) -> CriticReport:
            return DeterministicSafetyCritic.validate(
                vault=self._runtime.vault,
                fields=fields,
                planned_fills=planned,
                resume_text=str(state.get("resume_text", "")),
                qa_transcript=current_transcript,
                retrieved_chunk_ids=chunk_ids,
                resume_metadata={
                    "resume_track": str(state.get("resume_track", "")),
                    "resume_variant_hash": str(state.get("resume_variant_hash", "")),
                },
                domain_tag=DomainTag(str(state["domain_tag"])),
                resume_track=ResumeTrack(str(state["resume_track"])),
                checked_at=self._now(),
            )

        report = _critic(transcript)
        blockers = list(state.get("hitl_blockers", []))
        error_code: str | None = (
            ApplyErrorCode.CRITIC_VALIDATION_FAILED.value if not report.passed else None
        )
        hitl_reason: str | None = None

        low_confidence = [
            violation
            for violation in report.violations
            if violation.code is ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED
        ]
        if low_confidence:
            drafts = _low_confidence_drafts(transcript, controls)
            response = interrupt(
                {
                    "reason": HitlReason.LOW_CONFIDENCE_REVIEW.value,
                    "violations": _report_violations(report),
                    "run_id": state.get("run_id"),
                    "job_id": state.get("job_id"),
                    "field_labels": [draft["field_label"] for draft in drafts],
                    "drafts": drafts,
                }
            )
            manual = _manual_answers(response)
            if manual:
                transcript, planned = _replace_low_confidence(transcript, planned, manual, controls)
                report = _critic(transcript)
                if report.passed:
                    error_code = None
                    hitl_reason = None
                else:
                    error_code = ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED.value
                    hitl_reason = HitlReason.LOW_CONFIDENCE_REVIEW.value
            elif _approved(response):
                transcript, planned = _approve_low_confidence(transcript, planned, controls)
                report = _critic(transcript)
                if report.passed:
                    error_code = None
                    hitl_reason = None
                else:
                    error_code = ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED.value
                    hitl_reason = HitlReason.LOW_CONFIDENCE_REVIEW.value
            else:
                error_code = ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED.value
                hitl_reason = HitlReason.LOW_CONFIDENCE_REVIEW.value
            if error_code is not None:
                blockers = _append_unique(blockers, HitlReason.LOW_CONFIDENCE_REVIEW.value)

        if report.passed:
            error_code = None
            hitl_reason = None
        elif error_code is None:
            error_code = ApplyErrorCode.CRITIC_VALIDATION_FAILED.value

        audit = _audit_entries(
            state,
            "safety_critic_gate",
            at,
            passed=report.passed,
            violations=len(report.violations),
            low_confidence=len(low_confidence),
            outcome=error_code or "passed",
        )
        self._log(
            state,
            "safety_critic_gate",
            passed=report.passed,
            violations=len(report.violations),
            error_code=error_code,
        )
        return {
            "critic_report": report.model_dump(mode="json"),
            "qa_transcript": [entry.model_dump(mode="json") for entry in transcript],
            "planned_fills": [fill.model_dump(mode="json") for fill in planned],
            "hitl_blockers": blockers,
            "hitl_reason": hitl_reason,
            "error_code": error_code,
            "needs_loop": False,
            "audit": audit,
        }

    async def _apply_fill(
        self,
        actions: AtsFormActions,
        control: ObservedControl,
        fill: PlannedFieldFill,
    ) -> MutationTransition:
        if control.control_type == ControlType.SELECT.value:
            return await actions.select_option(
                control.field_id,
                _text_value(fill.value),
                guard=False,
            )
        if control.control_type == ControlType.COMBOBOX.value:
            text = _text_value(fill.value)
            return await actions.fill_combobox(
                control.field_id,
                query=text,
                option_text=text,
                guard=False,
            )
        if control.control_type in {ControlType.RADIO.value, ControlType.CHECKBOX.value}:
            checked = _expected_checked(fill.value)
            if checked is None:
                raise BrowserActionError(
                    ApplyErrorCode.ATS_SELECTOR_DRIFT,
                    f"cannot interpret checked state for {control.field_id}",
                )
            return await actions.set_checked(control.field_id, checked, guard=False)
        if control.control_type == ControlType.FILE.value:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                "file uploads must be applied through the resume path",
            )
        return await actions.fill_text(
            control.field_id,
            _text_value(fill.value),
            guard=False,
        )

    async def act_and_verify(self, state: ApplicationState) -> dict[str, Any]:
        at = self._node_at()
        actions = self._actions()
        audit = _audit_entries(state, "act_and_verify", at, outcome="started")

        try:
            snapshot = await actions.observe(guard=False)
        except BrowserActionError as exc:
            return self._act_terminal(state, exc.error_code, audit, at)

        controls = _controls(snapshot)
        control_by_id = {control.field_id: control for control in controls}
        planned = [PlannedFieldFill.model_validate(item) for item in state.get("planned_fills", [])]
        applied = list(state.get("applied_field_ids", []))
        applied_set = set(applied)
        step_count = int(state.get("step_count", 0))
        last_hash = snapshot.dom_state_hash
        repeats = 1
        error_code: str | None = state.get("error_code")
        resume_path = str(state.get("resume_path", ""))
        resume_name = Path(resume_path).name if resume_path else ""

        if error_code is None and step_count >= MAX_STEPS:
            error_code = ApplyErrorCode.ATS_SELECTOR_DRIFT.value

        if error_code is None:
            for fill in planned:
                control = control_by_id.get(fill.field_id)
                if control is None or fill.field_id in applied_set:
                    continue
                if _value_matches(control, fill, resume_name):
                    applied_set.add(fill.field_id)
                    applied.append(fill.field_id)
                    audit = _append_audit(
                        audit,
                        "act_and_verify",
                        at,
                        outcome="fill_skipped_already_applied",
                        field_id=fill.field_id,
                    )
                    continue
                if step_count >= MAX_STEPS:
                    error_code = ApplyErrorCode.ATS_SELECTOR_DRIFT.value
                    audit = _append_audit(
                        audit,
                        "act_and_verify",
                        at,
                        outcome="step_budget_exceeded",
                        step_count=step_count,
                    )
                    break
                try:
                    transition = await self._apply_fill(actions, control, fill)
                except BrowserActionError as exc:
                    error_code = exc.error_code.value
                    audit = _append_audit(
                        audit,
                        "act_and_verify",
                        at,
                        outcome="action_failed",
                        field_id=fill.field_id,
                        error_code=error_code,
                    )
                    break
                step_count += 1
                last_hash, repeats = _next_repeats(last_hash, repeats, transition.after_hash)
                applied_set.add(fill.field_id)
                applied.append(fill.field_id)
                snapshot = transition.after_snapshot
                controls = _controls(snapshot)
                control_by_id = {item.field_id: item for item in controls}
                audit = _append_audit(
                    audit,
                    "act_and_verify",
                    at,
                    outcome="filled",
                    field_id=fill.field_id,
                    step_count=step_count,
                    changed=transition.changed,
                )
                if repeats >= STALL_REPEAT_LIMIT:
                    error_code = ApplyErrorCode.ATS_SELECTOR_DRIFT.value
                    audit = _append_audit(
                        audit,
                        "act_and_verify",
                        at,
                        outcome="stall_detected",
                        hash_repeats=repeats,
                    )
                    break

        if error_code is None and resume_path:
            for control in controls:
                if control.control_type != ControlType.FILE.value:
                    continue
                if not control.is_resume_upload:
                    continue
                if control.field_id in applied_set:
                    continue
                if _value_matches(
                    control,
                    PlannedFieldFill(
                        field_id=control.field_id,
                        value=resume_path,
                        tier_used=0,
                        confidence=1.0,
                    ),
                    resume_name,
                ):
                    applied_set.add(control.field_id)
                    applied.append(control.field_id)
                    audit = _append_audit(
                        audit,
                        "act_and_verify",
                        at,
                        outcome="upload_skipped_already_applied",
                        field_id=control.field_id,
                    )
                    continue
                if step_count >= MAX_STEPS:
                    error_code = ApplyErrorCode.ATS_SELECTOR_DRIFT.value
                    break
                try:
                    transition = await actions.upload_resume(
                        control.field_id,
                        resume_path,
                        guard=False,
                    )
                except BrowserActionError as exc:
                    error_code = exc.error_code.value
                    audit = _append_audit(
                        audit,
                        "act_and_verify",
                        at,
                        outcome="upload_failed",
                        field_id=control.field_id,
                        error_code=error_code,
                    )
                    break
                step_count += 1
                last_hash, repeats = _next_repeats(last_hash, repeats, transition.after_hash)
                applied_set.add(control.field_id)
                applied.append(control.field_id)
                snapshot = transition.after_snapshot
                controls = _controls(snapshot)
                audit = _append_audit(
                    audit,
                    "act_and_verify",
                    at,
                    outcome="resume_uploaded",
                    field_id=control.field_id,
                    step_count=step_count,
                )
                if repeats >= STALL_REPEAT_LIMIT:
                    error_code = ApplyErrorCode.ATS_SELECTOR_DRIFT.value
                    break

        needs_loop = False
        if error_code is None:
            try:
                snapshot = await actions.observe(guard=False)
            except BrowserActionError as exc:
                error_code = exc.error_code.value
            else:
                before_ids = {control.field_id for control in controls}
                controls = _controls(snapshot)
                navigation = next(
                    (control for control in controls if _is_navigation_button(control)),
                    None,
                )
                if navigation is not None and step_count < MAX_STEPS:
                    try:
                        transition = await actions.click(navigation.field_id, guard=False)
                    except BrowserActionError as exc:
                        error_code = exc.error_code.value
                    else:
                        step_count += 1
                        last_hash, repeats = _next_repeats(
                            last_hash,
                            repeats,
                            transition.after_hash,
                        )
                        snapshot = transition.after_snapshot
                        controls = _controls(snapshot)
                        new_ids = {control.field_id for control in controls} - before_ids
                        needs_loop = bool(new_ids)
                        audit = _append_audit(
                            audit,
                            "act_and_verify",
                            at,
                            outcome="navigated",
                            field_id=navigation.field_id,
                            revealed=len(new_ids),
                            step_count=step_count,
                        )
                        if repeats >= STALL_REPEAT_LIMIT:
                            error_code = ApplyErrorCode.ATS_SELECTOR_DRIFT.value

        critic = state.get("critic_report")
        critic_passed = bool(critic is not None and critic.get("passed") is True)
        blockers = list(state.get("hitl_blockers", []))
        run_mode = RunMode(str(state["run_mode"]))
        submit = next((control for control in controls if _is_final_submit(control)), None)
        submitted = False
        dry_run_completed = False
        hitl_reason = state.get("hitl_reason")

        if error_code is None and needs_loop:
            audit = _append_audit(
                audit,
                "act_and_verify",
                at,
                outcome="conditional_fields_revealed",
                step_count=step_count,
            )
        elif error_code is None and submit is not None:
            if not critic_passed:
                error_code = ApplyErrorCode.CRITIC_VALIDATION_FAILED.value
                audit = _append_audit(
                    audit,
                    "act_and_verify",
                    at,
                    outcome="submit_blocked_by_critic",
                )
            elif blockers:
                error_code = ApplyErrorCode.CRITIC_VALIDATION_FAILED.value
                audit = _append_audit(
                    audit,
                    "act_and_verify",
                    at,
                    outcome="submit_blocked_by_hitl",
                    blockers=len(blockers),
                )
            elif run_mode is RunMode.DRY_RUN:
                dry_run_completed = True
                audit = _append_audit(
                    audit,
                    "act_and_verify",
                    at,
                    outcome="dry_run_submit_suppressed",
                    field_id=submit.field_id,
                )
            elif run_mode is RunMode.CO_PILOT:
                response = interrupt(
                    {
                        "reason": HitlReason.CO_PILOT_SUBMIT_APPROVAL.value,
                        "run_id": state.get("run_id"),
                        "job_id": state.get("job_id"),
                        "field_id": submit.field_id,
                        "field_label": submit.label,
                        "critic_passed": critic_passed,
                        "resume_variant_hash": state.get("resume_variant_hash"),
                        "step_count": step_count,
                    }
                )
                if _approved(response):
                    try:
                        transition = await actions.click(submit.field_id, guard=False)
                    except BrowserActionError as exc:
                        error_code = exc.error_code.value
                    else:
                        submitted = True
                        snapshot = transition.after_snapshot
                        controls = _controls(snapshot)
                        audit = _append_audit(
                            audit,
                            "act_and_verify",
                            at,
                            outcome="submitted_after_copilot_approval",
                            field_id=submit.field_id,
                        )
                if not submitted:
                    hitl_reason = "CO_PILOT_REJECTED"
                    audit = _append_audit(
                        audit,
                        "act_and_verify",
                        at,
                        outcome="copilot_rejected",
                    )
            elif run_mode is RunMode.AUTO_SUBMIT:
                try:
                    transition = await actions.click(submit.field_id, guard=False)
                except BrowserActionError as exc:
                    error_code = exc.error_code.value
                else:
                    submitted = True
                    snapshot = transition.after_snapshot
                    controls = _controls(snapshot)
                    audit = _append_audit(
                        audit,
                        "act_and_verify",
                        at,
                        outcome="auto_submitted",
                        field_id=submit.field_id,
                    )
        else:
            audit = _append_audit(
                audit,
                "act_and_verify",
                at,
                outcome="no_final_submit",
                step_count=step_count,
            )
            if error_code is None and run_mode is RunMode.DRY_RUN:
                error_code = ApplyErrorCode.ATS_SELECTOR_DRIFT.value

        screenshot_b64: str | None = None
        try:
            webp = await self._runtime.browser.capture_webp_screenshot()
        except BrowserActionError as exc:
            if error_code is None:
                error_code = exc.error_code.value
        else:
            screenshot_b64 = base64.b64encode(webp).decode("ascii")

        if error_code is not None:
            submitted = False
            needs_loop = False
        else:
            needs_loop = needs_loop and not submitted and step_count < MAX_STEPS

        self._log(
            state,
            "act_and_verify",
            step_count=step_count,
            submitted=submitted,
            error_code=error_code,
            needs_loop=needs_loop,
        )
        return {
            "observed_fields": _dump_controls(controls),
            "planned_fills": [fill.model_dump(mode="json") for fill in planned],
            "applied_field_ids": applied,
            "step_count": step_count,
            "last_dom_hash": last_hash,
            "dom_hash_repeats": repeats,
            "error_code": error_code,
            "submitted": submitted,
            "dry_run_completed": dry_run_completed,
            "needs_loop": needs_loop,
            "final_snapshot": SerializedSnapshot.from_snapshot(snapshot).model_dump(mode="json"),
            "screenshot_webp_b64": screenshot_b64,
            "hitl_reason": hitl_reason,
            "audit": audit,
        }

    def _act_terminal(
        self,
        state: ApplicationState,
        error_code: ApplyErrorCode,
        audit: list[dict[str, Any]],
        at: str,
    ) -> dict[str, Any]:
        audit = _append_audit(
            audit,
            "act_and_verify",
            at,
            outcome="snapshot_failed",
            error_code=error_code.value,
        )
        self._log(state, "act_and_verify", error_code=error_code.value)
        return {
            "error_code": error_code.value,
            "submitted": False,
            "needs_loop": False,
            "audit": audit,
        }

    async def finalize_log(self, state: ApplicationState) -> dict[str, Any]:
        at = self._node_at()
        audit = _audit_entries(state, "finalize_log", at, outcome="finalized")
        screenshot_b64 = state.get("screenshot_webp_b64")
        screenshot_bytes = (
            base64.b64decode(screenshot_b64) if isinstance(screenshot_b64, str) else b""
        )
        if not screenshot_bytes:
            try:
                screenshot_bytes = await self._runtime.browser.capture_webp_screenshot()
            except BrowserActionError:
                screenshot_bytes = b""
            if screenshot_bytes:
                screenshot_b64 = base64.b64encode(screenshot_bytes).decode("ascii")

        artifact_dir = Path(self._runtime.artifact_dir)
        screenshot_dir = (
            Path(self._runtime.screenshot_dir)
            if self._runtime.screenshot_dir is not None
            else artifact_dir
        )
        run_id = str(state["run_id"])
        screenshot_path = screenshot_dir / f"{run_id}_final.webp"
        artifact_path = artifact_dir / f"{run_id}_audit.json"
        if screenshot_bytes:
            await asyncio.to_thread(_write_bytes, screenshot_path, screenshot_bytes)

        artifact = {
            "run_id": run_id,
            "job_id": state.get("job_id"),
            "thread_id": state.get("thread_id"),
            "run_mode": state.get("run_mode"),
            "ats_provider": state.get("ats_provider"),
            "resume_track": state.get("resume_track"),
            "resume_variant_hash": state.get("resume_variant_hash"),
            "submitted": bool(state.get("submitted", False)),
            "dry_run_completed": bool(state.get("dry_run_completed", False)),
            "error_code": state.get("error_code"),
            "critic_report": state.get("critic_report"),
            "qa_transcript": state.get("qa_transcript", []),
            "planned_fills": state.get("planned_fills", []),
            "observed_fields": state.get("observed_fields", []),
            "audit": audit,
            "screenshot_sha256": (
                hashlib.sha256(screenshot_bytes).hexdigest() if screenshot_bytes else None
            ),
            "screenshot_bytes": len(screenshot_bytes),
        }
        artifact_json = json.dumps(
            artifact,
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
        )
        await asyncio.to_thread(_write_text, artifact_path, artifact_json)

        critic = state.get("critic_report")
        trace_record: dict[str, Any] = {
            "run_id": run_id,
            "job_id": state.get("job_id"),
            "thread_id": state.get("thread_id"),
            "node": "finalize_log",
            "at": at,
            "run_mode": state.get("run_mode"),
            "ats_provider": state.get("ats_provider"),
            "resume_track": state.get("resume_track"),
            "resume_variant_hash": state.get("resume_variant_hash"),
            "submitted": bool(state.get("submitted", False)),
            "dry_run_completed": bool(state.get("dry_run_completed", False)),
            "error_code": state.get("error_code"),
            "critic_passed": bool(critic is not None and critic.get("passed") is True),
            "step_count": int(state.get("step_count", 0)),
            "tokens": int(state.get("total_tokens_used", 0)),
            "llm_calls": int(state.get("llm_calls", 0)),
            "qa_entries": len(state.get("qa_transcript", [])),
            "qa_cache_hits": int(state.get("qa_cache_hits", 0)),
            "screenshot_bytes": len(screenshot_bytes),
        }
        await self._runtime.trace_sink.write(trace_record)

        self._log(
            state,
            "finalize_log",
            submitted=trace_record["submitted"],
            error_code=state.get("error_code"),
            tokens=trace_record["tokens"],
        )
        return {
            "audit": audit,
            "completed": True,
            "needs_loop": False,
            "screenshot_webp_b64": screenshot_b64,
            "final_snapshot": state.get("final_snapshot"),
        }


def _route_after_preflight(state: ApplicationState) -> str:
    return "finalize_log" if state.get("error_code") else "observe_and_prune"


def _route_after_observe(state: ApplicationState) -> str:
    return "finalize_log" if state.get("error_code") else "tier0_deterministic_fill"


def _route_after_tier0(state: ApplicationState) -> str:
    return "finalize_log" if state.get("error_code") else "plan_creative_qa"


def _route_after_plan(state: ApplicationState) -> str:
    return "finalize_log" if state.get("error_code") else "safety_critic_gate"


def _route_after_act(state: ApplicationState) -> str:
    return "observe_and_prune" if state.get("needs_loop") else "finalize_log"


def build_application_graph(
    runtime: AgentRuntime,
    *,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> CompiledStateGraph[ApplicationState, None, ApplicationState, ApplicationState]:
    """Compile the six-node graph with an injected checkpoint saver."""
    configure_strict_msgpack()
    saver = checkpointer if checkpointer is not None else build_unit_checkpointer()
    nodes = _ApplicationNodes(runtime)

    builder: StateGraph[ApplicationState, None, ApplicationState, ApplicationState] = StateGraph(
        ApplicationState
    )
    builder.add_node("preflight_and_tailor", nodes.preflight_and_tailor)
    builder.add_node("observe_and_prune", nodes.observe_and_prune)
    builder.add_node("tier0_deterministic_fill", nodes.tier0_deterministic_fill)
    builder.add_node("plan_creative_qa", nodes.plan_creative_qa)
    builder.add_node("safety_critic_gate", nodes.safety_critic_gate)
    builder.add_node("act_and_verify", nodes.act_and_verify)
    builder.add_node("finalize_log", nodes.finalize_log)

    builder.add_edge(START, "preflight_and_tailor")
    builder.add_conditional_edges("preflight_and_tailor", _route_after_preflight)
    builder.add_conditional_edges("observe_and_prune", _route_after_observe)
    builder.add_conditional_edges("tier0_deterministic_fill", _route_after_tier0)
    builder.add_conditional_edges("plan_creative_qa", _route_after_plan)
    builder.add_edge("safety_critic_gate", "act_and_verify")
    builder.add_conditional_edges("act_and_verify", _route_after_act)
    builder.add_edge("finalize_log", END)

    return cast(
        "CompiledStateGraph[ApplicationState, None, ApplicationState, ApplicationState]",
        builder.compile(checkpointer=saver),
    )


class ApplicationAgent:
    """Typed start/resume facade around one compiled graph and checkpointer."""

    def __init__(
        self,
        runtime: AgentRuntime,
        *,
        checkpointer: BaseCheckpointSaver[Any] | None = None,
    ) -> None:
        configure_strict_msgpack()
        self._checkpointer = checkpointer if checkpointer is not None else build_unit_checkpointer()
        self._graph = build_application_graph(runtime, checkpointer=self._checkpointer)

    async def start(self, state: dict[str, Any]) -> AgentRunResult:
        normalized = validate_application_state(state)
        raw = await self._graph.ainvoke(
            normalized,
            config=_thread_config(normalized["thread_id"]),
        )
        return _run_result(cast("dict[str, Any]", raw))

    async def resume(self, thread_id: str, value: Any) -> AgentRunResult:
        raw = await self._graph.ainvoke(
            Command(resume=value),
            config=_thread_config(thread_id),
        )
        return _run_result(cast("dict[str, Any]", raw))
