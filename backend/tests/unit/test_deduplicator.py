"""Offline tests for the pure SHA-256 job deduplicator."""

from __future__ import annotations

import hashlib

import pytest

from apply_os.discovery.deduplicator import (
    compute_external_hash,
    deduplicate_jobs,
    normalize_job_token,
)
from tests.unit.discovery_factories import make_discovered_job


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Acme Technologies Pvt. Ltd.", "acme"),
        ("ACME, Inc.", "acme"),
        ("  Acme   Corp  ", "acme"),
        ("Acme LLC", "acme"),
        ("Acme Pvt Ltd", "acme"),
        ("Example Labs", "example labs"),
        (None, ""),
        ("   ", ""),
    ],
)
def test_normalize_job_token_strips_suffixes_punctuation_and_whitespace(
    raw: str | None,
    expected: str,
) -> None:
    assert normalize_job_token(raw) == expected


@pytest.mark.unit
def test_compute_external_hash_uses_exact_canonical_preimage() -> None:
    expected = hashlib.sha256(b"acme|backend engineer|bengaluru").hexdigest()

    digest = compute_external_hash("Acme, Inc.", "Backend  Engineer", " Bengaluru ")

    assert digest == expected
    assert len(digest) == 64
    assert int(digest, 16) >= 0


@pytest.mark.unit
def test_hash_is_insensitive_to_case_company_suffix_and_optional_location() -> None:
    first = compute_external_hash("Acme Technologies Pvt Ltd", "Backend Engineer", None)
    second = compute_external_hash("ACME", "backend engineer", "")

    assert first == second
    assert first != compute_external_hash("Acme", "Frontend Engineer", None)


@pytest.mark.unit
def test_deduplicate_jobs_preserves_first_seen_order() -> None:
    first = make_discovered_job(title="Backend Engineer", location="Bengaluru")
    duplicate = make_discovered_job(
        company="ACME, Inc.",
        title="backend engineer",
        location=" Bengaluru ",
    )
    second = make_discovered_job(title="Data Engineer", location="Bengaluru")

    result = deduplicate_jobs([first, second, duplicate])

    assert result == [first, second]
