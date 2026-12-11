# API & Event Contracts — ApplyOS

Base URL (local): `http://127.0.0.1:8000/api/v1`

## 1. Canonical Error Taxonomy (`ApplyErrorCode`)
Every failed task or API error uses one of these exact codes:
- `HARD_FILTER_DISQUALIFIED`
- `JOB_EXPIRED`
- `QUOTA_ALL_PROVIDERS_EXHAUSTED`
- `BROWSER_LIGHTPANDA_UNAVAILABLE`
- `ATS_IFRAME_ESCALATION_NEEDED`
- `ATS_SELECTOR_DRIFT`
- `MAJOR_DROPDOWN_HITL_REQUIRED`
- `CAPTCHA_HITL_REQUIRED`
- `OTP_HITL_REQUIRED`
- `CRITIC_VALIDATION_FAILED`
- `LOW_CONFIDENCE_HITL_REQUIRED`
- `TYPST_COMPILE_ERROR`
- `NETWORK_TIMEOUT`

## 2. Canonical Enums
- `DomainTag`: `swe_backend` | `fullstack` | `ai_ml_agentic` | `data_engineering` | `swe_general`
- `ResumeTrack`: `swe_backend` | `fullstack` | `ai_ml_agentic` | `data_engineering`
- `AtsProvider`: `greenhouse` | `lever` | `ashby` | `workday` | `icims` | `successfactors` | `smartrecruiters` | `oracle_hcm` | `linkedin` | `other`
- `RunMode`: `DRY_RUN` | `CO_PILOT` | `AUTO_SUBMIT`

## 3. REST Endpoints

### Knowledge Vault & Q&A Memory
- `GET /vault` -> Returns `UserVaultResponse` (full validated `profile_json`, `preferences_json`, count of active `experience_chunks`).
- `PUT /vault` -> Upserts `user_vault`: patches profile/preferences when a row exists, or creates the initial row from safe empty defaults when the vault is empty (strictly validated against Pydantic v2 contracts in `docs/SCHEMA.md`).
- `GET /vault/chunks` -> Lists all `experience_chunks` (filterable by `category` and `track_tag`).
- `POST /vault/chunks` -> Creates chunk, computes 384-dim `fastembed` vector synchronously, persists.
- `PATCH /vault/chunks/{id}` -> Updates chunk and recomputes embedding.
- `DELETE /vault/chunks/{id}` -> Soft-deletes (`is_active=false`).
- `POST /vault/resume/preview` -> Body: `{resume_track: ResumeTrack, jd_text?: string}`. Compiles and streams a preview Typst PDF so the user can inspect each of the 4 tracks before launching runs.
- `GET /qa-memory` / `PATCH /qa-memory/{id}` / `DELETE /qa-memory/{id}` -> Manage learned Q&A cache (filterable by `track_scope`).

### Discovery, Jobs CRM & Conversion Analytics
- `POST /discovery/run` -> Body: `{sources?: string[], queries?: string[]}`. Triggers async scrape + CSE-allied hard filter + semantic score.
- `POST /jobs/manual` -> Body: `{apply_url, company, title, domain_tag?, apply_deadline?, is_starred?}`. Auto-detects `ats_provider` from URL (incl. SuccessFactors, SmartRecruiters, Oracle HCM) and queues immediately.
- `GET /jobs` -> Query params:
  - `company` (substring match)
  - `domain` (`swe_backend`, `fullstack`, `ai_ml_agentic`, `data_engineering`, `swe_general`)
  - `resume_track` (`swe_backend`, `fullstack`, `ai_ml_agentic`, `data_engineering`)
  - `ats_provider` (`greenhouse`, `lever`, `ashby`, `workday`, `icims`, `successfactors`, `smartrecruiters`, `oracle_hcm`, `linkedin`, `other`)
  - `status` (comma-separated statuses)
  - `min_fit_score` (0–100)
  - `sort_by` (`priority_score`, `fit_score`, `apply_deadline`, `applied_at`)
  - `limit` (default 50, max 200), `offset` (default 0)
- `GET /jobs/{id}` -> Full job details + latest `application_logs` (incl. `resume_track`, `critic_report`, Q&A transcript) + signed Supabase Storage URLs for PDF & screenshot.
- `PATCH /jobs/{id}` -> Toggle `is_starred`, update `apply_deadline`, override `domain_tag`, or manually change CRM status (`oa_received`, `interview`, `rejected_company`, `offer`).
- `GET /analytics/conversion` -> Returns funnel conversion counts grouped by `resume_track`, `domain_tag`, and `ats_provider` (`applied` -> `oa_received` -> `interview` -> `offer`).

### Agent Runtime, Quota & HITL Controls
- `GET /agent/status` -> Returns `{scheduler_running, run_mode, active_job_id, quota_summary[], daily_submits_used, daily_submits_cap}`.
- `POST /agent/control` -> Body: `{action: "start" | "pause" | "set_mode", run_mode?: "DRY_RUN" | "CO_PILOT" | "AUTO_SUBMIT"}`.
- `POST /agent/jobs/{id}/run` -> Immediately executes a single job outside the schedule.
- `POST /agent/jobs/{id}/resume` -> Resumes a `needs_hitl` LangGraph checkpoint:
  ```json
  {
    "decision": "approve" | "edit" | "abort",
    "otp_code": "123456",
    "captcha_solved": true,
    "selected_major_option": "Computer Science and Engineering",
    "edited_answers": [
      {
        "field_id": "q_why_us",
        "answer": "User edited text...",
        "save_to_qa_memory": true,
        "track_scope": "swe_backend"
      }
    ]
  }
  ```

## 4. Real-Time SSE Stream (`GET /api/v1/stream/events`)

Emits JSON payloads under typed `event:` names:

* `job.discovered`: `{job_id, company, title, domain_tag, ats_provider, fit_score, hard_filter_passed}`
* `agent.step`: `{run_id, job_id, node, browser_tier, resume_track, message, timestamp}`
* `agent.field_filled`: `{run_id, job_id, field_label, tier_used, confidence, cache_hit}`
* `agent.hitl_required`: `{run_id, job_id, company, reason, payload}`
* `quota.updated`: `{provider, model_tier, used_ratio, reserve_mode_active, resets_at}`
* `job.completed`: `{run_id, job_id, status, resume_track, outcome, total_tokens_used, duration_ms}`
