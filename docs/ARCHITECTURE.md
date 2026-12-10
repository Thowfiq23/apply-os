# System Architecture — ApplyOS

## 1. High-Level Topology

```text
+--------------------+      HTTP / SSE       +-----------------------------------------------+
| Next.js Dashboard  | <===================> | FastAPI + APScheduler + LangGraph Worker      |
| (localhost:3000)   |                       | (Local Python 3.12 Process, localhost:8000)   |
+--------------------+                       +-------+---------------+---------------+-------+
                                                     |               |               |
                     +-------------------------------+               |               +---------------------------+
                     v                                               v                                           v
   +-----------------------------------+        +----------------------------------------+      +---------------------------------+
   | Supabase Free Tier                |        | Multi-Provider Free LLM Router         |      | 3-Tier Execution Ladder         |
   | - Postgres 16 + pgvector (384d)   |        | - T0: Python Regex / QA Cache (0 tok)  |      | - T0: Direct ATS HTTP/JSON      |
   | - LangGraph AsyncPostgresSaver    |        | - T1: Groq 20B -> NVIDIA NIM 30B       |      | - T1: Lightpanda Docker (CDP)   |
   | - Storage (PDFs, Screenshots)     |        | - T2: Groq 120B -> NVIDIA NIM 120B     |      | - T2: Patchright Stealth Local  |
   +-----------------------------------+        | - T3: Gemini Flash -> OpenRouter :free |      |   (Workday, GCC Portals, etc.)  |
                                                +----------------------------------------+      +---------------------------------+
```

## 2. Package Boundaries (`backend/src/apply_os/`)

| Module | Responsibility | Allowed I/O |
| --- | --- | --- |
| `config.py` | Pydantic `BaseSettings` loader & validation | Env vars only |
| `domain/` | Pure Pydantic models, `ApplyErrorCode` enum, CSE-allied hard filters, priority formula, Tier-0 mapper (with major dropdown fallback), track resolver, safety critic | **NONE (100% pure)** |
| `db/` | Async SQLAlchemy engine, Alembic migrations, repository classes, `AsyncPostgresSaver` setup | Supabase Postgres |
| `llm/` | `LLMRouter`, `QuotaLedger`, rate-limit header parser (`x-ratelimit-*`), structured JSON output parser | Groq, NVIDIA NIM, Gemini, OpenRouter |
| `discovery/` | `JobSpyFetcher`, `GreenhouseFetcher`, `LeverFetcher`, `AshbyFetcher`, ATS URL classifier, SHA-256 deduplicator | Public HTTP endpoints |
| `scoring/` | Local `fastembed` (`BAAI/bge-small-en-v1.5`) wrapper, hybrid FTS+vector scorer, `domain_tag` classifier | Local CPU / Postgres |
| `resume/` | 4-track preset selector (`swe_backend`, `fullstack`, `ai_ml_agentic`, `data_engineering`), Jinja2 single-column Typst template renderer, `typst.compile()` PDF generator | Local filesystem / Supabase Storage |
| `browser/` | `BrowserLadder`, `LightpandaClient` (CDP `ws://127.0.0.1:9222`), `PatchrightClient` (persistent profile), `AXTreePruner`, ATS adapters (incl. SuccessFactors, SmartRecruiters, Oracle HCM) | Local Docker / Browser |
| `agent/` | 6-node LangGraph state machine, `CreativeQAPlanner` (with track `positioning_hint`), JSONL tracer | Delegates via DI interfaces |
| `inbox/` | Local read-only IMAP OTP extractor (strict ATS sender allowlist + regex) & application outcome classifier | Local IMAP (optional) |
| `scheduler/` | `APScheduler` priority worker, 80/20 quota gate, expiry sweep, per-ATS jitter cooldown | DB + Agent runner |
| `api/` | FastAPI app, REST routers, SSE event broadcaster, HITL resume endpoints | HTTP / SSE |

## 3. Three-Tier Browser Execution Ladder & Enterprise GCC Routing

Every ATS provider is mapped deterministically to its minimum viable tier, with automatic escalation on failure:

