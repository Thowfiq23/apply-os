"""Pure CSE-allied hard-constraint filtering for discovered jobs.

No network, database, browser, filesystem, or clock access is permitted here.
Every decision is a deterministic function of the job record and user vault.
"""

from __future__ import annotations

import re

from apply_os.domain.models import (
    ApplyErrorCode,
    ApplyErrorCodeValue,
    JobRecordModel,
    StrictModel,
    UserVaultModel,
)

__all__ = ["HardFilterResult", "evaluate_hard_filters"]

_COMPUTING_RE = re.compile(
    r"\b(?:computer\s+science|cse|cs|information\s+technology|data\s+science|"
    r"artificial\s+intelligence|machine\s+learning|software\s+engineering|"
    r"allied|related\s+(?:engineering|field|discipline)|"
    r"quantitative\s+(?:field|discipline|background)|circuit\s+branches?|ece|"
    r"electrical\s+and\s+computer)\b",
    re.IGNORECASE,
)
_COMPUTING_UPPER_RE = re.compile(r"\bIT\b")

_NON_COMPUTING = (
    r"(?:mechanical|civil|chemical|electrical|electronics|instrumentation|"
    r"metallurgical|aerospace|automobile|production|industrial)"
)
_NON_COMPUTING_DEGREE_RE = re.compile(
    rf"\b(?:only|degree\s+in|bachelor(?:'s)?\s+(?:in|of)|b\.?\s?tech\s+(?:in|of)|"
    rf"b\.?\s?e\.?\s+(?:in|of))\s+{_NON_COMPUTING}\b"
    rf"|\b{_NON_COMPUTING}(?:\s*(?:/|,|or|and)\s*{_NON_COMPUTING})*"
    rf"\s+(?:engineering\s+)?(?:only|degree\s+only|branch\s+only)\b",
    re.IGNORECASE,
)

_ADVANCED_LOCK_RE = re.compile(
    r"\b(?:ph\.?\s?d\.?|doctorate|doctoral\s+degree)\b[^.\n;]{0,80}?"
    r"\b(?:required|mandatory|only|must)\b"
    r"|\bmaster'?s?\s+(?:degree|qualification)\b[^.\n;]{0,80}?"
    r"\b(?:required|mandatory|only|must)\b",
    re.IGNORECASE,
)
_BACHELOR_PATH_RE = re.compile(
    r"\b(?:bachelor'?s?|b\.?\s?tech|b\.?\s?e\.?|undergraduate|bsc|b\.?sc)\b",
    re.IGNORECASE,
)
_PREFERRED_RE = re.compile(
    r"\b(?:preferred|desired|a\s+plus|not\s+(?:required|mandatory))\b",
    re.IGNORECASE,
)
_MANDATORY_RE = re.compile(r"\b(?:required|mandatory|only|must|minimum)\b", re.IGNORECASE)
_CLAUSE_SEPARATOR_RE = re.compile(r"[,;:\n.!?]")

_YOE_RANGE_RE = re.compile(
    r"(?<![\d.])(\d{1,2})\s*(?:-|\u2013|\u2014|to)\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)
_YOE_PLUS_RE = re.compile(r"(?<![\d.])(\d{1,2})\s*\+\s*(?:years?|yrs?)\b", re.IGNORECASE)
_YOE_MIN_RE = re.compile(
    r"\b(?:minimum(?:\s+of)?|min\.?|at\s+least|requires?|"
    r"required(?:\s+minimum)?)\s*(?:of\s+)?(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)
_NON_MINIMUM_PREFIX_RE = re.compile(
    r"(?:up\s+to|no\s+more\s+than|less\s+than|under|maximum|max)\s*$",
    re.IGNORECASE,
)
_INTERNSHIP_RE = re.compile(r"\bintern(?:ship|ships|s)?\b", re.IGNORECASE)

_CITIZENSHIP_RE = re.compile(
    r"\bcitizenship\s+(?:is\s+)?(?:required|mandatory|only)\b"
    r"|\bmust\s+be\s+(?:an?\s+)?(?:[a-z0-9.\s]{0,30}?)\s*citizen\b"
    r"|\bcitizens?\s+only\b",
    re.IGNORECASE,
)
_CLEARANCE_RE = re.compile(
    r"\b(?:active\s+)?security\s+clearance\b"
    r"|\bclearance\s+(?:is\s+)?(?:required|mandatory)\b",
    re.IGNORECASE,
)

_COUNTRY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "united states",
        re.compile(r"\bUnited\s+States(?:\s+of\s+America)?\b|\bUSA\b|\bU\.S\.A?\.?\b|\bUS\b"),
    ),
    (
        "united kingdom",
        re.compile(r"\bUnited\s+Kingdom\b|\bUK\b|\bU\.K\.\b|\bBritain\b|\bGreat\s+Britain\b"),
    ),
    ("india", re.compile(r"\bIndia(?:n)?\b", re.IGNORECASE)),
    ("canada", re.compile(r"\bCanada(?:ian)?\b", re.IGNORECASE)),
    ("australia", re.compile(r"\bAustralia(?:n)?\b", re.IGNORECASE)),
    ("germany", re.compile(r"\bGermany\b|\bGerman\b", re.IGNORECASE)),
    ("singapore", re.compile(r"\bSingapore\b", re.IGNORECASE)),
    (
        "united arab emirates",
        re.compile(r"\bUnited\s+Arab\s+Emirates\b|\bUAE\b|\bU\.A\.E\.\b", re.IGNORECASE),
    ),
)

