# ApplyOS — Engineering Rules & Agent Operating Manual

You are building **ApplyOS**, a local-first, zero-cost, lab-grade autonomous job-application agent optimized for **B.Tech AI & Data Science students applying across CSE and allied engineering tracks** (Backend SWE, Full-Stack, AI/ML & Agentic Systems, and Data Engineering).

Every decision must prioritize **determinism, auditability, zero cost ($0/mo), and strict type safety**.

## 1. Lazy Document Loading Protocol (CRITICAL)
Do NOT preload every file in `docs/` into context at once. Load ONLY the docs required for the current milestone using your Read tool:
- Starting any feature or refactor -> Read `docs/ARCHITECTURE.md` and `docs/IMPLEMENTATION_PLAN.md`
- Touching SQL, migrations, or repositories -> Read `docs/SCHEMA.md`
- Touching FastAPI routes, SSE, or Next.js API clients -> Read `docs/API_CONTRACTS.md`
- Touching browser automation, OTP listener, LLM keys, or rate limits -> Read `docs/SECURITY_AND_PERF.md`
- Writing or fixing tests -> Read `docs/TESTING_STRATEGY.md`
- Questioning why a library or pattern was chosen -> Read `docs/DECISIONS.md`

## 2. Hard Invariants (NEVER Violate)
1. **Zero Paid APIs:** Never introduce paid services (OpenAI paid, Anthropic, Browserbase, BrightData, Pinecone, LangSmith paid). Runtime stack is strictly: Supabase Free Tier, local `fastembed` (384-dim), Groq Free, NVIDIA NIM Free, Google AI Studio Gemini Flash Free, OpenRouter `:free`, local Lightpanda (Docker), local Patchright, local Typst.
2. **Tier-0 Before LLM:** Never call an LLM for identity fields (name, email, phone, URLs, CGPA, graduation year, student/full-time availability, work authorization, location, constrained major dropdown selection), hard-constraint filtering, OTP extraction, or pre-submit validation.
3. **Zero Fabrication & Legal Degree Integrity:**
   - The Typst resume compiler and creative Q&A writer MUST ONLY cite facts, projects, courses, coding profiles, dates, and metrics stored in `user_vault` and `experience_chunks`. Never invent skills, years of experience, or metrics.
   - The compiled resume PDF MUST ALWAYS print `user_vault.profile_json.degree_legal_title` verbatim (e.g., `"B.Tech in Artificial Intelligence and Data Science"`). Ordered major fallbacks (`major_dropdown_priority`) are strictly for constrained ATS UI dropdowns that omit the exact degree title.
4. **Track-Aware Positioning Without Distortion:** Resume track presets (`swe_backend`, `fullstack`, `ai_ml_agentic`, `data_engineering`) may ONLY reorder verified skills, select verified coursework, toggle verified coding profiles, and rank real `experience_chunks`.
5. **Student & Full-Time Consistency:** Never allow an LLM to guess student status, graduation year, or immediate full-time availability. Always answer deterministically from `user_vault.profile_json` (`is_current_student`, `expected_graduation_year`, `available_for_full_time_now`, `requires_sponsorship`) and assert consistency in `DeterministicSafetyCritic`.
6. **Zero Silent Failures:** Ban bare `except Exception: pass` and untyped string errors. Every ATS/network/LLM failure MUST map to `ApplyErrorCode` enum and write a structured trace event.
7. **Email Isolation:** Never send raw email bodies to any external LLM. OTP extraction is strictly local Python regex over sender-filtered, time-bounded read-only IMAP messages from allowlisted ATS domains only.
8. **Submit Safety Gate:** No browser adapter may click a final submit button without passing `DeterministicSafetyCritic.validate()` and checking `run_mode` (`DRY_RUN`, `CO_PILOT`, `AUTO_SUBMIT`).
9. **Pure Core / Imperative Shell:** Priority scoring, hard-constraint filtering (including CSE-allied branch parsing), Tier-0 field matching (including ordered major dropdown fallback), track resume selection, quota math, and safety critic logic MUST be pure functions with zero network, DB, or browser side effects so unit tests run offline in milliseconds.

## 3. Code Quality & Tooling Standards
- **Python 3.12+**, strict type annotations on every function (`mypy --strict` must pass with 0 errors).
- **Pydantic v2** (`model_config = ConfigDict(extra="forbid", strict=True)`) for all config, API payloads, LLM structured outputs, and LangGraph state models.
- **Async Everywhere:** Use `async/await` with `httpx.AsyncClient`, `sqlalchemy.ext.asyncio`, and `patchright.async_api`. Never block the FastAPI event loop with synchronous I/O (`time.sleep`, sync `requests`).
- **Ruff** for linting and formatting (`line-length = 100`).
- **Structured Logging:** Use `structlog` emitting JSON with `run_id`, `job_id`, `node`, `tier`, `resume_track`, `provider`, `tokens_in`, `tokens_out`, and `latency_ms`. Never log API keys, OAuth tokens, cookies, or OTP codes.
- **Checkpointer Security:** Always configure `LANGGRAPH_STRICT_MSGPACK=true` and pass `autocommit=True, row_factory=dict_row` for `AsyncPostgresSaver`.
- **NVIDIA NIM Client Hygiene:** Construct one shared OpenAI-compatible client bound to `NVIDIA_BASE_URL` and inject `httpx.AsyncBaseTransport`/`respx` during tests so unit tests never open outbound sockets.

## 4. Development Workflow (Strict TDD Loop)
1. Confirm the single task ID from `docs/IMPLEMENTATION_PLAN.md` (one task per session).
2. Write or update failing tests FIRST (`pytest`).
3. Implement minimal, clean, strictly typed code.
4. Run all 4 verification gates before declaring completion:
   - `ruff check backend/src backend/tests`
   - `ruff format --check backend/src backend/tests`
   - `mypy backend/src`
   - `pytest backend/tests/unit`
5. Update `docs/IMPLEMENTATION_PLAN.md` checkbox only after all 4 gates pass with zero warnings/errors.
6. Never modify unrelated files or refactor outside the current task scope.
