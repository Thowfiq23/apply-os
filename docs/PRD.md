# Product Requirements Document (PRD) — ApplyOS

## 1. Vision & Problem Statement
Existing job-applying tools either spam static resumes blindly via resource-heavy Chromium instances or burn paid vision-LLM tokens clicking buttons. Furthermore, generic tools fail B.Tech AI & Data Science candidates applying to broader CSE and allied engineering tracks because rigid ATS major dropdowns omit `"Artificial Intelligence and Data Science"`, static ML-heavy resumes underperform on Backend/Full-Stack ATS keyword parsers, and enterprise GCC career portals (SuccessFactors, SmartRecruiters, Oracle Cloud HCM/Taleo) break naive Playwright scripts.

**ApplyOS** is a local-first, zero-cost ($0/mo) autonomous job-application system that:
1. Discovers jobs without launching browsers (ATS public APIs + `python-jobspy`).
2. Filters out disqualifiers deterministically—recognizing CSE-allied branch eligibility for AI & DS degrees—before semantic scoring.
3. Compiles a **track-aware, zero-hallucination, single-column ATS PDF resume** per job (`swe_backend`, `fullstack`, `ai_ml_agentic`, `data_engineering`) locally via **Typst**, preserving the exact legal degree title while surfacing role-relevant stack, coursework, and coding proof.
4. Executes applications across startup and enterprise GCC ATS platforms through a 3-tier browser ladder (Direct HTTP -> Lightpanda CDP -> Patchright Stealth).
5. Resolves constrained ATS major dropdowns via deterministic ordered fallback lists, plans track-framed creative answers grounded in the Knowledge Vault (`pgvector`), and caches approved answers to self-learn over time.
6. Prioritizes applications using deadline urgency and an 80/20 free-API token reserve so expiring roles are never missed when quotas exhaust.
7. Tracks every applied job in a filterable Application CRM with proof screenshots, resume track conversion analytics, exact Q&A transcripts, and closed-loop email outcome tracking.

## 2. Non-Negotiable Constraints
- **Operating Cost:** Strictly $0/month (local worker + free-tier APIs + Supabase Free Tier).
- **Zero Fabrication:** Every resume bullet, skill, course, coding stat, and open-ended answer must trace back to an explicit record in `user_vault` or `experience_chunks`. Legal degree title on resumes is never altered.
- **Single-User Local Execution:** Browser automation, Typst compilation, `fastembed`, and optional read-only OTP extraction run exclusively on the user's workstation.

## 3. Core Functional Requirements

### FR-1: Knowledge Vault & CSE-Allied Profile Configuration
- Structured identity data: full name, email, phone, location, exact legal degree title, institution, CGPA, `expected_graduation_year`, `is_current_student`, `available_for_full_time_now`, `notice_period_days`, `requires_sponsorship`, `work_authorized_countries`, links (GitHub, LinkedIn, Portfolio), and competitive programming profiles (LeetCode, Codeforces, CodeChef).
- **Constrained Major Dropdown Priority (`major_dropdown_priority`):** Ordered fallback arrays per role family (`ai_data` vs. `cse_swe`) so ATS dropdowns lacking `"Artificial Intelligence and Data Science"` select the closest accurate computing major rather than falling into `"Other"`.
- **Track Configuration (`track_coursework`, `track_skill_order`):** Maps verified university courses and real technical skills to each of the 4 engineering tracks.
- Modular `experience_chunks` (projects, internships, work, achievements, skill stories, certifications) with quantified metrics, tech tags, and track relevance tags. Editing any chunk automatically recomputes its 384-dim `fastembed` embedding in Supabase.

### FR-2: Zero-Browser Discovery & CSE-Allied Hard-Constraint Gatekeeper
- Scheduled ingestion from public ATS JSON boards (Greenhouse, Lever, Ashby) and `python-jobspy` (LinkedIn, Indeed, Google Jobs), plus manual URL ingestion for enterprise GCC portals (Workday, SAP SuccessFactors, SmartRecruiters, Oracle Taleo/Cloud HCM).
- Deduplication via SHA-256 hash of `normalize(company) + normalize(title) + normalize(location)`.
- Two-stage filtering:
  1. **Deterministic Gate:**
     - Accepts CSE/IT/allied/related/quantitative degree requirements for B.Tech AI & DS candidates.
     - Rejects hard disqualifiers: required YOE exceeding `max_yoe_required`, mandatory PhD/Master's-only locks, citizenship/security-clearance locks, non-computing-only degrees (e.g., Mechanical/Civil only), blocked companies, or compensation below `min_ctc_lpa`.
  2. **Hybrid Fit Score (0–100):** Combines PostgreSQL FTS (`ts_rank`) + `pgvector` cosine similarity + domain preference boosts and assigns `domain_tag` (`swe_backend`, `fullstack`, `ai_ml_agentic`, `data_engineering`, `swe_general`).

