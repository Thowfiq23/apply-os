"""Deterministic Tier-0 form mapping with a constrained-major dropdown resolver.

Every value comes from ``user_vault`` or explicit constants. No I/O or LLM calls.
"""

from __future__ import annotations

import re

from pydantic import Field

from apply_os.domain.models import (
    ApplyErrorCode,
    ApplyErrorCodeValue,
    DomainTag,
    FormFieldSnapshot,
    PlannedFieldFill,
    ProfileJson,
    StrictModel,
    UserVaultModel,
)

__all__ = [
    "HitlTrigger",
    "MajorDropdownResolution",
    "Tier0MappingResult",
    "classify_field",
    "map_tier0_fields",
    "normalize_text",
    "parse_boolean",
    "resolve_major_dropdown",
]

_PUNCTUATION_RE = re.compile(r"[^a-z0-9]+")
_STOPWORDS = frozenset({"a", "an", "and", "for", "in", "of", "the", "to"})


class HitlTrigger(StrictModel):
    field_id: str
    field_label: str
    error_code: ApplyErrorCodeValue
    message: str


class MajorDropdownResolution(StrictModel):
    selected_option: str | None = None
    error_code: ApplyErrorCodeValue | None = None
    message: str | None = None


class Tier0MappingResult(StrictModel):
    planned_fills: list[PlannedFieldFill] = Field(default_factory=list)
    unresolved_fields: list[FormFieldSnapshot] = Field(default_factory=list)
    hitl_triggers: list[HitlTrigger] = Field(default_factory=list)


def normalize_text(value: str) -> str:
    """Lowercase, normalize ampersands, strip punctuation, and collapse whitespace."""
    lowered = value.casefold().replace("&", " and ")
    return " ".join(_PUNCTUATION_RE.sub(" ", lowered).split())


def _meaningful_tokens(value: str) -> set[str]:
    return {token for token in normalize_text(value).split() if token not in _STOPWORDS}


def _matches_priority(option: str, priority: str) -> bool:
    option_tokens = _meaningful_tokens(option)
    priority_tokens = _meaningful_tokens(priority)
    return bool(priority_tokens) and priority_tokens <= option_tokens


def priority_options_for_domain(profile: ProfileJson, domain_tag: DomainTag) -> list[str]:
    priority = profile.major_dropdown_priority
    if domain_tag in {DomainTag.AI_ML_AGENTIC, DomainTag.DATA_ENGINEERING}:
        return list(priority.ai_data)
    return list(priority.cse_swe)


def resolve_major_dropdown(
    options: list[str],
    profile: ProfileJson,
    domain_tag: DomainTag,
) -> MajorDropdownResolution:
    """Resolve a closed major dropdown without ever guessing or selecting "Other"."""
    choices = [(option, normalize_text(option)) for option in options if option.strip()]
    if not choices:
        return MajorDropdownResolution(
            error_code=ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED,
            message="Major dropdown has no options",
        )

    degree_title = normalize_text(profile.degree_legal_title)
    for option, normalized in choices:
        if normalized == degree_title:
            return MajorDropdownResolution(selected_option=option)

    priorities = priority_options_for_domain(profile, domain_tag)
    for priority in priorities:
        normalized_priority = normalize_text(priority)
        for option, normalized in choices:
            if normalized == normalized_priority:
                return MajorDropdownResolution(selected_option=option)

    for priority in priorities:
        for option, _normalized in choices:
            if _matches_priority(option, priority):
                return MajorDropdownResolution(selected_option=option)

    return MajorDropdownResolution(
        error_code=ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED,
        message="No major_dropdown_priority option matched the observed dropdown options",
    )


def parse_boolean(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = normalize_text(value)
        if normalized in {"yes", "y", "true", "1", "checked", "on"}:
            return True
        if normalized in {"no", "n", "false", "0", "unchecked", "off"}:
            return False
    return None


_COUNTRY_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "united states",
        ("united states of america", "united states", "usa", "u s a", "u s", "us"),
    ),
    ("united kingdom", ("united kingdom", "great britain", "britain", "uk", "u k")),
    ("india", ("india",)),
    ("canada", ("canada",)),
    ("australia", ("australia",)),
    ("germany", ("germany",)),
    ("singapore", ("singapore",)),
    ("united arab emirates", ("united arab emirates", "uae", "u a e")),
)


