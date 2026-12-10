"""Pure deterministic pre-submit safety critic.

The critic never calls an LLM, network, database, browser, filesystem, or clock.
It validates the planned submission against the user vault and retrieved context.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from apply_os.domain.models import (
    ApplyErrorCode,
    CriticReport,
    CriticViolation,
    DomainTag,
    FormFieldSnapshot,
    PlannedFieldFill,
    QATranscriptEntry,
    ResumeTrack,
    UserVaultModel,
)
from apply_os.domain.tier0_mapper import (
    classify_field,
    normalize_text,
    parse_boolean,
    resolve_major_dropdown,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime
    from uuid import UUID

__all__ = ["DeterministicSafetyCritic"]

_WORD_LIMIT_RE = re.compile(r"(\d+)\s+words?\b", re.IGNORECASE)
_IDENTITY_KINDS = frozenset(
    {
        "email",
        "phone",
        "cgpa",
        "expected_graduation_year",
        "requires_sponsorship",
        "linkedin",
        "github",
        "portfolio",
    }
)
_LINK_KINDS = frozenset({"linkedin", "github", "portfolio"})
_STUDENT_KINDS = frozenset({"is_current_student", "available_for_full_time_now"})
_LOW_CONFIDENCE_THRESHOLD = 0.85


def _stringify(value: str | bool | list[str]) -> str:
    if isinstance(value, list):
        return ", ".join(value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return value


def _is_empty(value: str | bool | list[str] | None) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, list):
        return not value
    return False


def _word_limit(field: FormFieldSnapshot) -> int | None:
    match = _WORD_LIMIT_RE.search(f"{field.label} {field.placeholder or ''}")
    return int(match.group(1)) if match is not None else None


def _violation(
    rule: str,
    message: str,
    *,
    code: ApplyErrorCode = ApplyErrorCode.CRITIC_VALIDATION_FAILED,
    field_label: str | None = None,
) -> CriticViolation:
    return CriticViolation(rule=rule, message=message, code=code, field_label=field_label)


class DeterministicSafetyCritic:
    """Validate every submission against the six hard security invariants."""

    @classmethod
    def validate(
        cls,
        vault: UserVaultModel,
        fields: list[FormFieldSnapshot],
        planned_fills: list[PlannedFieldFill],
        resume_text: str = "",
        qa_transcript: list[QATranscriptEntry] | None = None,
        retrieved_chunk_ids: Sequence[UUID] | None = None,
        resume_metadata: dict[str, str] | None = None,
        domain_tag: DomainTag | None = None,
        resume_track: ResumeTrack | None = None,
        checked_at: datetime | None = None,
    ) -> CriticReport:
        profile = vault.profile_json
        fills_by_id = {fill.field_id: fill for fill in planned_fills}
        violations: list[CriticViolation] = []

        violations.extend(cls._check_required_fields(fields, fills_by_id))
        violations.extend(cls._check_identity_fields(fields, fills_by_id, vault))
        violations.extend(cls._check_student_status(fields, fills_by_id, vault))
        violations.extend(cls._check_major_dropdown(fields, fills_by_id, vault, domain_tag))
        violations.extend(
            cls._check_legal_degree_title(profile.degree_legal_title, resume_text, resume_metadata)
        )
        violations.extend(cls._check_qa_grounding(qa_transcript, retrieved_chunk_ids))

        return CriticReport(
            passed=not violations,
            violations=violations,
            checked_at=checked_at,
            resume_track=resume_track,
        )

    @staticmethod
    def _check_required_fields(
        fields: list[FormFieldSnapshot],
        fills_by_id: dict[str, PlannedFieldFill],
    ) -> list[CriticViolation]:
        violations: list[CriticViolation] = []
        for field in fields:
            if not field.required or field.disabled:
                continue

            fill = fills_by_id.get(field.field_id)
            value = fill.value if fill is not None else field.current_value
            if _is_empty(value):
                violations.append(
                    _violation(
                        "required_field_non_empty",
                        "Required field is empty",
                        field_label=field.label,
                    )
                )
                continue

            rendered = _stringify(value) if value is not None else ""
            if field.max_length is not None and len(rendered) > field.max_length:
                violations.append(
                    _violation(
                        "required_field_max_length",
                        f"Value exceeds max_length={field.max_length}",
                        field_label=field.label,
                    )
                )
                continue

            word_limit = _word_limit(field)
            if word_limit is not None and len(rendered.split()) > word_limit:
                violations.append(
                    _violation(
                        "required_field_word_limit",
                        f"Value exceeds the {word_limit}-word limit",
                        field_label=field.label,
                    )
                )
        return violations

    @staticmethod
    def _check_identity_fields(
        fields: list[FormFieldSnapshot],
        fills_by_id: dict[str, PlannedFieldFill],
        vault: UserVaultModel,
    ) -> list[CriticViolation]:
        violations: list[CriticViolation] = []

        for field in fields:
            fill = fills_by_id.get(field.field_id)
            if fill is None:
                continue
            kind = classify_field(field.label, field.placeholder)
            if kind not in _IDENTITY_KINDS:
                continue

            if not _identity_matches(kind, fill.value, vault):
                violations.append(
                    _violation(
                        "identity_verbatim",
                        f"{field.label} deviates from user_vault",
                        field_label=field.label,
                    )
                )
        return violations

    @staticmethod
    def _check_student_status(
        fields: list[FormFieldSnapshot],
        fills_by_id: dict[str, PlannedFieldFill],
        vault: UserVaultModel,
    ) -> list[CriticViolation]:
        profile = vault.profile_json
        violations: list[CriticViolation] = []

        for field in fields:
            fill = fills_by_id.get(field.field_id)
            if fill is None:
                continue
            kind = classify_field(field.label, field.placeholder)
            if kind not in _STUDENT_KINDS:
                continue

            expected = getattr(profile, kind)
            actual = parse_boolean(fill.value)
            if actual is None or actual != expected:
                violations.append(
                    _violation(
                        "student_full_time_consistency",
                        f"{field.label} contradicts user_vault.profile_json",
                        field_label=field.label,
                    )
                )
        return violations

    @staticmethod
    def _check_major_dropdown(
        fields: list[FormFieldSnapshot],
        fills_by_id: dict[str, PlannedFieldFill],
        vault: UserVaultModel,
        domain_tag: DomainTag | None,
    ) -> list[CriticViolation]:
        violations: list[CriticViolation] = []
        resolved_domain = domain_tag or DomainTag.SWE_GENERAL

        for field in fields:
            fill = fills_by_id.get(field.field_id)
            if fill is None or not field.options:
                continue
            if classify_field(field.label, field.placeholder) != "major":
                continue
            if normalize_text(_stringify(fill.value)) != "other":
                continue

            resolution = resolve_major_dropdown(field.options, vault.profile_json, resolved_domain)
            if resolution.selected_option is not None:
                violations.append(
                    _violation(
                        "major_dropdown_other",
                        "Constrained major dropdown was set to Other despite a valid option",
                        field_label=field.label,
                    )
                )
        return violations

    @staticmethod
    def _check_legal_degree_title(
        degree_legal_title: str,
        resume_text: str,
        resume_metadata: dict[str, str] | None,
    ) -> list[CriticViolation]:
        metadata_text = "\n".join((resume_metadata or {}).values())
        if degree_legal_title in resume_text or degree_legal_title in metadata_text:
            return []
        return [
            _violation(
                "legal_degree_title",
                "Compiled resume text/metadata omits the legal degree title verbatim",
            )
        ]

    @staticmethod
    def _check_qa_grounding(
        qa_transcript: list[QATranscriptEntry] | None,
        retrieved_chunk_ids: Sequence[UUID] | None,
    ) -> list[CriticViolation]:
        grounded = set(retrieved_chunk_ids or ())
        violations: list[CriticViolation] = []

        for entry in qa_transcript or []:
            if any(chunk_id not in grounded for chunk_id in entry.retrieved_chunk_ids):
                violations.append(
                    _violation(
                        "qa_chunk_grounding",
                        "Creative answer cites a chunk outside the retrieved RAG context",
                        field_label=entry.field_label,
                    )
                )
            if entry.confidence < _LOW_CONFIDENCE_THRESHOLD:
                violations.append(
                    _violation(
                        "qa_low_confidence",
                        f"Creative answer confidence is below {_LOW_CONFIDENCE_THRESHOLD}",
                        code=ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED,
                        field_label=entry.field_label,
                    )
                )
        return violations


def _identity_matches(
    kind: str,
    value: str | bool | list[str],
    vault: UserVaultModel,
) -> bool:
    rendered = _stringify(value).strip()

    if kind == "email":
        return rendered == vault.email.strip()
    if kind == "phone":
        return rendered == vault.phone.strip()
    if kind == "cgpa":
        try:
            return float(rendered) == vault.profile_json.cgpa
        except ValueError:
            return False
    if kind == "expected_graduation_year":
        try:
            return int(rendered) == vault.profile_json.expected_graduation_year
        except ValueError:
            return False
    if kind == "requires_sponsorship":
        actual = parse_boolean(value)
        return actual is not None and actual == vault.profile_json.requires_sponsorship
    if kind in _LINK_KINDS:
        expected = getattr(vault.profile_json.links, kind)
        return expected is not None and rendered == expected.strip()
    return False
