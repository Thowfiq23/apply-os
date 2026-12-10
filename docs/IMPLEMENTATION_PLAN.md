# Phased Implementation Plan — ApplyOS

Execute **strictly one task per OpenCode session**. Each task has explicit file outputs and verification criteria.

## Phase 1: Foundation, Database & Pure Domain Core
- [x] **T1.1 — Project Scaffold & Config:** Create `backend/src/apply_os/config.py`, `logging.py` (`structlog` with secret redaction), and `domain/models.py` (`ApplyErrorCode`, `DomainTag`, `ResumeTrack`, `AtsProvider`, strict Pydantic v2 schemas for `user_vault.profile_json` and `preferences_json`). Verify with `mypy` + unit tests.
- [x] **T1.2 — Supabase Schema & Alembic:** Set up async SQLAlchemy engine (`db/session.py`), ORM models (`db/models.py`), initial Alembic migration matching `docs/SCHEMA.md` (including `track_tags`, `track_scope`, `resume_track`, and GCC `ats_provider` constraints), and `AsyncPostgresSaver` bootstrap (`LANGGRAPH_STRICT_MSGPACK=true`).
- [x] **T1.3 — Pure Domain Logic (CSE-Allied Tuned):** Implement `domain/hard_filter.py` (CSE/IT/allied degree eligibility + YOE/PhD/citizenship disqualifiers), `domain/priority.py` (urgency/fit/freshness/token formula), `domain/tier0_mapper.py` (identity fields + ordered `major_dropdown_priority` fallback + student/full-time flags), and `domain/safety_critic.py` (zero-fabrication, legal degree check, major fallback check, student/full-time consistency) with >= 95% unit test coverage.

## Phase 2: Zero-Cost Intelligence Layer (Embeddings, LLM Router, Track Typst)
- [x] **T2.1 — Local FastEmbed & Vault Repository:** Build `scoring/embeddings.py` (`BAAI/bge-small-en-v1.5` singleton), `db/vault_repo.py` (auto-embedding CRUD for `experience_chunks` & track-scoped `qa_memory`), and hybrid FTS+pgvector search + `domain_tag` classifier.
- [x] **T2.2 - Multi-Provider LLM Router & 80/20 Quota Ledger:** Build `llm/quota_ledger.py` and `llm/router.py` (Groq -> NVIDIA NIM -> Gemini Flash -> OpenRouter `:free`) with rate-limit header tracking, `429`/`503` failover, and `respx` unit tests.
- [x] **T2.3 - Track-Aware Dynamic Typst Resume Compiler:** Build single-column `resume/templates/ats_clean.typ.j2` (zero icons/tables, immutable `degree_legal_title`), `resume/selector.py` (4 presets: `swe_backend`, `fullstack`, `ai_ml_agentic`, `data_engineering` with track coursework, skill ordering, and coding-profile pinning), and `resume/compiler.py` (`typst.compile()`). Verify < 100ms PDF generation and zero-hallucination verification across all 4 tracks.

## Phase 3: Zero-Browser Discovery & Priority Scheduler
- [x] **T3.1 — Direct ATS & JobSpy Fetchers:** Implement `discovery/greenhouse.py`, `discovery/lever.py`, `discovery/ashby.py`, `discovery/jobspy_adapter.py`, URL-to-`AtsProvider` detector (incl. SuccessFactors, SmartRecruiters, Oracle HCM), SHA-256 deduplicator, and pipeline wiring into `jobs_catalog`.
- [x] **T3.2 — Deadline-Aware Priority Scheduler:** Build `scheduler/worker.py` with `FOR UPDATE SKIP LOCKED` pull query, 80/20 reserve enforcement, provider reset wake-up + expiry sweep, and per-ATS randomized cooldown jitter.

## Phase 4: 3-Tier Browser Ladder & Offline Replay Harness
- [x] **T4.1 — AXTree Pruner & Browser Ladder:** Build `browser/axtree_pruner.py`, `browser/lightpanda_client.py` (CDP), `browser/patchright_client.py` (stealth + persistent profile + Tier-2 routing for Workday, iCIMS, SuccessFactors, SmartRecruiters, Oracle HCM), and automatic Tier 1 -> Tier 2 escalation logic.
- [x] **T4.2 — Offline ATS Replay Fixtures:** Create all 7 sanitized HTML fixtures in `backend/tests/fixtures/ats/` (including `successfactors_major_dropdown.html`) and local test HTTP server harness.
- [x] **T4.3 — ATS Form Actions & Conditional Mutation Loop:** Implement combobox search-and-select, constrained Major dropdown selection, file upload, radio/checkbox handlers, DOM state hashing, and CAPTCHA/OTP detectors tested against all 7 replay fixtures.

## Phase 5: LangGraph Agent, HITL & Optional Local OTP
- [x] **T5.1 — 6-Node LangGraph Application Graph:** Wire `preflight_and_tailor`, `observe_and_prune`, `tier0_deterministic_fill`, `plan_creative_qa` (with track-specific `positioning_hint`), `safety_critic_gate`, `act_and_verify`, and `finalize_log` with `AsyncPostgresSaver` and JSONL execution tracing.
- [x] **T5.2 — HITL Interrupts & Emergency Deterministic Mode:** Implement `interrupt()` / `Command(resume=...)` flows for `CO_PILOT`, `CAPTCHA`, `OTP`, `MAJOR_DROPDOWN_HITL_REQUIRED`, `LOW_CONFIDENCE_REVIEW`, and `QUOTA_EXHAUSTED_MANUAL_FINISH`.
- [x] **T5.3 — Optional Local Read-Only IMAP OTP Listener:** Implement `inbox/otp_listener.py` (strict 10-domain ATS allowlist incl. SuccessFactors/SmartRecruiters/Oracle HCM, 180s window, local regex only) and `inbox/status_sync.py` (maps OA/Interview/Rejection emails to `jobs_catalog.status`).

## Phase 6: FastAPI Control Plane & Next.js CRM Frontend
- [x] **T6.1 — FastAPI REST & SSE Server:** Implement all endpoints in `docs/API_CONTRACTS.md` (including `/vault/resume/preview` and `/analytics/conversion`), SSE event bus, and Supabase Storage uploader (WebP screenshot + PDF).
- [x] **T6.2 — Next.js Knowledge Vault & Live Console:** Build profile/chunk/major-priority editors, 4-track Typst PDF previewer, live SSE progress stream, mode toggle (`DRY_RUN`/`CO_PILOT`/`AUTO_SUBMIT`), and HITL resolution modal.
- [x] **T6.3 — Next.js Applied Jobs CRM & Audit Drawer:** Build multi-filter table (company, domain, resume track, ATS, status, fit score, deadline), track conversion funnel cards, Q&A transcript viewer, PDF/screenshot preview, and Q&A memory approval button.
- [x] **T6.4 — End-to-End Dry-Run Verification:** Run full pipeline locally against 3 live public Greenhouse/Lever/SuccessFactors postings in `DRY_RUN` mode; verify zero errors, < 1,500 avg tokens/job, accurate track PDF generation, and complete audit logs in CRM.
