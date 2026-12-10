---
name: tdd-python-quality-gates
description: Strict Python 3.12 TDD workflow, offline test isolation, mypy --strict, and ruff enforcement.
---

# TDD & Python Quality Gates

Use this skill for every backend change in ApplyOS.

## TDD Loop

1. Confirm the single task ID from `docs/IMPLEMENTATION_PLAN.md`.
2. Write or update failing `@pytest.mark.unit` tests first.
3. Implement the minimal strictly typed production code.
4. Run all four gates.
5. Mark the task `[x]` only after every gate passes with zero warnings/errors.

## Offline Test Isolation

- `backend/tests/unit/` must run with no network, database, browser, or real credentials.
- Mock HTTP with `respx` and inject `httpx.AsyncBaseTransport`.
- Never call `datetime.now()` inside pure domain logic; pass an explicit UTC `now`.
- Use deterministic factories instead of random data.

## Required Gates

```powershell
backend\.venv\Scripts\python -m ruff check backend/src backend/tests
backend\.venv\Scripts\python -m ruff format --check backend/src backend/tests
backend\.venv\Scripts\python -m mypy backend/src
backend\.venv\Scripts\python -m pytest backend/tests/unit
```

- `mypy` runs in strict mode with fully annotated functions.
- Ruff uses `line-length = 100`.
- Pydantic v2 models use `ConfigDict(extra="forbid", strict=True)`.
- Never use bare `except Exception: pass`; map failures to `ApplyErrorCode` and emit a structured trace event.

## Coverage

- Domain coverage must stay at or above 95%.
- Prefer small pure functions and table-driven parametrized tests.
