# Security, Privacy & Performance Specification — ApplyOS

## 1. Threat Model & Hard Security Controls

### A. Dedicated Email & OTP Isolation
- **Default Mode (`OTP_MODE=HITL`):** Zero inbox credentials stored; agent pauses on OTP prompts and requests 6-digit input via local UI.
- **Automated Mode (`OTP_MODE=IMAP_LOCAL`):**
  1. Connect ONLY to a dedicated job-search inbox (or strict forwarding alias), never a personal primary account.
  2. Credentials live exclusively in local `.env` (gitignored); never synced to Supabase, Vercel, or logs.
  3. Read-only IMAP (`SELECT INBOX READONLY`). Never marks deleted, moves, or sends mail.
  4. **Strict ATS Sender Domain Allowlist:** Sender domain MUST match one of:
     - `myworkday.com`
     - `greenhouse.io`
     - `lever.co`
     - `ashbyhq.com`
     - `icims.com`
     - `successfactors.com`
     - `successfactors.eu`
     - `smartrecruiters.com`
     - `oraclecloud.com`
     - `taleo.net`
     AND message timestamp MUST satisfy `Date >= NOW() - 180s`.
  5. Extraction uses local Python regex (`\b\d{6}\b`). **Raw email bodies are never passed to any LLM API.**

### B. LangGraph Checkpoint Deserialization Safety
- Set `LANGGRAPH_STRICT_MSGPACK=true` globally so `AsyncPostgresSaver` rejects arbitrary object deserialization if DB contents are tampered with.

### C. Secrets, PII & Browser Profile Hygiene
- Redact `GROQ_API_KEY`, `NVIDIA_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `IMAP_APP_PASSWORD`, `DATABASE_URL`, `SUPABASE_ACCESS_TOKEN`, and 6-digit OTP strings in a `structlog` processor before any log or JSONL trace is written.
- Bind FastAPI (`127.0.0.1:8000`) and Lightpanda (`127.0.0.1:9222`) exclusively to localhost loopback.
- Store Patchright persistent browser cookies locally in `./data/browser_profiles/` (gitignored).

### D. Anti-Hallucination, Legal Degree & Submission Safety
- `DEFAULT_RUN_MODE` ships as `DRY_RUN`. User must explicitly switch to `CO_PILOT` or `AUTO_SUBMIT`.
- `DeterministicSafetyCritic` blocks submission if ANY of the following fail:
  1. Any identity/logistics field (`email`, `phone`, `cgpa`, `expected_graduation_year`, `requires_sponsorship`, `links`) deviates from `user_vault`.
  2. Student status (`is_current_student`) and immediate full-time availability (`available_for_full_time_now`) answers contradict `user_vault.profile_json`.
  3. A constrained Major dropdown was set to `"Other"` even though a valid option from `major_dropdown_priority` existed in the observed DOM options.
  4. The compiled Typst resume text does not contain `profile_json.degree_legal_title` verbatim.
  5. Any creative answer references a `chunk_id` not present in the retrieved RAG context.
  6. Any required DOM field remains empty or exceeds platform character limits.

## 2. Performance & Free-Tier Resource Budgets

| Component | Target Budget | Enforcement Mechanism |
| :--- | :--- | :--- |
| **Lightpanda Container** | <= 256 MB RAM, < 200ms page load | Docker `mem_limit: 256m`; auto-restart on OOM |
| **Patchright Stealth** | Max 1 concurrent browser context | Async `asyncio.Semaphore(1)` prevents RAM spikes and bot correlation |
| **Typst Resume Compile** | < 100ms per PDF (all 4 tracks) | In-process `typst.compile()` with pre-loaded single-column Jinja2 template |
| **FastEmbed CPU** | < 30ms per text chunk | Singleton `TextEmbedding("BAAI/bge-small-en-v1.5")` cached in memory |
| **DOM / AXTree Payload** | <= 4 KB per LLM call | Strip `<script>`, `<style>`, `<svg>`, non-interactive nodes; truncate option lists > 50 items via local fuzzy pre-filter |
| **LLM Token Cost / Job** | <= 1,500 avg tokens | Tier-0 handles standard fields & major dropdowns; `qa_memory` cache hit rate target >= 60% after 25 applications |
| **ATS Anti-Ban Pacing** | 45–120s jitter / ATS; <= 25 submits/day | `ats_rate_limits` table checked prior to every job pull |
| **Supabase Free Tier** | < 500 MB DB, < 1 GB Storage | Compress PNG screenshots to WebP (< 80 KB); prune raw `jd_text` of `rejected_filter` jobs after 14 days |