1. **Tier 0 — Direct ATS HTTP/API (0 MB browser RAM):**
   - Job discovery for Greenhouse (`boards-api.greenhouse.io/v1/boards/{token}/jobs`), Lever (`api.lever.co/v0/postings/{company}`), and Ashby public JSON endpoints.
   - Simple direct-POST ATS endpoints where no client-side JS token is required.

2. **Tier 1 — Lightpanda CDP (`ws://127.0.0.1:9222`, ~50 MB RAM):**
   - Fast JS-rendered job description scraping and lightweight standard HTML forms (`greenhouse`, `lever`, `ashby` standard forms).
   - Connected via `patchright.async_api` `chromium.connect_over_cdp(LIGHTPANDA_CDP_URL)`.
   - Auto-escalates to Tier 2 on `IframeBlocked`, `ShadowDomUnsupported`, `FileDialogUnsupported`, or `AntiBotChallenge`.

3. **Tier 2 — Patchright Stealth (`patchright.async_api`, persistent local profile):**
   - **Direct Tier-2 Routing Table:** `workday`, `icims`, `successfactors` (SAP SuccessFactors), `smartrecruiters`, `oracle_hcm` (Oracle Cloud HCM & Taleo), `linkedin`, and Cloudflare Turnstile protected portals.
   - Launches persistent user data directory (`PATCHRIGHT_PROFILE_DIR`) to preserve authenticated SSO/portal cookies and minimize repeated logins.

## 4. CSE-Allied Domain Core Logic (`backend/src/apply_os/domain/`)

### A. CSE-Allied Hard-Constraint Filter (`domain/hard_filter.py`)

Evaluates every discovered job before embedding/LLM calls:

- **Branch Eligibility (PASS for B.Tech AI & DS):** Matches positive degree patterns (`CS`, `CSE`, `Computer Science`, `IT`, `Information Technology`, `Data Science`, `Artificial Intelligence`, `allied`, `related engineering`, `quantitative field`, `B.Tech/B.E. in circuit/computing branches`).
- **Hard Disqualifiers (REJECT):**
  - Explicit non-computing-only degree requirements (e.g., `"Mechanical/Civil/Chemical Engineering only"` without computing equivalents).
  - Mandatory advanced degree locks (`"PhD required"`, `"Master's degree mandatory"` without Bachelor's path).
  - Minimum YOE strictly greater than `preferences_json.max_yoe_required` (handles `"3+ years"`, `"2-4 yrs"`, `"minimum 3 years"` while ignoring `"0-2 years"` or `"internships/projects"`).
  - Citizenship/security-clearance locks not in `work_authorized_countries`.
  - Blocked company match or explicit compensation ceiling below `preferences_json.min_ctc_lpa`.

### B. Constrained Major Dropdown Resolver (`domain/tier0_mapper.py`)

Used strictly when an ATS form presents a closed `<select>` or `role="combobox"` for Major / Field of Study / Specialization:

1. Normalize all available option labels (lowercase, strip punctuation/ampersands).
2. Attempt exact match on `profile_json.degree_legal_title` or `"Artificial Intelligence and Data Science"`.
3. If absent, select the ordered fallback list based on `jobs_catalog.domain_tag`:
   - `ai_ml_agentic` / `data_engineering` -> `profile_json.major_dropdown_priority["ai_data"]`
     (`["Artificial Intelligence and Data Science", "Data Science", "Artificial Intelligence", "Computer Science and Engineering", "Computer Science"]`)
   - `swe_backend` / `fullstack` / `swe_general` -> `profile_json.major_dropdown_priority["cse_swe"]`
     (`["Artificial Intelligence and Data Science", "Computer Science and Engineering", "Computer Science", "Data Science", "Information Technology"]`)
4. Return the first option in the ATS dropdown matching the priority list (exact match, then high-precision token containment).
5. **Anti-Drop Guard:** Never silently pick `"Other"` if a valid CSE/CS/DS/AI/IT option exists. If no priority option exists at all, emit `MAJOR_DROPDOWN_HITL_REQUIRED` and pause for human selection.

### C. Priority Scoring Formula (`domain/priority.py`)

```text
P = 0.40 * U_deadline + 0.40 * F_fit + 0.15 * R_freshness + 0.05 * E_token
```

- `U_deadline` (0–100): `<= 24h` -> `100` (Critical Lane), `24-48h` -> `80`, `48-72h` -> `55`, `> 72h` -> `40`, `None` -> `35`.
- `F_fit` (0–100): Hybrid BM25 + `fastembed` similarity + preference boost.
- `R_freshness` (0–100): Posted `<= 24h` -> `100`, linear decay by 8 points per day down to floor `10`.
- `E_token` (0–100): Higher for jobs with lower `estimated_tokens` (e.g., `100` for `<= 500` tokens, scaling down to `20` for `>= 3000` tokens).

### D. Track-Aware Typst Resume Selector (`resume/selector.py`)

Maps `jobs_catalog.domain_tag` to one of 4 deterministic presets (`ResumeTrack`):

- `swe_backend` -> Skills line 1: Backend languages, APIs, SQL/NoSQL, Docker/Cloud; Coursework: DSA, DBMS, OS, Computer Networks; Coding/DSA profile block pinned prominently; top projects ranked by backend/systems relevance.
- `fullstack` -> Skills line 1: TypeScript/React/Next.js + Backend APIs + DBs; Coursework: DSA, DBMS, Software Engineering, Computer Networks; top projects ranked by end-to-end architecture & latency metrics.
- `ai_ml_agentic` -> Skills line 1: Python, LangGraph/RAG/LLMs, TensorFlow/PyTorch, pgvector, Evaluation; Coursework: Machine Learning, Deep Learning, Probability & Statistics, DSA; top projects ranked by AI/ML & production guardrail metrics.
- `data_engineering` -> Skills line 1: Python, SQL, PostgreSQL, Data Modeling, ETL/Pipelines, Cloud Analytics; Coursework: DBMS, Data Modeling, Probability & Statistics, Cloud Data Analytics; top projects ranked by throughput/pipeline metrics.
- `swe_general` -> Deterministically scores JD keyword density across the 4 tracks and selects the highest-scoring preset (defaulting to `swe_backend` on ties).
- **ATS Layout Guard (`ats_clean.typ.j2`):** Strictly single-column, standard ASCII section headings (`Education`, `Experience`, `Projects`, `Technical Skills`, `Competitive Programming & Certifications`), zero tables, zero icons/SVGs, selectable text layer, and immutable `degree_legal_title`.

## 5. LangGraph 6-Node Application State Machine

```text
[preflight_and_tailor] -> [observe_and_prune] -> [tier0_deterministic_fill]
                                  ^                         |
                                  | (more steps /           v
                                  |  new conditional   [plan_creative_qa]
                                  |  fields revealed)       |
                                  |                         v
                          [act_and_verify] <-------- [safety_critic_gate]
                                  |                         |
                          (final submit)            (HITL interrupt if
                                  |                  CO_PILOT / CAPTCHA /
                                  v                  low confidence / OTP /
                            [finalize_log]           unmatched major)
```

### Typed Graph State (`agent/state.py`)

Key serialized fields inside `ApplicationState` (strict Pydantic / msgpack-safe primitives):

- `run_id: str`, `job_id: str`, `thread_id: str`, `run_mode: RunMode`
- `browser_tier: BrowserTier`, `resume_track: ResumeTrack`, `resume_path: str`, `resume_variant_hash: str`, `selected_chunk_ids: list[str]`
- `emergency_deterministic: bool`, `step_count: int` (max 12), `last_dom_hash: str`
- `observed_fields: list[FormFieldSnapshot]`, `planned_fills: list[PlannedFieldFill]`
- `qa_transcript: list[QATranscriptEntry]`, `critic_report: CriticReport | None`
- `total_tokens_used: int`, `hitl_reason: str | None`, `error_code: ApplyErrorCode | None`, `submitted: bool`

### Node Contracts

1. **`preflight_and_tailor`**: Verifies deadline not expired, checks `QuotaLedger` (or sets `emergency_deterministic=True`), resolves `ResumeTrack`, selects matching `experience_chunks`, compiles single-column Typst PDF, verifies `degree_legal_title` appears in compiled text, and navigates to `apply_url` via `BrowserLadder`.
2. **`observe_and_prune`**: Captures Accessibility Tree + visible interactive elements (`input`, `textarea`, `select`, `combobox`, `radio`, `checkbox`, `file`), extracts constrained option lists, computes `dom_state_hash`, detects CAPTCHA/OTP gates, and returns compact JSON (`< 4 KB`).
3. **`tier0_deterministic_fill`**: Maps standard identity/education/work-auth/student-vs-fulltime fields via regex + alias table from `user_vault`, resolves constrained Major dropdowns via `major_dropdown_priority`, and checks `qa_memory` (`cosine >= 0.90`). Zero LLM calls.
4. **`plan_creative_qa`**: Runs ONLY on unresolved fields.
   - Simple unknown labels / dropdown option matching -> Tier 1 (`8B` model).
   - Open-ended creative questions -> Retrieves top 3 `experience_chunks` (biased toward `resume_track`), injects a 1-line **track `positioning_hint`**:
     - `swe_backend` / `fullstack`: *"Frame engineering impact around API latency, concurrency, schema design, automated testing, debugging, and deployment stability."*
     - `ai_ml_agentic` / `data_engineering`: *"Frame engineering impact around evaluation metrics, retrieval accuracy, data pipeline integrity, token/cost efficiency, and deterministic production guardrails."*
   - Calls Tier 2 (`70B/120B`) to output `{angle, answer, cited_chunk_ids, confidence}` via strict JSON schema.
   - If `emergency_deterministic=True` and unresolved creative fields remain -> triggers `interrupt(reason="QUOTA_EXHAUSTED_MANUAL_FINISH")`.
5. **`safety_critic_gate`**: Pure deterministic validator checking:
   - Required fields non-empty.
   - Email, phone, graduation year, CGPA, URLs, and work authorization match `user_vault` verbatim.
   - **Student & Full-Time Consistency:** Verifies answers to *"Currently enrolled / student?"*, *"Expected graduation date"*, and *"Available for immediate full-time employment?"* agree with `profile_json.is_current_student`, `expected_graduation_year`, and `available_for_full_time_now`.
   - **Major Dropdown Check:** Verifies selected Major value is in `major_dropdown_priority` (not `"Other"` when a valid fallback was present in DOM options).
   - **Legal Degree Integrity:** Verifies generated Typst PDF metadata contains exact `degree_legal_title`.
   - Character/word limits respected and every `cited_chunk_id` exists in retrieved chunks.
   - Confidence >= 0.85 (else triggers `interrupt(reason="LOW_CONFIDENCE_REVIEW")`).
   - If `run_mode == CO_PILOT` and on final submit page -> triggers `interrupt(reason="CO_PILOT_SUBMIT_APPROVAL")`.
6. **`act_and_verify` & `finalize_log`**: Types/selects values with human-like pacing, uploads Typst PDF, clicks Next or Submit (unless `DRY_RUN`), re-snapshots DOM to check validation errors or newly revealed conditional fields (looping back to `observe_and_prune`, max 12 iterations), captures final WebP screenshot, uploads artifacts, writes `application_logs` (including `resume_track`), and emits SSE completion event.

## 6. Multi-Provider LLM Router & 80/20 Quota State Machine

| Task Tier | Provider Order | Max Input Tokens |
| --- | --- | --- |
| **Tier 1 (Fast Classify/Dropdown)** | Groq (`20b`) -> NVIDIA NIM (`30b`) -> Gemini Flash -> OpenRouter `:free` | 4,000 |
| **Tier 2 (Creative Q&A / Resume Rank)** | Groq (`120b`) -> NVIDIA NIM (`120b`) -> Gemini Flash -> OpenRouter `:free` | 6,000 |
| **Tier 3 (Oversized DOM > 6k / Vision)** | Gemini Flash -> OpenRouter `:free` | 100,000 |

- Every response parses `x-ratelimit-remaining-tokens`, `x-ratelimit-remaining-requests`, and `x-ratelimit-reset-*` headers and persists updated counters to `quota_ledger`.
- On HTTP `429` or `503`, marks that provider in cooldown until `resets_at` and fails over seamlessly within the same request.
- When combined Tier-2 remaining quota drops below 20% of daily budget, `QuotaLedger.can_spend(is_critical=False)` returns `False`, pausing non-critical jobs into `paused_quota` while keeping the 20% reserve open exclusively for jobs where `apply_deadline <= NOW() + 24h` or `is_starred = true`.