def _detect_country(normalized_text: str) -> str | None:
    for canonical, aliases in _COUNTRY_ALIASES:
        if any(re.search(rf"\b{re.escape(alias)}\b", normalized_text) for alias in aliases):
            return canonical
    return None


def _canonical_country(value: str) -> str | None:
    return _detect_country(normalize_text(value))


_LABEL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("requires_sponsorship", re.compile(r"\bsponsor")),
    (
        "work_authorization",
        re.compile(
            r"authori[sz]ed\s+to\s+work|work\s+authori[sz]ation|"
            r"legally\s+(?:authori[sz]ed|eligible)\s+to\s+work|"
            r"eligib(?:le|ility)\s+to\s+work|right\s+to\s+work"
        ),
    ),
    (
        "available_for_full_time_now",
        re.compile(
            r"full\s*time[^.]{0,60}(?:availab|start|join|employ)|"
            r"(?:availab|start|join|employ)[^.]{0,60}full\s*time|"
            r"immediate\s+joiner"
        ),
    ),
    (
        "is_current_student",
        re.compile(
            r"current(?:ly)?\s+(?:pursuing|enrolled|a\s+student)|"
            r"pursuing\s+(?:a\s+)?(?:bachelor|degree|undergrad)|"
            r"student\s+status|currently\s+a\s+student|are\s+you\s+a\s+student"
        ),
    ),
    (
        "expected_graduation_year",
        re.compile(
            r"expected\s+graduation|graduation\s+(?:year|date)|"
            r"year\s+of\s+graduation|expected\s+to\s+graduate|class\s+of"
        ),
    ),
    ("cgpa", re.compile(r"\bcgpa\b|\bgpa\b|grade\s+point\s+average")),
    ("notice_period", re.compile(r"notice\s+period|joining\s+time|time\s+to\s+join")),
    ("first_name", re.compile(r"first\s+name|given\s+name|forename")),
    ("last_name", re.compile(r"last\s+name|family\s+name|surname")),
    ("full_name", re.compile(r"^(?:full|legal)\s+name$|^name$|your\s+name")),
    ("email", re.compile(r"\be\s*mail\b|\bemail\b")),
    ("phone", re.compile(r"\bphone\b|\bmobile\b|telephone|contact\s+number|\bcell\b")),
    ("linkedin", re.compile(r"linkedin")),
    ("github", re.compile(r"github")),
    ("portfolio", re.compile(r"portfolio|personal\s+website|\bwebsite\b|web\s+site")),
    ("country", re.compile(r"\bcountry\b|\bnation\b")),
    ("city", re.compile(r"\bcity\b|current\s+location|\blocation\b")),
    (
        "institution",
        re.compile(r"university|college|institute|institution|school"),
    ),
    (
        "major",
        re.compile(r"\bmajor\b|field\s+of\s+study|speciali[sz]ation|discipline|branch"),
    ),
    ("degree", re.compile(r"\bdegree\b|qualification")),
)


def classify_field(label: str, placeholder: str | None = None) -> str | None:
    """Map a human-readable field label to a deterministic vault-backed key."""
    text = normalize_text(f"{label} {placeholder or ''}")
    for kind, pattern in _LABEL_RULES:
        if pattern.search(text):
            return kind
    return None


def _yes_no_value(field: FormFieldSnapshot, answer: bool) -> str | bool:
    if field.field_type.casefold() == "checkbox":
        return answer
    for option in field.options:
        normalized = normalize_text(option)
        if answer and normalized in {"yes", "y", "true", "1", "checked"}:
            return option
        if not answer and normalized in {"no", "n", "false", "0", "unchecked"}:
            return option
    return "Yes" if answer else "No"