### FR-3: Deadline-Aware Priority Scheduler & 80/20 Quota Reserve
- Dynamic priority formula: `P = 0.40 * U_deadline + 0.40 * F_fit + 0.15 * R_freshness + 0.05 * E_token`.
- **80/20 Token Partition:** Normal jobs run while daily quota utilization is below 80%. The final 20% is strictly reserved for Critical Lane jobs (`apply_deadline <= 24h` or `is_starred = true`).
- **Zero-LLM Emergency Mode:** If all providers hit 0 remaining tokens and a Critical Lane job expires within 24 hours, the agent fills all Tier-0 fields, attaches the closest cached track Typst PDF, fills cached Q&A matches, pauses at unseen creative inputs (`needs_manual_finish`), and notifies the user.
- **Reset Wake-Up:** Tracks `resets_at` per provider; on reset, runs an expiry sweep (`apply_deadline < NOW()`) then resumes paused jobs from their exact LangGraph checkpoint.

### FR-4: Track-Aware, Zero-Hallucination Dynamic Resume Compiler
- Maps `jobs_catalog.domain_tag` to a `resume_track` preset (`swe_backend`, `fullstack`, `ai_ml_agentic`, `data_engineering`; `swe_general` resolves dynamically via JD keyword overlap).
- Reorders verified skill categories, picks track-relevant verified coursework (e.g., DSA/DBMS/OS/CN for SWE vs. ML/DL/Stats/Data Modeling for AI/DS), highlights verified competitive programming/DSA proof on SWE tracks, and ranks top matching `experience_chunks`.
- Compiles a strictly single-column, zero-icon, zero-table, selectable-text ATS PDF locally in under 100ms via `typst-py` + Jinja2, preserving exact legal degree text.
- Persists `resume_track`, `resume_variant_hash`, and `selected_chunk_ids` in `application_logs` for conversion analytics.

### FR-5: Intelligent Multi-Tier Form Execution, Enterprise GCC Support & Track-Framed Q&A
- **Observe-Act-Verify Loop:** Extracts pruned Accessibility Tree (`AXTree`), fills fields by group, detects DOM hash mutations for conditional fields and multi-step forms across Greenhouse, Lever, Ashby, Workday, iCIMS, SAP SuccessFactors, SmartRecruiters, and Oracle Cloud HCM/Taleo.
- **Tier-0 Deterministic Filler:** Fills standard fields, student/full-time availability flags, and constrained major dropdowns with 0 LLM tokens.
- **Track-Framed Self-Learning Q&A:** Checks `qa_memory` (`cosine >= 0.90`) before invoking Tier-2 LLM. When calling Tier-2, injects a track-specific `positioning_hint` (systems reliability/latency/schema design for SWE & Full-Stack vs. evals/retrieval/pipelines/guardrails for AI/ML & Data). Low-confidence answers (`< 0.85`) pause in `CO_PILOT` review; user edits are re-embedded into `qa_memory`.
- **HITL Interrupts:** Unsolvable CAPTCHAs, unresolvable major dropdowns, or OTP gates (when `OTP_MODE=HITL`) trigger `langgraph.types.interrupt()`, keeping session state intact until resolved in the UI.

### FR-6: Application CRM Dashboard (Frontend)
- Filter applied/queued/paused jobs by **Company**, **Job Domain**, **Resume Track**, **ATS Provider**, **Status**, **Fit Score**, and **Deadline**.
- Inspect per-job Audit Drawer: submitted Q&A transcript, retrieved context chunks, compiled Typst resume track & PDF link, execution trace, and post-submit screenshot.
- Track conversion analytics per `resume_track` and `domain_tag` (`Applied` -> `OA Received` -> `Interview` -> `Offer`).
- Live Agent Console via SSE: start/pause scheduler, toggle `DRY_RUN` / `CO_PILOT` / `AUTO_SUBMIT`, resolve HITL prompts.

## 4. Success Metrics
- >= 75% of form inputs filled at Tier-0 (zero LLM tokens).
- 100% deterministic resolution of constrained Major dropdowns without falling into `"Other"` when a valid CSE/DS/AI option exists.
- < 100ms local Typst PDF generation time across all 4 track presets.
- 0 fabricated facts, altered legal degree titles, or contradictory student/full-time answers passing `DeterministicSafetyCritic`.
- 100% deterministic pass rate on all 7 offline ATS replay fixtures (including Enterprise GCC SuccessFactors dropdown & student/full-time flow).
