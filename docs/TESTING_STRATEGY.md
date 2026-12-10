# Testing & Verification Strategy — ApplyOS

We follow a 3-layer lab-grade verification pyramid. **Never debug ATS form logic against live company career portals.**

## 1. Layer 1: Pure Unit Tests (`backend/tests/unit/`)
- **Constraint:** Zero network calls, zero Postgres connections, zero browser launches. Runs in < 3 seconds via `pytest backend/tests/unit`.
- **Required Coverage (>= 90% on `domain/`, `llm/`, `resume/`, `scheduler/`):**
  - `test_hard_filters.py`:
    - CSE-allied degree eligibility: PASS on `"B.Tech in CS/IT or related engineering field"`, `"Computer Science or quantitative discipline"`, `"CS/ECE/Allied branches"`.
    - Disqualifiers: REJECT on `"PhD required"`, `"Mechanical Engineering only"`, `"3+ years production experience"`, citizenship locks, blocked companies, and CTC below floor.
  - `test_priority_scoring.py`: Deadline urgency buckets (`<=24h`, `24-48h`, `48-72h`, `None`), tie-breaking, starred overrides, freshness decay.
  - `test_quota_ledger.py`: 80/20 reserve activation, critical-lane bypass, provider failover on `429`/`503`, `x-ratelimit-reset-*` header parsing, emergency deterministic fallback when all providers = 0.
  - `test_tier0_mapper.py`:
    - Label normalization & synonyms ("First Name", "Given Name", "LinkedIn Profile URL", "Expected Graduation").
    - **Constrained Major Dropdown Fallback:** Verifies `"Artificial Intelligence and Data Science"` selects `"Computer Science and Engineering"` (not `"Other"`) on `swe_backend` jobs when exact degree is absent, selects `"Data Science"` on `ai_ml_agentic` jobs when exact degree is absent, and emits `MAJOR_DROPDOWN_HITL_REQUIRED` if no fallback option exists.
    - **Student vs. Full-Time Consistency:** Verifies simultaneous `"Currently pursuing degree?" = Yes` and `"Available for immediate full-time employment?" = Yes` map deterministically from `profile_json`.
  - `test_safety_critic.py`: Catches mismatched email/phone/CGPA, contradictory student/full-time answers, unauthorized `"Other"` major selection, altered legal degree title in compiled PDF metadata, empty required fields, exceeded character limits, ungrounded `cited_chunk_ids`, and low confidence (`< 0.85`).
  - `test_typst_compiler.py`: Compiles valid selectable-text single-column PDF bytes for all 4 tracks (`swe_backend`, `fullstack`, `ai_ml_agentic`, `data_engineering`) in < 200ms each; verifies exact `degree_legal_title` appears verbatim in every track, SWE tracks pin coding profiles & DSA/DBMS/OS/CN coursework, AI tracks pin ML/DL/Stats coursework, and malformed templates fail cleanly with `TYPST_COMPILE_ERROR`.
  - `test_otp_regex.py`: Extracts 6-digit OTPs from realistic Workday, Greenhouse, SuccessFactors, SmartRecruiters, and Oracle HCM email templates while rejecting non-allowlisted senders, stale timestamps (> 180s), and phone numbers/zip codes.

## 2. Layer 2: Offline ATS Replay Harness (`backend/tests/replay/`)
- Store sanitized, static HTML + AXTree JSON snapshots in `backend/tests/fixtures/ats/` served via a local ephemeral HTTP server fixture:
  1. `greenhouse_standard.html` — Standard inputs, file upload, 2 creative textareas.
  2. `lever_custom_questions.html` — Radio groups, URL links, optional EEO fields.
  3. `ashby_react_combobox.html` — Async searchable dropdown (`role="combobox"`) for university/city.
  4. `workday_multistep_conditional.html` — 3-step form where selecting "Yes" on sponsorship dynamically injects a visa dropdown.
  5. `successfactors_major_dropdown.html` — Enterprise GCC portal with a constrained Major dropdown listing only `["Computer Science", "Information Technology", "Data Science", "Electronics", "Other"]` plus `"Currently Enrolled Student?"` and `"Can Join Full-Time Immediately?"` radio groups.
  6. `workday_otp_gate.html` — Triggers email verification code gate and verifies HITL interrupt + resume.
  7. `turnstile_captcha_gate.html` — Detects Cloudflare Turnstile iframe and verifies clean `CAPTCHA_HITL_REQUIRED` interrupt without losing filled state.
- **Regression Rule:** Every time a real ATS portal breaks in production, capture its sanitized DOM snapshot into `tests/fixtures/ats/`, add a failing replay test, and fix it before re-running live.

## 3. Layer 3: Live Integration Tests (`backend/tests/integration/`, marked `@pytest.mark.integration`)
- Verifies Alembic migration up/down + `pgvector` HNSW cosine search on Supabase.
- Verifies `AsyncPostgresSaver` checkpoint persistence and resume after simulated worker crash.
- Verifies Lightpanda Docker CDP connection (`ws://127.0.0.1:9222`) + auto-escalation to Patchright.
- Verifies end-to-end `DRY_RUN` fill on a real public Greenhouse job without clicking Submit, producing a JSONL trace, track-tailored Typst PDF, and WebP screenshot.

## 4. Mandatory Verification Gate (Per Task)
Before marking any task complete in `docs/IMPLEMENTATION_PLAN.md`:
1. `ruff check backend/src backend/tests` -> 0 errors
2. `ruff format --check backend/src backend/tests` -> 0 diffs
3. `mypy backend/src` -> 0 errors (`--strict`)
4. `pytest backend/tests/unit` -> 100% pass