def _notice_period_value(field: FormFieldSnapshot, days: int) -> str | None:
    if field.options:
        for option in field.options:
            normalized = normalize_text(option)
            if days == 0 and re.search(r"\b(?:immediate|now)\b", normalized):
                return option
            if re.search(rf"\b{days}\b", normalized):
                return option
        return None
    return "Immediate" if days == 0 else str(days)


def _work_authorization_value(field: FormFieldSnapshot, profile: ProfileJson) -> str | bool:
    text = normalize_text(f"{field.label} {field.placeholder or ''}")
    mentioned_country = _detect_country(text)
    if mentioned_country is not None:
        authorized = {
            _canonical_country(country) or normalize_text(country)
            for country in profile.work_authorized_countries
        }
        return _yes_no_value(field, mentioned_country in authorized)

    return _yes_no_value(field, not profile.requires_sponsorship)


def _split_full_name(full_name: str) -> tuple[str, str | None]:
    parts = full_name.strip().split()
    if not parts:
        return "", None
    if len(parts) == 1:
        return parts[0], None
    return parts[0], parts[-1]


def _value_for_kind(
    kind: str,
    field: FormFieldSnapshot,
    vault: UserVaultModel,
) -> str | bool | None:
    profile = vault.profile_json
    links = profile.links

    if kind == "first_name":
        first, _last = _split_full_name(vault.full_name)
        return first or None
    if kind == "last_name":
        _first, last = _split_full_name(vault.full_name)
        return last
    if kind == "full_name":
        return vault.full_name.strip() or None
    if kind == "email":
        return vault.email.strip() or None
    if kind == "phone":
        return vault.phone.strip() or None
    if kind == "city":
        return vault.location_city.strip() or None
    if kind == "country":
        return vault.location_country.strip() or None
    if kind == "linkedin":
        return links.linkedin
    if kind == "github":
        return links.github
    if kind == "portfolio":
        return links.portfolio
    if kind == "institution":
        return profile.institution.strip() or None
    if kind == "degree":
        return profile.degree_legal_title.strip() or None
    if kind == "major":
        return profile.degree_legal_title.strip() or None
    if kind == "cgpa":
        return f"{profile.cgpa:g}"
    if kind == "expected_graduation_year":
        return str(profile.expected_graduation_year)
    if kind == "notice_period":
        return _notice_period_value(field, profile.notice_period_days)
    if kind == "is_current_student":
        return _yes_no_value(field, profile.is_current_student)
    if kind == "available_for_full_time_now":
        return _yes_no_value(field, profile.available_for_full_time_now)
    if kind == "requires_sponsorship":
        return _yes_no_value(field, profile.requires_sponsorship)
    if kind == "work_authorization":
        return _work_authorization_value(field, profile)
    return None


def map_tier0_fields(
    fields: list[FormFieldSnapshot],
    vault: UserVaultModel,
    domain_tag: DomainTag,
) -> Tier0MappingResult:
    """Plan deterministic Tier-0 fills and surface every unresolved field."""
    result = Tier0MappingResult()

    for field in fields:
        if field.disabled:
            result.unresolved_fields.append(field)
            continue

        kind = classify_field(field.label, field.placeholder)
        if kind is None:
            result.unresolved_fields.append(field)
            continue

        if kind == "major" and field.options:
            resolution = resolve_major_dropdown(field.options, vault.profile_json, domain_tag)
            if resolution.selected_option is None:
                result.unresolved_fields.append(field)
                result.hitl_triggers.append(
                    HitlTrigger(
                        field_id=field.field_id,
                        field_label=field.label,
                        error_code=(
                            resolution.error_code or ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED
                        ),
                        message=(resolution.message or "No major_dropdown_priority option matched"),
                    )
                )
                continue
            value: str | bool | None = resolution.selected_option
        else:
            value = _value_for_kind(kind, field, vault)

        if value is None:
            result.unresolved_fields.append(field)
            continue

        result.planned_fills.append(
            PlannedFieldFill(
                field_id=field.field_id,
                value=value,
                tier_used=0,
                confidence=1.0,
                source=f"user_vault:{kind}",
            )
        )

    return result