_LPA_UNIT = r"(?:lpa|lakhs?(?:\s+per\s+annum)?|lacs?(?:\s+per\s+annum)?)"
_LPA_AMOUNT = rf"(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d+)?)\s*{_LPA_UNIT}\b"
_CTC_RANGE_RE = re.compile(
    rf"(\d+(?:\.\d+)?)\s*(?:-|\u2013|\u2014|to)\s*(\d+(?:\.\d+)?)\s*{_LPA_UNIT}\b",
    re.IGNORECASE,
)
_CTC_CEILING_RE = re.compile(
    rf"\b(?:up\s+to|max(?:imum)?|not\s+more\s+than)\b[^.\n;]{{0,20}}?{_LPA_AMOUNT}",
    re.IGNORECASE,
)
_CTC_FIXED_RE = re.compile(
    rf"\b(?:ctc|salary|compensation|package|budget)\b[^.\n;]{{0,25}}?{_LPA_AMOUNT}",
    re.IGNORECASE,
)
_CTC_POSTFIX_MAX_RE = re.compile(
    rf"(\d+(?:\.\d+)?)\s*{_LPA_UNIT}\b\s*(?:max(?:imum)?|ctc\s+max|fixed)",
    re.IGNORECASE,
)

_SENTENCE_BOUNDARY_RE = re.compile(r"(?:[.!?;](?=\s|$)|\n)")
_COMPANY_SEPARATOR_RE = re.compile(r"[^a-z0-9]+")


class HardFilterResult(StrictModel):
    """Structured outcome of the pure pre-LLM hard filter."""

    passed: bool
    reason: str | None = None
    error_code: ApplyErrorCodeValue | None = None


def _reject(reason: str) -> HardFilterResult:
    return HardFilterResult(
        passed=False,
        reason=reason,
        error_code=ApplyErrorCode.HARD_FILTER_DISQUALIFIED,
    )


