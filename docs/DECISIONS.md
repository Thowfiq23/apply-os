# Architecture Decision Records (ADRs) — ApplyOS

## ADR-001: Multi-Provider Free LLM Router Over Multi-Account Groq
- **Decision:** Route across 1 free account each on Groq, NVIDIA NIM, Google AI Studio (Gemini Flash), and OpenRouter `:free`, rather than rotating multiple Groq accounts.
- **Rationale:** Rotating multiple free Groq accounts from one IP violates ToS, risks IP-wide bans, fails on shared TPM limits for large DOMs, and creates a single point of failure. Combining Groq + NVIDIA NIM (OpenAI-compatible speed), Gemini Flash (long-context/vision overflow), and OpenRouter (background batch) eliminates all four risks at $0.
- **Update (2026-12):** NVIDIA NIM replaced Cerebras after Cerebras discontinued its credit-card-free tier. NVIDIA NIM exposes an OpenAI-compatible endpoint at `https://integrate.api.nvidia.com/v1`, so the stack remains 100% credit-card free with no paid API dependency.

## ADR-002: 3-Tier Browser Execution Ladder (Direct HTTP -> Lightpanda -> Patchright)
- **Decision:** Do not run every step in a single browser engine. Use direct ATS JSON APIs for discovery, Lightpanda (Docker CDP, ~57 MB image, ~9x lower RAM than Chrome) for lightweight JS scraping/forms, and Patchright (CDP-patched Playwright) for Workday, iCIMS, SAP SuccessFactors, SmartRecruiters, Oracle Cloud HCM/Taleo, iframes, and anti-bot portals.
- **Rationale:** Maximizes speed and minimizes local RAM while maintaining full reliability across both startup ATS boards and India/GCC enterprise hiring portals.

## ADR-003: Local Typst (`typst-py`) Over LaTeX or HTML-to-PDF
- **Decision:** Compile tailored single-column resumes via `typst` Python bindings + Jinja2 templates.
- **Rationale:** Zero external TeX Live installation, deterministic byte output, sub-100ms compilation, and crisp selectable text layers for ATS parsers.

## ADR-004: Local `fastembed` (384-dim) Over Remote Embedding APIs
- **Decision:** Run `BAAI/bge-small-en-v1.5` locally on CPU via `fastembed`.
- **Rationale:** Zero API rate limits, zero embedding latency over network, works completely offline in unit tests, and keeps Supabase `pgvector` HNSW index compact inside the 500 MB free tier.

## ADR-005: 80/20 Quota Partitioning & Zero-LLM Emergency Mode
- **Decision:** Reserve the final 20% of daily free-tier token budgets strictly for jobs expiring within 24 hours or starred by the user, plus an `EMERGENCY_DETERMINISTIC` fallback when all providers hit zero.
- **Rationale:** Prevents high-volume low-urgency jobs from starving imminent deadlines under free-tier daily caps.

## ADR-006: Read-Only Local IMAP Regex (Default HITL) Over Cloud OAuth Email Sync
- **Decision:** Default `OTP_MODE=HITL` (no inbox access). When enabled, run read-only local IMAP against a dedicated job-search inbox using strict 10-domain ATS sender allowlists and local regex—never sending email text to any LLM or cloud server.
- **Rationale:** Eliminates credential/PII blast radius while still supporting Workday, iCIMS, SuccessFactors, SmartRecruiters, and Oracle HCM email verification flows.

## ADR-007: OpenCode Lazy Doc Loading via `AGENTS.md`
- **Decision:** Keep `AGENTS.md` concise with explicit lazy-loading pointers to `docs/*.md` instead of preloading all docs in `opencode.json`.
- **Rationale:** Keeps DeepSeek V4.1 Flash's 200K context window focused on active code and test outputs rather than burning prompt tokens on unrelated docs every turn.

## ADR-008: CSE-Allied Degree Normalization & Track-Aware Resume Presets
- **Decision:** Keep `profile_json.degree_legal_title` strictly immutable on every generated Typst PDF, while using deterministic ordered `major_dropdown_priority` fallbacks exclusively for rigid ATS UI dropdowns that omit `"Artificial Intelligence and Data Science"`, paired with 4 zero-fabrication Typst track presets (`swe_backend`, `fullstack`, `ai_ml_agentic`, `data_engineering`).
- **Rationale:** Prevents automated ATS major filters from discarding AI & DS candidates into `"Other"` and ensures Backend/Full-Stack recruiters immediately see verified CS fundamentals, coding ratings, and systems projects—without ever misrepresenting legal credentials or fabricating experience.