def _company_tokens(value: str) -> set[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", value)
    return {token for token in _COMPANY_SEPARATOR_RE.split(spaced.casefold()) if token}


def _is_blocked_company(company: str, blocked_companies: list[str]) -> str | None:
    company_tokens = _company_tokens(company)
    for blocked in blocked_companies:
        blocked_tokens = _company_tokens(blocked)
        if blocked_tokens and blocked_tokens <= company_tokens:
            return blocked
    return None


def _sentence_for(text: str, index: int) -> str:
    start = 0
    for boundary in _SENTENCE_BOUNDARY_RE.finditer(text, 0, index):
        start = boundary.end()
    end_match = _SENTENCE_BOUNDARY_RE.search(text, index)
    end = end_match.start() if end_match is not None else len(text)
    return text[start:end]


def _has_computing_equivalent(text: str) -> bool:
    return bool(_COMPUTING_RE.search(text) or _COMPUTING_UPPER_RE.search(text))


def _has_non_computing_only_requirement(text: str) -> bool:
    return any(
        not _has_computing_equivalent(_sentence_for(text, match.start()))
        for match in _NON_COMPUTING_DEGREE_RE.finditer(text)
    )


def _has_mandatory_advanced_degree(text: str, rejected_patterns: list[str]) -> bool:
    for match in _ADVANCED_LOCK_RE.finditer(text):
        if _advanced_requirement_is_waived(text, match.start(), match.end()):
            continue
        return True

    for raw_pattern in rejected_patterns:
        try:
            pattern = re.compile(raw_pattern, re.IGNORECASE)
        except re.error:
            pattern = re.compile(re.escape(raw_pattern), re.IGNORECASE)
        for match in pattern.finditer(text):
            if _advanced_requirement_is_waived(text, match.start(), match.end()):
                continue
            if _MANDATORY_RE.search(_clause_for(text, match.start())) or _MANDATORY_RE.search(
                raw_pattern
            ):
                return True
    return False


def _clause_for(text: str, index: int) -> str:
    """Return the comma/semicolon/sentence clause containing ``index``."""
    start = 0
    for separator in _CLAUSE_SEPARATOR_RE.finditer(text, 0, index):
        start = separator.end()
    end_match = _CLAUSE_SEPARATOR_RE.search(text, index)
    end = end_match.start() if end_match is not None else len(text)
    return text[start:end]


def _advanced_requirement_is_waived(text: str, start: int, end: int) -> bool:
    """True only when this requirement itself is optional or accepts a bachelor's path.

    A nearby ``preferred`` or ``bachelor's`` mention in another clause must not
    waive a mandatory master's/PhD requirement.
    """
    if _PREFERRED_RE.search(_clause_for(text, start)):
        return True
    if _BACHELOR_PATH_RE.search(_clause_for(text, start)):
        return True
    tail = text[end : end + 160]
    for clause in _SENTENCE_BOUNDARY_RE.split(tail)[:2]:
        stripped = clause.strip()
        if re.match(r"^,?\s*or\b", stripped) and _BACHELOR_PATH_RE.search(stripped):
            return True
    return False


def _minimum_yoe(text: str) -> int | None:
    minimums: list[int] = []

    for match in _YOE_RANGE_RE.finditer(text):
        if _is_non_minimum_context(text, match.start()):
            continue
        minimums.append(int(match.group(1)))

    for match in _YOE_PLUS_RE.finditer(text):
        if _is_non_minimum_context(text, match.start()):
            continue
        minimums.append(int(match.group(1)))

    for match in _YOE_MIN_RE.finditer(text):
        if _is_non_minimum_context(text, match.start()):
            continue
        minimums.append(int(match.group(1)))

    return max(minimums) if minimums else None


def _is_non_minimum_context(text: str, index: int) -> bool:
    prefix = text[max(0, index - 16) : index]
    if _NON_MINIMUM_PREFIX_RE.search(prefix):
        return True
    context = text[max(0, index - 60) : index + 60]
    return bool(_INTERNSHIP_RE.search(context))


def _nearest_country(text: str, phrase_start: int, phrase_end: int) -> str | None:
    window_start = max(0, phrase_start - 80)
    window_end = min(len(text), phrase_end + 80)
    window = text[window_start:window_end]

    best: tuple[int, str] | None = None
    for canonical, pattern in _COUNTRY_PATTERNS:
        for match in pattern.finditer(window):
            absolute_start = window_start + match.start()
            absolute_end = window_start + match.end()
            if absolute_end <= phrase_start:
                distance = phrase_start - absolute_end
            elif absolute_start >= phrase_end:
                distance = absolute_start - phrase_end
            else:
                distance = 0
            if best is None or distance < best[0]:
                best = (distance, canonical)
    return best[1] if best is not None else None


def _canonical_country(value: str) -> str | None:
    for canonical, pattern in _COUNTRY_PATTERNS:
        if pattern.search(value):
            return canonical
    return None


def _has_unauthorized_citizenship_or_clearance(job: JobRecordModel, vault: UserVaultModel) -> bool:
    authorized = {
        _canonical_country(country) or country.casefold()
        for country in vault.profile_json.work_authorized_countries
    }
    text = job.jd_text

    for match in _CITIZENSHIP_RE.finditer(text):
        required = _nearest_country(text, match.start(), match.end())
        if required is None:
            return True
        if required not in authorized:
            return True

    for match in _CLEARANCE_RE.finditer(text):
        required = _nearest_country(text, match.start(), match.end()) or "united states"
        if required not in authorized:
            return True

    return False


def _max_ctc_lpa(text: str) -> float | None:
    ranges = [float(match.group(2)) for match in _CTC_RANGE_RE.finditer(text)]
    if ranges:
        return max(ranges)

    candidates = (
        [float(match.group(1)) for match in _CTC_CEILING_RE.finditer(text)]
        + [float(match.group(1)) for match in _CTC_FIXED_RE.finditer(text)]
        + [float(match.group(1)) for match in _CTC_POSTFIX_MAX_RE.finditer(text)]
    )
    return max(candidates) if candidates else None


def evaluate_hard_filters(job: JobRecordModel, vault: UserVaultModel) -> HardFilterResult:
    """Evaluate all deterministic disqualifiers without embedding or LLM calls."""
    preferences = vault.preferences_json
    text = job.jd_text

    blocked = _is_blocked_company(job.company, preferences.blocked_companies)
    if blocked is not None:
        return _reject(f"blocked company: {blocked}")

    if _has_non_computing_only_requirement(text):
        return _reject("degree requirement explicitly excludes CSE-allied candidates")

    if _has_mandatory_advanced_degree(text, preferences.rejected_degree_patterns):
        return _reject("mandatory PhD/Master's-only degree requirement")

    minimum_yoe = _minimum_yoe(text)
    if minimum_yoe is not None and minimum_yoe > preferences.max_yoe_required:
        return _reject(
            f"requires minimum {minimum_yoe} years of experience "
            f"(max_yoe_required={preferences.max_yoe_required})"
        )

    if _has_unauthorized_citizenship_or_clearance(job, vault):
        return _reject("citizenship/security clearance requires an unauthorized country")

    max_ctc = _max_ctc_lpa(text)
    if max_ctc is not None and max_ctc < preferences.min_ctc_lpa:
        return _reject(
            f"compensation ceiling {max_ctc:.1f} LPA is below min_ctc_lpa "
            f"{preferences.min_ctc_lpa:.1f}"
        )

    return HardFilterResult(passed=True, reason=None, error_code=None)
